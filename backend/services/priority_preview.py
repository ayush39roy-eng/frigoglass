"""Priority move preview and confirm (P14-T01, ADR 0026, docs/API_CONTRACT_P14.md §1).

**Preview** (`preview_priority_move`) runs the greedy scheduler in-process
twice on one snapshot of the current inputs: once as they are (the
baseline) and once with only the target project's priority replaced. It
diffs the two with the ADR 0015 §4 comparison
(`services.run_changes.diff_outcomes`). It writes nothing: no priority, no
run row, no audit row.

**The baseline is recomputed, not the stored active run** (contract §1
amended 2026-10-19 after P14-T03 finding M2). Inputs drift after a run is
stored (a freeze, a progress edit, a settings change); diffing against the
stored run would blame all that drift on the move. Both sides come from
greedy on the same snapshot, so only the move's own effect is listed.
`baseline_run_id` (the active run) is returned for information only.

**Confirm** (`confirm_priority_move`, `POST /projects/{id}/priority` with a
`preview_token`) holds the dispatch advisory lock
(`run_dispatch.find_in_flight_run`, which also reaps abandoned runs), checks
the token against a freshly rebuilt snapshot (409 `PREVIEW_STALE`, nothing
written), then writes the priority, the stale flag and the
`project.priority_move` audit row, runs both greedy passes in-process,
persists the "after" pass with the worker's own code
(`services.schedule_apply.persist_solved_run`,
`trigger_reason="priority_move"`, immutable, I14), activates it and
commits, all before responding. Its change list compares the in-memory
baseline with the persisted run's stored outcomes (`services.run_changes`),
so it equals the preview. A genuine in-flight worker run answers `deferred`
exactly as ADR 0015/0023 (follow-up flag set under the same lock).

**Same inputs, same scheduler.** Both build the input with
`services.schedule_persistence.build_schedule_input_from_db` (the worker's
builder) and call `scheduling.greedy.run_greedy_sgs` unchanged. Greedy is
deterministic (I8) and the token pins the snapshot, so the applied run
equals the preview. CP-SAT is never run here (non-negotiable).

**Token.** sha256 over canonical JSON (sorted keys; projects, engineers and
chambers sorted by id) of the input with the target priority substituted,
plus the project id, the priority it moves from and the target. The base
input is that input with the "from" priority put back, so the token pins
both sides of the comparison. The active run id is not hashed (it is only
informational since M2), so a worker run activating in between does not
make a preview stale. The token is a one-way hash and is never logged.

**Time cap.** Both passes run as one job on a small dedicated thread pool,
awaited with `asyncio.wait_for`. Past `PREVIEW_TIME_CAP_SECONDS` the
request answers 503 `PREVIEW_TIMEOUT` (on the confirm nothing has been
committed, so nothing is written). A Python thread cannot be killed, so a
job that overran finishes in the background and its result is discarded;
the pool size bounds how many such jobs can run at once.
"""

from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import json
import logging
import time
import uuid
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.errors import HTTP_422, CodedHTTPException
from core.principal import Principal
from models.audit import AuditLogEntry
from models.engineer import Engineer
from models.enums import NON_SCHEDULABLE_STATUSES, ProjectPriority, SolverType
from models.project import Project
from models.schedule import ScheduleRun
from scheduling.band_rank import BandRankError, move_band_inputs, place, place_inputs
from scheduling.greedy import run_greedy_sgs
from scheduling.types import ScheduleInput, ScheduleOutput
from scheduling.weeks import queue_tier
from scheduling.workflow import canonical_schedule_input_asdict
from schemas.project import (
    PriorityMoveResponse,
    PriorityPreviewChange,
    PriorityPreviewMoved,
    PriorityPreviewResponse,
    PriorityPreviewSummary,
    RecalcStatus,
)
from schemas.schedule_run import ScheduleRunChangeRow
from services import plan_clock
from services.active_run import get_active_run
from services.band_rank import (
    band_of_project,
    band_order_with_hubs,
    band_sizes,
    lock_band_ranks,
    place_in_band,
    reconcile_band_rank,
)
from services.hub_scope import hub_scope_filter
from services.priority_move import (
    TRIGGER_REASON,
    add_priority_move_audit,
    apply_priority_change,
    ensure_priority_move_allowed,
)
from services.run_changes import (
    Compared,
    diff_outcomes,
    outcomes_from_output,
    stored_outcomes,
)
from services.run_dispatch import find_in_flight_run
from services.schedule_apply import persist_solved_run
from services.schedule_persistence import build_schedule_input_from_db
from services.schedule_readiness import drop_unschedulable_inputs
from workers.progress import publish_progress

logger = logging.getLogger(__name__)

#: Hard wall-clock cap on one in-process job (both greedy passes). ADR 0026:
#: the measured cost at ~250 projects must stay well under 10 s; this cap
#: only protects the request from a pathological input.
PREVIEW_TIME_CAP_SECONDS = 20.0

#: At most two jobs run at once per API process (preview or confirm);
#: further requests queue for a thread.
_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="priority-preview")

NO_ACTIVE_RUN_NOTE = (
    "There is no active schedule yet; the comparison is against a fresh calculation "
    "of the current plan."
)


# --- snapshot and token ----------------------------------------------------------------


def with_priority(
    schedule_input: ScheduleInput, project_id: uuid.UUID, priority: ProjectPriority
) -> ScheduleInput:
    """The input with one project's priority replaced and the band-rank
    lifecycle applied (ADR 0050, R36-6): the moved project last in its new
    band, the band it left renumbered (`scheduling.band_rank.
    move_band_inputs`, the same rule `services.band_rank.reconcile_band_rank`
    writes on confirm), so the preview's "after" input equals the input
    rebuilt from the DB after the confirm (I37d)."""

    return dataclasses.replace(
        schedule_input,
        projects=move_band_inputs(
            schedule_input.projects, str(project_id), priority=priority.value
        ),
    )


