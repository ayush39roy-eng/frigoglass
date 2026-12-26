"""Effort per week of a stored run row (ADR 0032, FTE gates speed).

Since ADR 0032 a design row of a non-frozen project spans
`ceil(duration_weeks / fte)` elapsed weeks while `duration_weeks` stays the
**effort** figure. Load figures sum effort, never the elapsed span (I6;
DOMAIN_RULES "Capacity supply"). A per-week view of a row therefore spreads
its `duration_weeks` over the weeks the row occupies, so the weeks sum back to
`duration_weeks` exactly:

- Not Started / Done rows, frozen projects, and any row without a usable
  progress split: `duration_weeks / (end_week − start_week + 1)` on every week
  of `[start_week, end_week]`.
- In Progress / Blocked rows (live status, non-frozen project): the stored
  row runs from `actual_start_week` to the end of the booked tail. The tail
  starts at `max(run.current_week, pred_end + 1, start_week)` (the
  scheduler's own rule, DOMAIN_RULES "How progress feeds a schedule run";
  `pred_end` from the same run's rows and the project's own DAG: the run's
  workflow snapshot plus its project-only steps' successor edges, R69-6). The
  remaining effort `derive_remaining(duration, percent, override)` (the
  scheduler's function, clamped to `[0, duration]` and to the tail's length)
  is spread over the tail,
  and the done effort (`duration − remaining`) over the weeks before it. When
  either part has no weeks, the whole row is spread evenly instead.

- Pinned rows (P40, ADR 0054 R40-3, I48 (c)): `duration_weeks` spread evenly
  over the row's window, whatever the live status; a pin is a placement, so
  no tail split applies.

Nothing here re-schedules anything: it only reads stored run rows and the
live progress fields that the run was computed from.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from models.enums import WorkflowStepStatus
from models.project import Project
from models.schedule import ScheduleRun, ScheduleRunProjectStep
from models.workflow import ProjectWorkflowStep, WorkflowStepTemplate
from scheduling.workflow import derive_remaining
from services.run_row_leaders import split_weekly

_TAIL_STATUSES = frozenset({WorkflowStepStatus.IN_PROGRESS, WorkflowStepStatus.BLOCKED})


def spread_effort(
    start_week: int,
    end_week: int,
    duration_weeks: int,
    *,
    tail_start_week: int | None = None,
    remaining_weeks: int | None = None,
) -> dict[int, float]:
    """`{week: effort}` for one row; the values sum to `duration_weeks`.

    Without a tail (`tail_start_week` / `remaining_weeks` is `None`) the effort
    is spread evenly over `[start_week, end_week]`. With one, the remaining
    effort goes on `[tail_start_week, end_week]` and the rest before it.
    """

    if duration_weeks <= 0 or end_week < start_week:
        return {}
    if (
        tail_start_week is not None
        and remaining_weeks is not None
        and start_week < tail_start_week <= end_week
    ):
        tail_len = end_week - tail_start_week + 1
        # Capped at the tail's length: at FTE <= 1 effort never exceeds the
        # elapsed weeks, and a run that is stale against the live progress
        # (e.g. percent edited after the run) must not book more than one
        # effort week per booked week. The excess stays in the done part, so
        # the row still sums to `duration_weeks`.
        remaining = min(max(remaining_weeks, 0), duration_weeks, tail_len)
        done = duration_weeks - remaining
        past_len = tail_start_week - start_week
        if done > 0 and remaining > 0:
            out = {w: done / past_len for w in range(start_week, tail_start_week)}
            out.update({w: remaining / tail_len for w in range(tail_start_week, end_week + 1)})
            return out
    per_week = duration_weeks / (end_week - start_week + 1)
    return {w: per_week for w in range(start_week, end_week + 1)}


def segment_fte_by_week(leader_segments: Any) -> dict[int, float] | None:
    """P65-R01: `{week: fte}` from a run row's stored `leader_segments`
    (each segment's `fte`, stored at run time). None when the row has no
    segments or any segment lacks a usable `fte` (then the even spread
    applies, as for rows persisted before P65-R01). Weeks no segment covers
    are absent (they book nobody)."""

    if not leader_segments:
        return None
    out: dict[int, float] = {}
    for seg in leader_segments:
        try:
            fte = float(seg["fte"])
            frm, to = int(seg["from_week"]), int(seg["to_week"])
        except (KeyError, TypeError, ValueError):
            return None
        if not fte > 0:
            return None
        for w in range(frm, to + 1):
            out[w] = fte
    return out or None


def spread_by_fte(
    first_week: int, last_week: int, amount: float, fte_by_week: Mapping[int, float]
) -> dict[int, float]:
    """P65-R01 (R65-8 as amended): `amount` of effort over `first_week ..
    last_week` at each week's leader FTE, the remainder on the last week that
    has a leader, so the values sum to `amount` and no week books more than
    its leader's FTE (the engine ends the span at the first week where the
    cumulative FTE reaches the effort). A week without a leader books 0. With
    no led week at all, the even spread."""

    weeks = range(first_week, last_week + 1)
    led = [w for w in weeks if fte_by_week.get(w, 0) > 0]
    if amount <= 0 or not led:
        return {} if amount <= 0 else {w: amount / len(weeks) for w in weeks}
    out: dict[int, float] = dict.fromkeys(weeks, 0.0)
    left = float(amount)
    for w in led[:-1]:
        take = min(fte_by_week[w], left)
        out[w] = take
        left -= take
    out[led[-1]] = left
    return out


def _snapshot_predecessors(snapshot: dict[str, Any] | None) -> dict[str, tuple[str, ...]]:
    out: dict[str, tuple[str, ...]] = {}
    if not snapshot:
        return out
    for workflow in snapshot.get("workflows", []):
        for step in workflow.get("steps", []):
            try:
                out[str(step["step_id"])] = tuple(str(p) for p in step.get("predecessor_ids") or ())
            except (KeyError, TypeError):
                continue
    return out


async def step_predecessors_for_run(
    db: AsyncSession, run: ScheduleRun
) -> dict[str, tuple[str, ...]]:
    """`{step_id: predecessor ids}` as recorded on the run's workflow snapshot
    (ADR 0009, I15), filled in from the current templates for older runs."""

    current = {
        t.id: tuple(t.predecessor_ids or ())
        for t in (await db.execute(select(WorkflowStepTemplate))).scalars().all()
    }
    return {**current, **_snapshot_predecessors(run.workflow_snapshot)}


async def project_step_predecessors_for_run(
    db: AsyncSession, run: ScheduleRun, project_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, dict[str, tuple[str, ...]]]:
    """P67-69-R01: `{project_id: {step_id: predecessor ids}}`, the project's
    own DAG as the engine builds it (R69-6 as ruled): the run's workflow
    predecessors (`step_predecessors_for_run`, which carries each
    project-only step's own predecessors) plus, for this project only, each
    of its project-only steps added to its successors' predecessors. A
    removed step stays in (its id is never reused; a run that did not have
    it has no row for it, so the edge is inert)."""

    pids = list(project_ids)
    base = await step_predecessors_for_run(db, run)
    out: dict[uuid.UUID, dict[str, tuple[str, ...]]] = {pid: base for pid in pids}
    if not pids:
        return out
    own = (
        await db.execute(
            select(
                WorkflowStepTemplate.project_id,
                WorkflowStepTemplate.id,
                WorkflowStepTemplate.successor_ids,
            )
            .where(WorkflowStepTemplate.project_id.in_(pids))
            .order_by(WorkflowStepTemplate.id)
        )
    ).all()
    for pid, step_id, successors in own:
        if pid is None or not successors:
            continue
        mine = out[pid] if out[pid] is not base else dict(base)
        for succ in successors:
            preds = mine.get(str(succ), ())
            if step_id not in preds:
                mine[str(succ)] = (*preds, step_id)
        out[pid] = mine
    return out


@dataclass(frozen=True)
class _Progress:
    status: WorkflowStepStatus
    percent_complete: int
    remaining_weeks_override: int | None


async def weekly_effort_for_rows(
    db: AsyncSession, run: ScheduleRun, rows: Sequence[ScheduleRunProjectStep]
) -> dict[uuid.UUID, dict[int, float]]:
    """`{row.id: {week: effort}}` for the given rows of `run` (module rules).
    Skipped rows get an empty map. Each map sums to the row's
    `duration_weeks`."""

    return (await _weekly_effort(db, run, rows))[0]


async def engineer_effort_for_rows(
    db: AsyncSession, run: ScheduleRun, rows: Sequence[ScheduleRunProjectStep]
) -> dict[uuid.UUID, dict[uuid.UUID, dict[int, float]]]:
    """`{row.id: {engineer_id: {week: effort}}}`: each row's weekly effort
    (`weekly_effort_for_rows`) split over the engineers it books
    (`services.run_row_leaders.split_weekly`). ADR 0075 R66-8: a team row
    gives each member `fte(m) / F` of every week, or `1 / k` on a frozen,
    Done or pinned row, so each member's total is `d × share` and the row
    still sums to `d`. A handover row (ADR 0074, old runs) gives each week
    to that week's leader; a single row to its assignee."""

    weekly, fixed = await _weekly_effort(db, run, rows)
    return {
        r.id: {
            eid: dict(parts)
            for eid, parts in split_weekly(
                r, weekly.get(r.id, {}).items(), fixed=r.id in fixed
            ).items()
        }
        for r in rows
    }


async def _weekly_effort(
    db: AsyncSession, run: ScheduleRun, rows: Sequence[ScheduleRunProjectStep]
) -> tuple[dict[uuid.UUID, dict[int, float]], set[uuid.UUID]]:
    """`weekly_effort_for_rows` plus the ids of the fixed rows (frozen
    project, pinned, or live Done: R66-8's `d / k` rows)."""

    live_rows = [r for r in rows if not r.skipped and r.duration_weeks > 0]
    if not live_rows:
        return {r.id: {} for r in rows}, set()

    project_ids = {r.project_id for r in live_rows}
    progress: dict[tuple[uuid.UUID, str], _Progress] = {}
    frozen: set[uuid.UUID] = set()
    for pid, step_id, status, pct, override, is_frozen in (
        await db.execute(
            select(
                ProjectWorkflowStep.project_id,
                ProjectWorkflowStep.step_template_id,
                ProjectWorkflowStep.status,
                ProjectWorkflowStep.percent_complete,
                ProjectWorkflowStep.remaining_weeks_override,
                Project.frozen,
            )
            .join(Project, Project.id == ProjectWorkflowStep.project_id)
            .where(ProjectWorkflowStep.project_id.in_(project_ids))
        )
    ).all():
        progress[(pid, step_id)] = _Progress(status, pct, override)
        if is_frozen:
            frozen.add(pid)

    tail_rows = [
        r
        for r in live_rows
        if r.project_id not in frozen
        and not r.pinned
        and (p := progress.get((r.project_id, r.step_template_id))) is not None
        and p.status in _TAIL_STATUSES
    ]
    ends: dict[uuid.UUID, dict[str, int]] = defaultdict(dict)
    preds: Mapping[uuid.UUID, Mapping[str, tuple[str, ...]]] = {}
    if tail_rows:
        tail_projects = {r.project_id for r in tail_rows}
        preds = await project_step_predecessors_for_run(db, run, tail_projects)
        for pid, step_id, end in (
            await db.execute(
                select(
                    ScheduleRunProjectStep.project_id,
                    ScheduleRunProjectStep.step_template_id,
                    ScheduleRunProjectStep.end_week,
                ).where(
                    ScheduleRunProjectStep.schedule_run_id == run.id,
                    ScheduleRunProjectStep.project_id.in_(tail_projects),
                )
            )
        ).all():
            ends[pid][step_id] = end
    tail_ids = {r.id for r in tail_rows}

    out: dict[uuid.UUID, dict[int, float]] = {}
    fixed: set[uuid.UUID] = set()
    for r in rows:
        if r.skipped or r.duration_weeks <= 0:
            out[r.id] = {}
            continue
        live = progress.get((r.project_id, r.step_template_id))
        if (
            r.project_id in frozen
            or r.pinned
            or (live is not None and live.status == WorkflowStepStatus.DONE)
        ):
            fixed.add(r.id)
        # P65-R01 (R65-8 as amended, runs stored before p75a): a handover row
        # of a non-frozen project, not pinned and not Done, books each week at
        # that week's leader FTE. Frozen, Done and pinned rows keep the even
        # spread (I10). A team row (ADR 0075) has no segments: the row's own
        # spread below, split per member by `split_weekly`.
        fte_weeks = (
            segment_fte_by_week(getattr(r, "leader_segments", None))
            if r.project_id not in frozen
            and not r.pinned
            and (live is None or live.status != WorkflowStepStatus.DONE)
            else None
        )
        if r.id not in tail_ids:
            out[r.id] = (
                spread_by_fte(r.start_week, r.end_week, r.duration_weeks, fte_weeks)
                if fte_weeks is not None
                else spread_effort(r.start_week, r.end_week, r.duration_weeks)
            )
            continue
        p = progress[(r.project_id, r.step_template_id)]
        mine = ends[r.project_id]
        step_preds = preds.get(r.project_id, {}).get(r.step_template_id, ())
        pred_ends = [mine[s] for s in step_preds if s in mine]
        tail_start = max(
            run.current_week, (max(pred_ends) + 1) if pred_ends else r.start_week, r.start_week
        )
        remaining = derive_remaining(
            r.duration_weeks, p.percent_complete, p.remaining_weeks_override
        )
        if fte_weeks is not None:
            out[r.id] = _tail_by_fte(r, tail_start, remaining, fte_weeks)
            continue
        out[r.id] = spread_effort(
            r.start_week,
            r.end_week,
            r.duration_weeks,
            tail_start_week=tail_start,
            remaining_weeks=remaining,
        )
    return out, fixed


def _tail_by_fte(
    r: ScheduleRunProjectStep, tail_start: int, remaining: int, fte_weeks: Mapping[int, float]
) -> dict[int, float]:
    """P65-R01: an In Progress / Blocked handover row. The done effort is
    spread evenly before the tail (as `spread_effort`); the remaining effort
    goes on the tail at each week's leader FTE. Without a split (no tail
    inside the row, or nothing done / left) the whole row is FTE-weighted."""

    if r.start_week < tail_start <= r.end_week:
        tail_len = r.end_week - tail_start + 1
        left = min(max(remaining, 0), r.duration_weeks, tail_len)
        done = r.duration_weeks - left
        if done > 0 and left > 0:
            past_len = tail_start - r.start_week
            out = {w: done / past_len for w in range(r.start_week, tail_start)}
            out.update(spread_by_fte(tail_start, r.end_week, left, fte_weeks))
            return out
    return spread_by_fte(r.start_week, r.end_week, r.duration_weeks, fte_weeks)


def effort_from(weekly: Mapping[int, float], first_week: int) -> float:
    """Σ effort on weeks `>= first_week`."""

    return sum(v for w, v in weekly.items() if w >= first_week)


__all__ = [
    "effort_from",
    "engineer_effort_for_rows",
    "project_step_predecessors_for_run",
    "spread_effort",
    "step_predecessors_for_run",
    "weekly_effort_for_rows",
]