def with_placement(
    schedule_input: ScheduleInput,
    project_id: uuid.UUID,
    *,
    before: uuid.UUID | None,
    after: uuid.UUID | None,
) -> ScheduleInput:
    """The input with one project re-ranked inside its band (ADR 0050 §4,
    `scheduling.band_rank.place_inputs`): the re-rank preview's "after"
    input (I37d)."""

    return dataclasses.replace(
        schedule_input,
        projects=place_inputs(
            schedule_input.projects,
            str(project_id),
            before=str(before) if before is not None else None,
            after=str(after) if after is not None else None,
        ),
    )


def _canonical(schedule_input: ScheduleInput) -> dict[str, Any]:
    """The token's input form. P33-T07 (contract F1, R33-7, P33-T05 A3):
    `scheduling.canonical_schedule_input_asdict`, i.e. `asdict` without the
    P33 defaults (`wait_weeks = 0`, `lead_weeks = None`, the seeded category
    list), so a token over a default input is the pre-P33 token: a preview
    taken before the deploy confirms after it."""

    data = canonical_schedule_input_asdict(schedule_input)
    data["projects"] = sorted(data["projects"], key=lambda p: p["project_id"])
    data["engineers"] = sorted(data["engineers"], key=lambda e: e["engineer_id"])
    data["chambers"] = sorted(data["chambers"], key=lambda c: c["chamber_id"])
    return data


def snapshot_token(
    schedule_input: ScheduleInput,
    *,
    project_id: uuid.UUID,
    from_priority: ProjectPriority | None,
    target: ProjectPriority,
) -> str:
    """Deterministic sha256 hex of the canonical snapshot (module docstring).
    `schedule_input` already carries the target priority."""

    payload = {
        "input": _canonical(schedule_input),
        "project_id": str(project_id),
        "from_priority": from_priority.value if from_priority is not None else None,
        "target_priority": target.value,
    }
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def rank_snapshot_token(
    schedule_input: ScheduleInput,
    *,
    project_id: uuid.UUID,
    band: str,
    from_rank: int | None,
    before: uuid.UUID | None,
    after: uuid.UUID | None,
    to_rank: int | None = None,
    hub_rank: int | None = None,
    overall: OverallRankRequest | None = None,
) -> str:
    """The re-rank token (R36-6): the canonical "after" input (its ranks
    included) plus the project, the anchor, the band and the rank it moves
    from, so a concurrent re-rank of the band makes it stale (409).

    A `to_rank` request (2026-11-17) binds the requested rank too; `before`
    / `after` are then the anchors it resolved to. The key is absent for an
    anchor request, so anchor tokens are unchanged."""

    payload: dict[str, Any] = {
        "kind": "band_rank",
        "input": _canonical(schedule_input),
        "project_id": str(project_id),
        "band": band,
        "from_rank": from_rank,
        "before_project_id": str(before) if before is not None else None,
        "after_project_id": str(after) if after is not None else None,
    }
    if to_rank is not None:
        payload["to_rank"] = to_rank
    # P60 (ADR 0068): a hub-rank request binds the requested hub rank too.
    if hub_rank is not None:
        payload["hub_rank"] = hub_rank
    # P67 (ADR 0076): an overall-number request binds the number as typed too
    # (absent otherwise, so every earlier token is unchanged).
    if overall is not None and overall.to_overall_rank is not None:
        payload["to_overall_rank"] = overall.to_overall_rank
    if overall is not None and overall.to_hub_overall_rank is not None:
        payload["to_hub_overall_rank"] = overall.to_hub_overall_rank
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class _Snapshot:
    #: The active run: informational only (M2), never a comparison side.
    active_run: ScheduleRun | None
    #: Current inputs as they are: the "before" side.
    base_input: ScheduleInput
    #: Current inputs with the target priority substituted: the "after" side.
    schedule_input: ScheduleInput
    token: str


async def _snapshot(db: AsyncSession, project: Project, target: ProjectPriority) -> _Snapshot:
    active_run = await get_active_run(db)
    # P37-T04 (R37-2): one clock reading per preview / confirm request; both
    # sides are solved at it, and the token hashes it (a token issued at week
    # N and confirmed at N+1 is stale, ADR 0052 §9).
    # P56: the move is applied to the FULL input (the moved project may be
    # one the run leaves out for a missing priority / category), then both
    # sides drop the projects the engine cannot take, exactly as the input
    # rebuilt after the confirm does (I37d).
    full_input = await build_schedule_input_from_db(
        db, current_week=plan_clock.current_week(), include_unschedulable=True
    )
    base_input = drop_unschedulable_inputs(full_input)
    schedule_input = drop_unschedulable_inputs(with_priority(full_input, project.id, target))
    token = snapshot_token(
        schedule_input, project_id=project.id, from_priority=project.priority, target=target
    )
    return _Snapshot(
        active_run=active_run, base_input=base_input, schedule_input=schedule_input, token=token
    )


async def _rank_snapshot(
    db: AsyncSession,
    project: Project,
    band: str,
    *,
    before: uuid.UUID | None,
    after: uuid.UUID | None,
    to_rank: int | None = None,
    hub_rank: int | None = None,
    overall: OverallRankRequest | None = None,
) -> _Snapshot:
    active_run = await get_active_run(db)
    # P37-T04 (R37-2): one clock reading per preview / confirm request; both
    # sides are solved at it, and the token hashes it (a token issued at week
    # N and confirmed at N+1 is stale, ADR 0052 §9).
    # P56: as in `_snapshot`, re-rank on the full input, then drop.
    full_input = await build_schedule_input_from_db(
        db, current_week=plan_clock.current_week(), include_unschedulable=True
    )
    base_input = drop_unschedulable_inputs(full_input)
    schedule_input = drop_unschedulable_inputs(
        with_placement(full_input, project.id, before=before, after=after)
    )
    token = rank_snapshot_token(
        schedule_input,
        project_id=project.id,
        band=band,
        from_rank=project.band_rank,
        before=before,
        after=after,
        to_rank=to_rank,
        hub_rank=hub_rank,
        overall=overall,
    )
    return _Snapshot(
        active_run=active_run, base_input=base_input, schedule_input=schedule_input, token=token
    )


def _greedy_pair(
    base_input: ScheduleInput, target_input: ScheduleInput
) -> tuple[ScheduleOutput, ScheduleOutput]:
    return run_greedy_sgs(base_input), run_greedy_sgs(target_input)


async def run_greedy_pair_capped(snap: _Snapshot) -> tuple[ScheduleOutput, ScheduleOutput]:
    """(baseline, with the move): both greedy passes as one job on the
    dedicated pool, capped together (module docstring)."""

    loop = asyncio.get_running_loop()
    try:
        return await asyncio.wait_for(
            loop.run_in_executor(_EXECUTOR, _greedy_pair, snap.base_input, snap.schedule_input),
            timeout=PREVIEW_TIME_CAP_SECONDS,
        )
    except TimeoutError as exc:
        raise CodedHTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "PREVIEW_TIMEOUT",
            "Calculating the new timeline took too long. Please try again.",
        ) from exc


# --- change list -------------------------------------------------------------------------


def _to_change(row: ScheduleRunChangeRow) -> PriorityPreviewChange:
    return PriorityPreviewChange(
        project_id=row.project_id,
        name=row.project_name,
        hub=row.hub,
        priority=row.priority,
        end_week_before=row.before_projected_end_week,
        end_week_after=row.after_projected_end_week,
        within_year_before=row.before_within_year,
        within_year_after=row.after_within_year,
        left_out_before=row.before_left_out,
        left_out_after=row.after_left_out,
        blocked_before=row.before_blocked,
        blocked_after=row.after_blocked,
        counts_toward_year_before=row.before_counts_toward_year,
        counts_toward_year_after=row.after_counts_toward_year,
        not_scheduled_priority_before=row.before_not_scheduled_priority,
        not_scheduled_priority_after=row.after_not_scheduled_priority,
        priority_label=row.priority_label,
    )


def _pushed_out(c: PriorityPreviewChange) -> bool:
    # P42 (R42-8): a project that stops counting is not "pushed out of the
    # year"; only a counting outcome can drop out.
    return c.within_year_before and not c.within_year_after and c.counts_toward_year_after


def _order_key(c: PriorityPreviewChange) -> tuple[bool, bool, int, str, str]:
    # Contract §1: pushed out of the year first, then the largest delay
    # (null last), then name; id only to make equal names deterministic.
    delay = (
        c.end_week_after - c.end_week_before
        if c.end_week_after is not None and c.end_week_before is not None
        else None
    )
    return (not _pushed_out(c), delay is None, -(delay or 0), c.name, str(c.project_id))


def _changes_and_summary(
    rows: list[ScheduleRunChangeRow],
) -> tuple[list[PriorityPreviewChange], PriorityPreviewSummary]:
    changes = sorted((_to_change(r) for r in rows), key=_order_key)
    pairs = [
        (c.end_week_before, c.end_week_after)
        for c in changes
        if c.end_week_before is not None and c.end_week_after is not None
    ]
    summary = PriorityPreviewSummary(
        affected=len(changes),
        delayed=sum(1 for b, a in pairs if a > b),
        earlier=sum(1 for b, a in pairs if a < b),
        pushed_out_of_year=sum(1 for c in changes if _pushed_out(c)),
        pulled_into_year=sum(
            1 for c in changes if not c.within_year_before and c.within_year_after
        ),
    )
    return changes, summary


def _empty_summary() -> PriorityPreviewSummary:
    return PriorityPreviewSummary(
        affected=0, delayed=0, earlier=0, pushed_out_of_year=0, pulled_into_year=0
    )


def _moved(
    project_id: uuid.UUID,
    before: dict[uuid.UUID, Compared],
    after: dict[uuid.UUID, Compared],
    *,
    joins_plan: bool = False,
) -> PriorityPreviewMoved:
    b = before.get(project_id)
    a = after.get(project_id)
    nsp_before = b.not_scheduled_priority if b is not None else None
    nsp_after = a.not_scheduled_priority if a is not None else None
    counts_after = a.counts_toward_year if a is not None else None
    # P42 (R42-8): the moved project's own effect, from the new flags.
    effect: Literal["leaves_plan", "joins_queue"] | None = None
    if nsp_after and not nsp_before:
        effect = "leaves_plan"
    elif nsp_after is False and (
        # P53 (R53-2, amends R42-8): out of P4/Q into the queue tier (P3
        # while In Queue) now counts: "joins the plan — scheduled after P1/P2
        # and started P3". `joins_plan` is that target, from the caller.
        (bool(nsp_before) and joins_plan)
        or (counts_after is False and (b is None or b.counts_toward_year))
    ):
        # Out of P4/Q into P3 while In Queue, or a counting In Queue project
        # moved to P3: it is queued now.
        effect = "joins_queue"
    return PriorityPreviewMoved(
        end_week_before=b.projected_end_week if b is not None else None,
        end_week_after=a.projected_end_week if a is not None else None,
        within_year_before=b.within_year if b is not None else None,
        within_year_after=a.within_year if a is not None else None,
        left_out_before=b.left_out if b is not None else None,
        left_out_after=a.left_out if a is not None else None,
        counts_toward_year_before=b.counts_toward_year if b is not None else None,
        counts_toward_year_after=counts_after,
        not_scheduled_priority_before=nsp_before,
        not_scheduled_priority_after=nsp_after,
        effect=effect,
        effect_label=_EFFECT_LABELS[effect] if effect is not None else None,
    )


#: R42-8 copy.
_EFFECT_LABELS: dict[str, str] = {
    "leaves_plan": "leaves the plan",
    # P53 (R53-2, amends R42-8): a queued P3 now counts; the key is kept.
    "joins_queue": "joins the plan — scheduled after P1/P2 and started P3",
}


async def _diff(
    db: AsyncSession,
    principal: Principal,
    project: Project,
    before: dict[uuid.UUID, Compared],
    after: dict[uuid.UUID, Compared],
    after_output: ScheduleOutput,
) -> tuple[list[PriorityPreviewChange], PriorityPreviewSummary, int]:
    async def _own() -> set[uuid.UUID]:
        # Engineer self-scope (P10-F01): their assignments in the "after"
        # schedule, as `compute_run_changes` uses the new run's.
        engineer_id = (
            await db.execute(select(Engineer.id).where(Engineer.user_id == principal.user_id))
        ).scalar_one_or_none()
        if engineer_id is None:
            return set()
        eid = str(engineer_id)
        return {
            uuid.UUID(o.project_id)
            for o in after_output.project_outcomes
            if any(
                s.assigned_engineer_id == eid
                # ADR 0075 (R66-8): or a member of its leader team.
                or any(m[0] == eid for m in (getattr(s, "leader_team", None) or ()))
                for s in o.steps
            )
        }

    rows, hidden = await diff_outcomes(
        db, principal, before, after, own_project_ids=_own,
        exclude_project_ids=frozenset({project.id}),
    )
    changes, summary = _changes_and_summary(rows)
    return changes, summary, hidden


# --- preview -----------------------------------------------------------------------------


async def preview_priority_move(
    db: AsyncSession, project: Project, target: ProjectPriority, principal: Principal
) -> PriorityPreviewResponse:
    """ADR 0026 §1. The caller has resolved the project through the
    hub-scoped lookup and authorised it exactly as the move. Writes nothing.
    """

    common: dict[str, Any] = {
        "project_id": project.id,
        "from_priority": project.priority,
        "to_priority": target,
    }
    if target == project.priority:
        return PriorityPreviewResponse(
            result="unchanged", baseline_run_id=None, preview_token=None, moved=None,
            summary=_empty_summary(), changes=[], hidden_count=0, elapsed_ms=None, **common,
        )
    await ensure_priority_move_allowed(db, project, target)

    started = time.perf_counter()
    snap = await _snapshot(db, project, target)
    active_id = snap.active_run.id if snap.active_run is not None else None
    if project.status in NON_SCHEDULABLE_STATUSES:
        return PriorityPreviewResponse(
            result="not_needed", baseline_run_id=active_id, preview_token=snap.token,
            moved=None, summary=_empty_summary(), changes=[], hidden_count=0,
            elapsed_ms=None, **common,
        )

    base_output, output = await run_greedy_pair_capped(snap)
    before = outcomes_from_output(base_output)
    after = outcomes_from_output(output)
    changes, summary, hidden = await _diff(db, principal, project, before, after, output)
    elapsed_ms = round((time.perf_counter() - started) * 1000)
    logger.info(
        "priority preview computed",
        extra={"project_id": str(project.id), "elapsed_ms": elapsed_ms,
               "affected": summary.affected, "hidden_count": hidden},
    )
    return PriorityPreviewResponse(
        result="preview", baseline_run_id=active_id, preview_token=snap.token,
        moved=_moved(
            project.id, before, after,
            joins_plan=queue_tier(target.value, project.status.value),
        ), summary=summary, changes=changes,
        hidden_count=hidden, elapsed_ms=elapsed_ms,
        note=NO_ACTIVE_RUN_NOTE if active_id is None else None, **common,
    )


# --- confirm -----------------------------------------------------------------------------


def _stale() -> CodedHTTPException:
    return CodedHTTPException(
        status.HTTP_409_CONFLICT,
        "PREVIEW_STALE",
        "Something changed since this preview was calculated. Please review the new preview.",
    )


def _plain_response(move: Any) -> PriorityMoveResponse:
    return PriorityMoveResponse(
        project_id=move.project_id,
        priority_before=move.priority_before,
        priority_after=move.priority_after,
        recalc_status=move.recalc_status,
        schedule_run_id=move.schedule_run_id,
        baseline_run_id=move.baseline_run_id,
        task_id=move.task_id,
    )


async def confirm_priority_move(
    db: AsyncSession,
    project: Project,
    target: ProjectPriority,
    principal: Principal,
    preview_token: str,
    *,
    defer: bool = False,
) -> PriorityMoveResponse:
    """ADR 0026 §2–§3 (module docstring). The caller has resolved and
    authorised the project exactly as the ADR 0015 move.

    ADR 0069: `defer=True` checks the token and writes the move as usual but
    applies no run (`deferred`, no ADR 0023 follow-up).
    """

    before_priority = project.priority
    if target == before_priority:
        return _plain_response(
            await apply_priority_change(db, project, target, principal, defer=defer)
        )
    await ensure_priority_move_allowed(db, project, target)

    if project.status in NON_SCHEDULABLE_STATUSES:
        snap = await _snapshot(db, project, target)
        if snap.token != preview_token:
            raise _stale()
        # No run either way; ADR 0015's `not_needed` path writes the move.
        return _plain_response(
            await apply_priority_change(db, project, target, principal, defer=defer)
        )

    # ADR 0050 / R36-8: the band-rank lock before the dispatch lock
    # (re-entrant: the route takes it before reading the project).
    await lock_band_ranks(db)
    # Dispatch lock (held until commit/rollback), abandoned-run reaping, and
    # the ADR 0023 follow-up flag when a worker run is genuinely in flight.
    # ADR 0069: a deferred confirm takes no dispatch lock and registers no
    # follow-up; it is answered like the in-flight branch below.
    in_flight = (
        None if defer else await find_in_flight_run(db, trigger_reason=TRIGGER_REASON)
    )
    snap = await _snapshot(db, project, target)
    if snap.token != preview_token:
        # Nothing is committed: raising straight away ends the handler, and the
        # request session's rollback releases the lock and drops any
        # follow-up flag set above (P14-R01 S1: nothing else runs under the
        # lock on this path). An explicit rollback here would also expire the
        # caller's loaded objects, so it is deliberately not done.
        raise _stale()

    # ADR 0050 / R36-6: the same lifecycle as `apply_priority_change` and the
    # preview's `with_priority` (last in the new band, the old band
    # renumbered), so the DB equals the previewed input (I37d).
    rank_before = project.band_rank
    project.priority = target
    project.schedule_stale = True
    await reconcile_band_rank(
        db, project, status_before=project.status, priority_before=before_priority
    )

    if defer or in_flight is not None:
        add_priority_move_audit(
            db, project, before_priority, target, principal, recalc="deferred", baseline_id=None,
            band_rank_before=rank_before,
        )
        await db.commit()
        return PriorityMoveResponse(
            project_id=project.id, priority_before=before_priority, priority_after=target,
            recalc_status="deferred", schedule_run_id=None, baseline_run_id=None, task_id=None,
        )

    started_at = datetime.now(UTC)
    # Over the cap: 503, and the uncommitted move is rolled back with the
    # request session.
    base_output, output = await run_greedy_pair_capped(snap)

    active = snap.active_run
    run = await persist_solved_run(
        db,
        snap.schedule_input,
        output,
        solver=SolverType.GREEDY,
        trigger_reason=TRIGGER_REASON,
        actor_user_id=principal.user_id,
        activate=True,
        recalc_project_id=project.id,
    )
    run.started_at = started_at
    run.completed_at = datetime.now(UTC)
    db.add(run)
    add_priority_move_audit(
        db, project, before_priority, target, principal, recalc="applied",
        baseline_id=active.id if active is not None else None, schedule_run_id=run.id,
        band_rank_before=rank_before,
    )
    await db.flush()

    # M2: the "before" side is the in-memory baseline, the "after" side the
    # persisted run's stored outcomes, compared by `services.run_changes`.
    before = outcomes_from_output(base_output)
    after = await stored_outcomes(db, run.id)
    changes, summary, hidden = await _diff(db, principal, project, before, after, output)
    moved = _moved(
        project.id, before, after, joins_plan=queue_tier(target.value, project.status.value)
    )

    await db.commit()
    try:
        publish_progress(str(run.id), status="completed", percent=100.0)
    except Exception:  # noqa: BLE001 - SSE is a courtesy; the run is committed
        logger.warning("priority move: could not publish run completion", exc_info=True)

    return PriorityMoveResponse(
        project_id=project.id,
        priority_before=before_priority,
        priority_after=target,
        recalc_status="applied",
        schedule_run_id=run.id,
        baseline_run_id=active.id if active is not None else None,
        task_id=None,
        moved=moved,
        summary=summary,
        changes=changes,
        hidden_count=hidden,
    )


# --- re-rank within a band (ADR 0050 §4, API_CONTRACT_P36 §2–§3) --------------------------

#: `ScheduleRun.trigger_reason` of a run applied by a re-rank confirm.
RANK_TRIGGER_REASON = "band_rank_move"
#: Audit action of a re-rank.
RANK_AUDIT_ACTION = "project.band_rank_move"


def _not_same_band() -> CodedHTTPException:
    # One message for every anchor refusal (not ranked in the band, another
    # band, out of the caller's scope, nonexistent, the project itself), so
    # nothing leaks whether an out-of-scope id exists (contract §4).
    return CodedHTTPException(
        HTTP_422,
        "NOT_SAME_BAND",
        "Place the project next to another project of the same priority column.",
    )


async def check_rankable(
    db: AsyncSession,
    principal: Principal,
    project: Project,
    *,
    before: uuid.UUID | None,
    after: uuid.UUID | None,
    to_rank: int | None = None,
    hub_rank: int | None = None,
    overall: OverallRankRequest | None = None,
) -> str:
    """Contract §2 errors, before anything is computed; returns the band.

    - more than one of `to_rank` / `hub_rank` / `to_overall_rank` /
      `to_hub_overall_rank` (P67, ADR 0076 R67-6): 422 `RANK_AND_HUB_RANK`;
    - `to_rank` with an anchor: 422 `ANCHOR_AND_RANK` (2026-11-17);
    - both anchors: 422 `BOTH_ANCHORS`;
    - the project is not ranked in a band (no priority, or a non-schedulable
      status): 409 `NOT_RANKABLE`;
    - the anchor is the project itself, or is not ranked in the same band,
      or is outside the caller's hub scope (or does not exist): 422
      `NOT_SAME_BAND`.

    Hard gates do not apply: the priority does not change (a hard-gated
    project may be re-ranked within P1, contract §4). A `to_rank` is
    range-checked by `anchors_for_rank` against the band as read (under the
    band-rank lock on confirm)."""

    typed = [to_rank, hub_rank]
    if overall is not None:
        typed += [overall.to_overall_rank, overall.to_hub_overall_rank]
    if sum(v is not None for v in typed) > 1:
        raise CodedHTTPException(
            HTTP_422,
            "RANK_AND_HUB_RANK",
            "Give one rank only: to_rank, hub_rank, to_overall_rank or to_hub_overall_rank.",
        )
    to_rank = next((v for v in typed if v is not None), None)
    if to_rank is not None and (before is not None or after is not None):
        raise CodedHTTPException(
            HTTP_422,
            "ANCHOR_AND_RANK",
            "Give to_rank or a neighbouring project, not both.",
        )
    if before is not None and after is not None:
        raise CodedHTTPException(
            HTTP_422, "BOTH_ANCHORS", "Give before_project_id or after_project_id, not both."
        )
    band = band_of_project(project.status, project.priority)
    if band is None or project.band_rank is None:
        raise CodedHTTPException(
            status.HTTP_409_CONFLICT,
            "NOT_RANKABLE",
            "Only a schedulable project with a priority has a position in its column.",
        )
    anchor = before if before is not None else after
    if anchor is None:
        return band
    if anchor == project.id:
        raise _not_same_band()
    stmt = select(Project.id).where(
        Project.id == anchor,
        Project.priority == project.priority,
        Project.band_rank.is_not(None),
    )
    scope = hub_scope_filter(principal, Project.hub_id)
    if scope is not None:
        stmt = stmt.where(scope)
    with db.no_autoflush:
        found = (await db.execute(stmt)).scalar_one_or_none()
    if found is None:
        raise _not_same_band()
    return band


def anchors_for_rank(
    order: list[str], project: Project, to_rank: int
) -> tuple[uuid.UUID | None, uuid.UUID | None]:
    """Resolve a typed / arrow position (2026-11-17) to the equivalent
    `(before, after)` placement in the FULL band `order`: the project ends at
    exactly `to_rank`, every other member keeps its relative order (I37c).
    Rank n (last) is "no anchor"; any other rank is "before the member now
    at that slot once the project is lifted out". The current rank resolves
    to a placement that leaves the order unchanged (`unchanged`).

    422 `BAD_RANK` outside 1..n, n = the band's size. No clamping, and the
    message never states n (P36-R02: a scoped caller is never told the full
    band size)."""

    if not 1 <= to_rank <= len(order):
        raise CodedHTTPException(
            HTTP_422, "BAD_RANK", "That position is not in this priority column."
        )
    rest = [pid for pid in order if pid != str(project.id)]
    if to_rank - 1 >= len(rest):
        return None, None
    return uuid.UUID(rest[to_rank - 1]), None


def anchors_for_hub_rank(
    order: list[str], hubs: Mapping[str, uuid.UUID], project: Project, hub_rank: int
) -> tuple[uuid.UUID | None, uuid.UUID | None]:
    """P60 (ADR 0068): resolve a hub rank k to the equivalent `(before,
    after)` placement in the FULL band `order` (`hubs` = each member's hub):
    just before the same-hub peer now at hub rank k (the project itself
    excluded); k past the hub's last peer -> just after that last peer; no
    other project of the hub in the band, or k equal to its current hub rank
    (k past the end when it is already last) -> the project keeps its place.
    Other hubs' relative order is untouched (only the project moves).

    422 `BAD_RANK` below 1. No upper bound: past the end is "last in the
    hub", and the message never states a size."""

    if hub_rank < 1:
        raise CodedHTTPException(
            HTTP_422, "BAD_RANK", "That position is not in this priority column."
        )
    me = str(project.id)
    same_hub = [pid for pid in order if hubs.get(pid) == project.hub_id]
    peers = [pid for pid in same_hub if pid != me]
    # Its current hub rank (past the end counts as last): keep the place, so
    # re-entering the shown hub rank never moves it across other hubs.
    if not peers or min(hub_rank, len(peers) + 1) == same_hub.index(me) + 1:
        return anchors_for_rank(order, project, order.index(me) + 1)
    if hub_rank - 1 < len(peers):
        return uuid.UUID(peers[hub_rank - 1]), None
    return None, uuid.UUID(peers[-1])


@dataclass(frozen=True)
class OverallRankRequest:
    """P67 (ADR 0076 R67-6): a rank typed as the continuous number, global
    (`to_overall_rank`) or within the hub (`to_hub_overall_rank`)."""

    to_overall_rank: int | None = None
    to_hub_overall_rank: int | None = None

    @property
    def given(self) -> bool:
        return self.to_overall_rank is not None or self.to_hub_overall_rank is not None


def _outside_band(band: str, first: int, last: int, *, hub: bool) -> CodedHTTPException:
    where = f"{band} ranks in this hub" if hub else f"{band} ranks"
    return CodedHTTPException(
        HTTP_422,
        "RANK_OUTSIDE_BAND",
        f"That rank is outside {band}. {where} are {first}\u2013{last}.",
    )


async def resolve_overall_rank(
    db: AsyncSession, project: Project, band: str, overall: OverallRankRequest | None
) -> tuple[int | None, int | None]:
    """P67 (ADR 0076 R67-6): the in-band `(to_rank, hub_rank)` an overall
    number stands for, read from `band_sizes` (full band, every hub; the
    same numbers the reads serve). A number outside the project's own band
    range is 422 `RANK_OUTSIDE_BAND`, the message naming the range (typing
    never changes the band). `(None, None)` when no overall number was sent.
    The caller has run `check_rankable` (ranked, one rank field only)."""

    if overall is None or not overall.given:
        return None, None
    numbers = (await band_sizes(db)).overall(project.id)
    if overall.to_overall_rank is not None:
        first, last = numbers["overall_rank_first"], numbers["overall_rank_last"]
        if first is None or last is None:
            raise _unranked_now()
        if not first <= overall.to_overall_rank <= last:
            raise _outside_band(band, first, last, hub=False)
        return overall.to_overall_rank - first + 1, None
    hub_rank = overall.to_hub_overall_rank
    first, last = numbers["hub_overall_rank_first"], numbers["hub_overall_rank_last"]
    if hub_rank is None or first is None or last is None:
        raise _unranked_now()
    if not first <= hub_rank <= last:
        raise _outside_band(band, first, last, hub=True)
    return None, hub_rank - first + 1


def _unranked_now() -> CodedHTTPException:
    """P67-69-R01 (security I-2): the project lost its rank between
    `check_rankable` and the band read (a concurrent edit): the same 409
    `NOT_RANKABLE` as `check_rankable`, never an assertion (a 500)."""

    return CodedHTTPException(
        status.HTTP_409_CONFLICT,
        "NOT_RANKABLE",
        "Only a schedulable project with a priority has a position in its column.",
    )


def _positions(
    order: list[str], hubs: Mapping[str, uuid.UUID], project: Project
) -> tuple[int | None, int | None]:
    """(global `band_rank`, `hub_rank`) of `project` in `order`."""

    me = str(project.id)
    if me not in order:
        return None, None
    same_hub = [pid for pid in order if hubs.get(pid) == project.hub_id]
    return order.index(me) + 1, same_hub.index(me) + 1


def _resolve_rank_request(
    order: list[str],
    hubs: Mapping[str, uuid.UUID],
    project: Project,
    *,
    before: uuid.UUID | None,
    after: uuid.UUID | None,
    to_rank: int | None,
    hub_rank: int | None,
) -> tuple[uuid.UUID | None, uuid.UUID | None]:
    if to_rank is not None:
        return anchors_for_rank(order, project, to_rank)
    if hub_rank is not None:
        return anchors_for_hub_rank(order, hubs, project, hub_rank)
    return before, after


def _placed_order(
    order: list[str], project: Project, before: uuid.UUID | None, after: uuid.UUID | None
) -> list[str]:
    try:
        return place(
            order,
            str(project.id),
            before=str(before) if before is not None else None,
            after=str(after) if after is not None else None,
        )
    except BandRankError as exc:
        if exc.code == "BOTH_ANCHORS":
            raise CodedHTTPException(
                HTTP_422, "BOTH_ANCHORS", "Give before_project_id or after_project_id, not both."
            ) from exc
        raise _not_same_band() from exc


async def preview_band_rank_move(
    db: AsyncSession,
    project: Project,
    principal: Principal,
    *,
    before: uuid.UUID | None,
    after: uuid.UUID | None,
    to_rank: int | None = None,
    hub_rank: int | None = None,
    overall: OverallRankRequest | None = None,
) -> PriorityPreviewResponse:
    """Contract §2: the priority preview's machinery (one snapshot, the
    in-process greedy pair, the ADR 0015 §4 diff) with the project re-ranked
    instead of re-banded. `unchanged` (no token, nothing computed) when the
    placement leaves the band's order as it is. Writes nothing. A `to_rank`
    is resolved to its anchors here (`anchors_for_rank`); the token binds
    both, so the confirm re-resolves it under the lock and any band change
    in between is 409 `PREVIEW_STALE`."""

    band = await check_rankable(
        db, principal, project, before=before, after=after, to_rank=to_rank, hub_rank=hub_rank,
        overall=overall,
    )
    if overall is not None and overall.given:
        to_rank, hub_rank = await resolve_overall_rank(db, project, band, overall)
    target = ProjectPriority(band)
    common: dict[str, Any] = {
        "project_id": project.id,
        "from_priority": target,
        "to_priority": target,
    }
    order, hubs = await band_order_with_hubs(db, band)
    before, after = _resolve_rank_request(
        order, hubs, project, before=before, after=after, to_rank=to_rank, hub_rank=hub_rank
    )
    if _placed_order(order, project, before, after) == order:
        return PriorityPreviewResponse(
            result="unchanged",
            baseline_run_id=None,
            preview_token=None,
            moved=None,
            summary=_empty_summary(),
            changes=[],
            hidden_count=0,
            elapsed_ms=None,
            **common,
        )

    started = time.perf_counter()
    snap = await _rank_snapshot(
        db, project, band, before=before, after=after, to_rank=to_rank, hub_rank=hub_rank,
        overall=overall,
    )
    active_id = snap.active_run.id if snap.active_run is not None else None
    base_output, output = await run_greedy_pair_capped(snap)
    before_outcomes = outcomes_from_output(base_output)
    after_outcomes = outcomes_from_output(output)
    changes, summary, hidden = await _diff(
        db, principal, project, before_outcomes, after_outcomes, output
    )
    elapsed_ms = round((time.perf_counter() - started) * 1000)
    logger.info(
        "band rank preview computed",
        extra={"project_id": str(project.id), "elapsed_ms": elapsed_ms,
               "affected": summary.affected, "hidden_count": hidden},
    )
    return PriorityPreviewResponse(
        result="preview", baseline_run_id=active_id, preview_token=snap.token,
        moved=_moved(project.id, before_outcomes, after_outcomes), summary=summary,
        changes=changes, hidden_count=hidden, elapsed_ms=elapsed_ms,
        note=NO_ACTIVE_RUN_NOTE if active_id is None else None, **common,
    )


def _add_rank_audit(
    db: AsyncSession,
    project: Project,
    principal: Principal,
    *,
    band: str,
    from_rank: int | None,
    before: uuid.UUID | None,
    after: uuid.UUID | None,
    recalc: RecalcStatus,
    baseline_id: uuid.UUID | None,
    schedule_run_id: uuid.UUID | None = None,
    requested_rank: int | None = None,
    requested_hub_rank: int | None = None,
    overall: OverallRankRequest | None = None,
) -> None:
    """The one `project.band_rank_move` row (contract §3). Ids, the band and
    ranks only, never project data. A `to_rank` request (2026-11-17) logs
    the anchors as sent (null) plus `requested_rank`."""

    after_state: dict[str, str | int | None] = {
        "project_id": str(project.id),
        "band": band,
        "from_rank": from_rank,
        "to_rank": project.band_rank,
        "before_project_id": str(before) if before is not None else None,
        "after_project_id": str(after) if after is not None else None,
        "recalc_status": recalc,
        "baseline_run_id": str(baseline_id) if baseline_id is not None else None,
    }
    if schedule_run_id is not None:
        after_state["schedule_run_id"] = str(schedule_run_id)
    if requested_rank is not None:
        after_state["requested_rank"] = requested_rank
    if requested_hub_rank is not None:
        after_state["requested_hub_rank"] = requested_hub_rank
    # P67 (ADR 0076): the number as typed, when it was an overall number.
    if overall is not None and overall.to_overall_rank is not None:
        after_state["requested_overall_rank"] = overall.to_overall_rank
    if overall is not None and overall.to_hub_overall_rank is not None:
        after_state["requested_hub_overall_rank"] = overall.to_hub_overall_rank
    db.add(
        AuditLogEntry(
            actor_user_id=principal.user_id,
            action=RANK_AUDIT_ACTION,
            entity_type="Project",
            entity_id=str(project.id),
            hub_id=project.hub_id,
            before_state={"project_id": str(project.id), "band": band, "band_rank": from_rank},
            after_state=after_state,
        )
    )


async def confirm_band_rank_move(
    db: AsyncSession,
    project: Project,
    principal: Principal,
    *,
    before: uuid.UUID | None,
    after: uuid.UUID | None,
    preview_token: str,
    to_rank: int | None = None,
    hub_rank: int | None = None,
    defer: bool = False,
    overall: OverallRankRequest | None = None,
) -> PriorityMoveResponse:
    """Contract §3: the priority confirm's lifecycle for a re-rank.
    ADR 0069: `defer=True` writes the re-rank but applies no run (`deferred`). The
    route has taken the band-rank lock and re-read the project. Under the
    dispatch lock: the token is checked against a fresh snapshot (409
    `PREVIEW_STALE`, nothing written), the band renumbered with the project
    at its new place (`services.band_rank.place_in_band`), the project
    marked stale and audited, then the "after" greedy pass persisted and
    activated in-process (`applied`), or `deferred` when a worker run is in
    flight. A placement that changes nothing is `unchanged`: no write, audit
    or run. A `to_rank` is resolved against the band read here, under the
    route's band-rank lock (after lookup, authz, rate limit and the scope
    re-check, P36-R01)."""

    band = await check_rankable(
        db, principal, project, before=before, after=after, to_rank=to_rank, hub_rank=hub_rank,
        overall=overall,
    )
    if overall is not None and overall.given:
        to_rank, hub_rank = await resolve_overall_rank(db, project, band, overall)
    target = ProjectPriority(band)
    # P67 (ADR 0076): the band's offsets for the continuous numbers in the
    # response (a re-rank never changes any band's size).
    sizes = await band_sizes(db)
    band_offset = sizes.band_offset(target)
    hub_offset = sizes.hub_band_offset(target, project.hub_id)

    order, hubs = await band_order_with_hubs(db, band)
    sent_before, sent_after = before, after
    before, after = _resolve_rank_request(
        order, hubs, project, before=before, after=after, to_rank=to_rank, hub_rank=hub_rank
    )
    new_order = _placed_order(order, project, before, after)
    # P60 (ADR 0068): the project's global and hub rank after the move.
    new_band_rank, new_hub_rank = _positions(new_order, hubs, project)

    def response(recalc: RecalcStatus, **extra: Any) -> PriorityMoveResponse:
        return PriorityMoveResponse(
            project_id=project.id, priority_before=target, priority_after=target,
            recalc_status=recalc, band_rank=new_band_rank, hub_rank=new_hub_rank,
            overall_rank=None if new_band_rank is None else new_band_rank + band_offset,
            hub_overall_rank=None if new_hub_rank is None else new_hub_rank + hub_offset, **{
                "schedule_run_id": None, "baseline_run_id": None, "task_id": None, **extra,
            },
        )

    if new_order == order:
        return response("unchanged")

    await lock_band_ranks(db)  # re-entrant; the route took it first
    in_flight = (
        None if defer else await find_in_flight_run(db, trigger_reason=RANK_TRIGGER_REASON)
    )
    snap = await _rank_snapshot(
        db, project, band, before=before, after=after, to_rank=to_rank, hub_rank=hub_rank,
        overall=overall,
    )
    if snap.token != preview_token:
        raise _stale()

    from_rank = project.band_rank
    await place_in_band(db, project, before=before, after=after)
    project.schedule_stale = True

    if defer or in_flight is not None:
        _add_rank_audit(
            db,
            project,
            principal,
            band=band,
            from_rank=from_rank,
            before=sent_before,
            after=sent_after,
            recalc="deferred",
            baseline_id=None,
            requested_rank=to_rank,
            requested_hub_rank=hub_rank,
            overall=overall,
        )
        await db.commit()
        return response("deferred")

    started_at = datetime.now(UTC)
    base_output, output = await run_greedy_pair_capped(snap)
    active = snap.active_run
    run = await persist_solved_run(
        db,
        snap.schedule_input,
        output,
        solver=SolverType.GREEDY,
        trigger_reason=RANK_TRIGGER_REASON,
        actor_user_id=principal.user_id,
        activate=True,
        recalc_project_id=project.id,
    )
    run.started_at = started_at
    run.completed_at = datetime.now(UTC)
    db.add(run)
    baseline_id = active.id if active is not None else None
    _add_rank_audit(
        db,
        project,
        principal,
        band=band,
        from_rank=from_rank,
        before=sent_before,
        after=sent_after,
        recalc="applied",
        baseline_id=baseline_id,
        schedule_run_id=run.id,
        requested_rank=to_rank,
        requested_hub_rank=hub_rank,
        overall=overall,
    )
    await db.flush()

    before_outcomes = outcomes_from_output(base_output)
    after_outcomes = await stored_outcomes(db, run.id)
    changes, summary, hidden = await _diff(
        db, principal, project, before_outcomes, after_outcomes, output
    )
    moved = _moved(project.id, before_outcomes, after_outcomes)

    await db.commit()
    try:
        publish_progress(str(run.id), status="completed", percent=100.0)
    except Exception:  # noqa: BLE001 - SSE is a courtesy; the run is committed
        logger.warning("band rank move: could not publish run completion", exc_info=True)

    return response(
        "applied", schedule_run_id=run.id, baseline_run_id=baseline_id,
        moved=moved, summary=summary, changes=changes, hidden_count=hidden,
    )
