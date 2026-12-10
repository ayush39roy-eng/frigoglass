"""P65 (ADR 0074, DOMAIN_RULES "Several leaders by week range", R65-1 … R65-5,
R65-8): a project's leader schedule.

- `read_leaders` builds the `GET /projects/{id}/leaders` read model.
- `replace_leaders` is the `PUT` (Super Admin only, checked by the router):
  R65-2 shape checks, the ADR 0059 version check (409 `EDIT_CONFLICT`, field
  `leaders`), the engineer checks under `FOR SHARE`, then the rows replaced,
  `leader_engineer_id` set per R65-3, `project_leader_history` (R38-6),
  audit `project.leaders` and `schedule_stale`.
- `ensure_no_leader_schedule` is R65-1's guard on the single-leader writes
  (PATCH, register batch): 422 `LEADER_SCHEDULE_SET`.
- `load_leader_schedules` loads rows in the engine's `LeaderSpan` shape for
  P65-T03 part 2 (the engine input).

**Lock order (R38-5, R36-8).** Like the leader PATCH with `base`: the named
engineers (and the stored current leader) `FOR SHARE` in id order, then the
project row `FOR UPDATE`. No band rank is written, so the band-rank lock is
not taken. Callers look up and authorise with plain SELECTs first (P36-R01).

**Inactive engineers.** R65-2 refuses an inactive engineer (as R38-4: a
*changed* leader must be active), so a row that is already stored unchanged
(same engineer and weeks) may keep a since-deactivated engineer: their weeks
simply stop supplying (R65-5). The current leader picked by R65-3 must still
be active on an open project (I42), else 422 `LEADER_INACTIVE`.

No financial field is read or written here.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import delete, exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from api.errors import HTTP_422, CodedHTTPException
from core.principal import Principal
from models.audit import AuditLogEntry
from models.engineer import Engineer, EngineerInactivePeriod
from models.enums import NON_SCHEDULABLE_STATUSES
from models.project import Project
from models.project_leader import ProjectLeader
from scheduling.types import LeaderSpan
from scheduling.weeks import MAX_ABSOLUTE_WEEK, year_relative_to_abs
from schemas.gantt import GanttLeaderSegment
from schemas.project_leaders import (
    MAX_LEADER_ROWS,
    ProjectLeaderRowRead,
    ProjectLeaderRowWrite,
    ProjectLeadersRead,
    ProjectLeadersWrite,
)
from services.edit_conflict import AuditRef, FieldConflict, path_changed, raise_edit_conflict
from services.engineer_status import (
    CAUSE_PROJECT_UPDATE,
    CLOSED_STATUSES,
    leader_inactive_error,
    lock_engineers,
    record_leader_change,
)
from services.plan_clock import PlanClock

#: Audit action of a leader-schedule write (R65-1).
AUDIT_PROJECT_LEADERS = "project.leaders"
#: The `EDIT_CONFLICT` field name of a stale `base_version`.
CONFLICT_FIELD = "leaders"
#: The second `EDIT_CONFLICT` entry: `current_value` is the stored version.
VERSION_CONFLICT_FIELD = "version"

LEADER_SCHEDULE_SET = "LEADER_SCHEDULE_SET"
LEADER_SCHEDULE_SET_MESSAGE = (
    "This project has a leader schedule. Edit the leader schedule to change its leader."
)


# --- Errors ---------------------------------------------------------------------------


def _row_error(index: int, field: str, msg: str, code: str) -> dict[str, Any]:
    return {"loc": ["body", "rows", index, field], "msg": msg, "type": code.lower()}


def _coded(code: str, errors: list[dict[str, Any]]) -> CodedHTTPException:
    return CodedHTTPException(HTTP_422, code, errors)


def leader_schedule_set_error(loc: Sequence[str | int] | None = None) -> CodedHTTPException:
    """R65-1: a single-leader write on a project with a leader schedule."""

    return CodedHTTPException(
        HTTP_422,
        LEADER_SCHEDULE_SET,
        [
            {
                "loc": list(loc) if loc is not None else ["body", "leader_engineer_id"],
                "msg": LEADER_SCHEDULE_SET_MESSAGE,
                "type": LEADER_SCHEDULE_SET.lower(),
            }
        ],
    )


# --- Pure helpers ---------------------------------------------------------------------


@dataclass(frozen=True)
class LeaderRange:
    """One schedule row, independent of storage (R65-2 / R65-3)."""

    engineer_id: uuid.UUID
    from_week: int
    to_week: int | None
    time_pct: int = 100

    def covers(self, week: int) -> bool:
        return self.from_week <= week and (self.to_week is None or week <= self.to_week)

    def as_json(self) -> dict[str, Any]:
        return {
            "engineer_id": str(self.engineer_id),
            "from_week": self.from_week,
            "to_week": self.to_week,
            "time_pct": self.time_pct,
        }


def sort_ranges(rows: Iterable[LeaderRange]) -> list[LeaderRange]:
    return sorted(rows, key=lambda r: (r.from_week, str(r.engineer_id)))


def current_leader_for(rows: Sequence[LeaderRange], week: int) -> uuid.UUID | None:
    """R65-3: the engineer of the row covering `week`; else the next row to
    start after it; else the last row. None for no rows."""

    ordered = sort_ranges(rows)
    if not ordered:
        return None
    for row in ordered:
        if row.covers(week):
            return row.engineer_id
    for row in ordered:
        if row.from_week > week:
            return row.engineer_id
    return ordered[-1].engineer_id


def check_shape(rows: Sequence[ProjectLeaderRowWrite]) -> list[LeaderRange]:
    """R65-2's shape rules, before any lock. Returns the rows sorted by
    `from_week`. Errors carry the row's index in the request.

    422 `LEADER_TOO_MANY` (more than 8 rows) → `LEADER_BAD_RANGE` (a week
    outside 1..5200, `to_week < from_week`, or `time_pct` outside 1..100) →
    `LEADER_OPEN_NOT_LAST` (an open-ended row that is not the last after
    sorting) → `LEADER_RANGES_OVERLAP`."""

    if len(rows) > MAX_LEADER_ROWS:
        raise _coded(
            "LEADER_TOO_MANY",
            [
                {
                    "loc": ["body", "rows"],
                    "msg": f"A project can have at most {MAX_LEADER_ROWS} leader rows.",
                    "type": "leader_too_many",
                }
            ],
        )
    bad: list[dict[str, Any]] = []
    for i, row in enumerate(rows):
        if not 1 <= row.from_week <= MAX_ABSOLUTE_WEEK:
            bad.append(
                _row_error(
                    i, "from_week", f"From week must be 1..{MAX_ABSOLUTE_WEEK}.",
                    "LEADER_BAD_RANGE",
                )
            )
        if row.to_week is not None and not row.from_week <= row.to_week <= MAX_ABSOLUTE_WEEK:
            bad.append(
                _row_error(
                    i, "to_week",
                    f"To week must be on or after the from week, and at most "
                    f"{MAX_ABSOLUTE_WEEK}.",
                    "LEADER_BAD_RANGE",
                )
            )
        if not 1 <= row.time_pct <= 100:
            bad.append(
                _row_error(i, "time_pct", "% of time must be 1..100.", "LEADER_BAD_RANGE")
            )
    if bad:
        raise _coded("LEADER_BAD_RANGE", bad)

    indexed = sorted(enumerate(rows), key=lambda ir: (ir[1].from_week, ir[0]))
    open_not_last = [
        _row_error(
            i, "to_week", "Only the last row (by from week) may be open-ended.",
            "LEADER_OPEN_NOT_LAST",
        )
        for pos, (i, row) in enumerate(indexed)
        if row.to_week is None and pos != len(indexed) - 1
    ]
    if open_not_last:
        raise _coded("LEADER_OPEN_NOT_LAST", open_not_last)
    overlaps: list[dict[str, Any]] = []
    # The furthest end so far (only the last row may be open, checked above),
    # so a long range is compared with every later row, not just the next.
    reach: ProjectLeaderRowWrite | None = None
    for i, row in indexed:
        if reach is not None:
            assert reach.to_week is not None
            if row.from_week <= reach.to_week:
                overlaps.append(
                    _row_error(
                        i, "from_week",
                        f"Weeks {row.from_week}.."
                        f"{row.to_week if row.to_week is not None else 'open'} overlap the "
                        f"row {reach.from_week}..{reach.to_week}.",
                        "LEADER_RANGES_OVERLAP",
                    )
                )
        if row.to_week is not None and (
            reach is None or reach.to_week is None or row.to_week > reach.to_week
        ):
            reach = row
    if overlaps:
        raise _coded("LEADER_RANGES_OVERLAP", overlaps)
    return [
        LeaderRange(
            engineer_id=row.engineer_id,
            from_week=row.from_week,
            to_week=row.to_week,
            time_pct=row.time_pct,
        )
        for _, row in indexed
    ]


def leaders_version(rows: Sequence[ProjectLeader]) -> str:
    """Opaque version of the stored rows. Every write that stores rows gives
    them new ids, so the token changes; an empty schedule has one fixed
    token."""

    joined = "|".join(
        f"{r.id}:{r.engineer_id}:{r.from_week}:{r.to_week}:{r.time_pct}"
        for r in sorted(rows, key=lambda r: (r.from_week, str(r.id)))
    )
    return hashlib.sha256(f"p65-leaders:{joined}".encode()).hexdigest()[:32]


def _ranges_of(rows: Sequence[ProjectLeader]) -> list[LeaderRange]:
    return sort_ranges(
        LeaderRange(
            engineer_id=r.engineer_id, from_week=r.from_week, to_week=r.to_week,
            time_pct=r.time_pct,
        )
        for r in rows
    )


def _scheduling_key(rows: Sequence[LeaderRange]) -> list[tuple[str, int, int | None]]:
    """What the scheduler reads (R65-7: not `time_pct`)."""

    return [(str(r.engineer_id), r.from_week, r.to_week) for r in sort_ranges(rows)]


# --- Reads ----------------------------------------------------------------------------


async def load_leader_rows(db: AsyncSession, project_id: uuid.UUID) -> list[ProjectLeader]:
    """The project's stored rows by `from_week`."""

    return list(
        (
            await db.execute(
                select(ProjectLeader)
                .where(ProjectLeader.project_id == project_id)
                .order_by(ProjectLeader.from_week, ProjectLeader.id)
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )


async def has_leader_schedule(db: AsyncSession, project_id: uuid.UUID) -> bool:
    return bool(
        (
            await db.execute(
                select(exists().where(ProjectLeader.project_id == project_id))
            )
        ).scalar()
    )


async def projects_with_leader_schedule(
    db: AsyncSession, project_ids: Iterable[uuid.UUID]
) -> set[uuid.UUID]:
    ids = list(set(project_ids))
    if not ids:
        return set()
    return set(
        (
            await db.execute(
                select(ProjectLeader.project_id)
                .where(ProjectLeader.project_id.in_(ids))
                .distinct()
            )
        )
        .scalars()
        .all()
    )


async def read_leaders(db: AsyncSession, project: Project) -> ProjectLeadersRead:
    rows = await load_leader_rows(db, project.id)
    engineers: dict[uuid.UUID, Engineer] = {}
    if rows:
        engineers = {
            e.id: e
            for e in (
                await db.execute(
                    select(Engineer).where(Engineer.id.in_({r.engineer_id for r in rows}))
                )
            )
            .scalars()
            .all()
        }
    return ProjectLeadersRead(
        project_id=project.id,
        current_leader_engineer_id=project.leader_engineer_id,
        version=leaders_version(rows),
        rows=[
            ProjectLeaderRowRead(
                engineer_id=r.engineer_id,
                engineer_name=engineers[r.engineer_id].name,
                engineer_active=engineers[r.engineer_id].active,
                from_week=r.from_week,
                to_week=r.to_week,
                time_pct=r.time_pct,
            )
            for r in rows
        ],
    )


# --- R65-1 guard on the single-leader writes ------------------------------------------


async def ensure_no_leader_schedule(
    db: AsyncSession, project: Project, updates: dict[str, Any]
) -> None:
    """R65-1: a write that changes `leader_engineer_id` on a project with a
    leader schedule is 422 `LEADER_SCHEDULE_SET`. Re-sending the stored
    leader is not a change and passes.

    The project row is locked `FOR UPDATE` first (after the leader engineers'
    `FOR SHARE`, R38-5), so a concurrent `PUT /leaders` either committed its
    rows before this check or waits for this write."""

    if "leader_engineer_id" not in updates:
        return
    if updates["leader_engineer_id"] == project.leader_engineer_id:
        return
    await db.execute(select(Project.id).where(Project.id == project.id).with_for_update())
    if await has_leader_schedule(db, project.id):
        raise leader_schedule_set_error()


# --- The PUT --------------------------------------------------------------------------


async def _lock_project(db: AsyncSession, project: Project) -> None:
    await db.execute(
        select(Project)
        .where(Project.id == project.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


async def lock_for_leaders_write(
    db: AsyncSession, project: Project, body: ProjectLeadersWrite
) -> dict[uuid.UUID, Engineer]:
    """Engineers named by the body and the stored current leader `FOR SHARE`
    (id order, 503 `ENGINEER_STATUS_BUSY` on timeout), then the project row
    `FOR UPDATE`, re-read. Returns the locked engineers."""

    ids = {r.engineer_id for r in body.rows}
    if project.leader_engineer_id is not None:
        ids.add(project.leader_engineer_id)
    engineers = await lock_engineers(db, ids, share=True)
    await _lock_project(db, project)
    return engineers


async def check_base_version(
    db: AsyncSession,
    principal: Principal,
    project: Project,
    stored: Sequence[ProjectLeader],
    base_version: str | None,
    wanted: Sequence[LeaderRange],
) -> None:
    """ADR 0059: a `base_version` that is no longer the stored version is a
    409 `EDIT_CONFLICT` (the project PATCH's body) with two conflicts: field
    `leaders` (`your_value` = the requested rows, `current_value` = the
    stored rows, both `[{engineer_id, from_week, to_week, time_pct}]` by
    `from_week`) and field `version` (`your_value` = `base_version`,
    `current_value` = the stored version). Not raised when the request asks
    for exactly the stored schedule (not a change)."""

    if base_version is None or base_version == leaders_version(stored):
        return
    current = [r.as_json() for r in _ranges_of(stored)]
    requested = [r.as_json() for r in sort_ranges(wanted)]
    if current == requested:
        return
    refs = (AuditRef("Project", str(project.id), path_changed(CONFLICT_FIELD)),)

    def conflict(field: str, yours: Any, stored_value: Any) -> FieldConflict:
        return FieldConflict(
            entity="project",
            entity_id=str(project.id),
            label=project.name,
            field=field,
            your_value=yours,
            current_value=stored_value,
            refs=refs,
            hub_id=project.hub_id,
        )

    # Two entries: `leaders` (the stored rows) and `version` (the stored
    # token, so the editor can retry from it).
    await raise_edit_conflict(
        db,
        principal,
        [
            conflict(CONFLICT_FIELD, requested, current),
            conflict(VERSION_CONFLICT_FIELD, base_version, leaders_version(stored)),
        ],
    )


def check_engineers(
    project: Project,
    wanted: Sequence[LeaderRange],
    stored: Sequence[ProjectLeader],
    engineers: dict[uuid.UUID, Engineer],
    body_rows: Sequence[ProjectLeaderRowWrite],
    week: int,
) -> uuid.UUID | None:
    """422 `LEADER_UNKNOWN` / `LEADER_INACTIVE` (module docstring), then the
    R65-3 current leader (None for an empty schedule)."""

    unknown = [
        _row_error(i, "engineer_id", "Unknown engineer.", "LEADER_UNKNOWN")
        for i, r in enumerate(body_rows)
        if r.engineer_id not in engineers
    ]
    if unknown:
        raise _coded("LEADER_UNKNOWN", unknown)
    kept = {(r.engineer_id, r.from_week, r.to_week) for r in stored}
    inactive = [
        _row_error(
            i, "engineer_id",
            "This engineer is inactive and cannot lead a project. Choose an active engineer.",
            "LEADER_INACTIVE",
        )
        for i, r in enumerate(body_rows)
        if not engineers[r.engineer_id].active
        and (r.engineer_id, r.from_week, r.to_week) not in kept
    ]
    if inactive:
        raise _coded("LEADER_INACTIVE", inactive)
    leader = current_leader_for(wanted, week)
    if (
        leader is not None
        and not engineers[leader].active
        and project.status not in CLOSED_STATUSES
    ):
        raise leader_inactive_error(
            "The leader for the current week would be an inactive engineer. Change that row.",
            loc=["body", "rows"],
        )
    return leader


async def replace_leaders(
    db: AsyncSession,
    project: Project,
    body: ProjectLeadersWrite,
    wanted: Sequence[LeaderRange],
    engineers: dict[uuid.UUID, Engineer],
    principal: Principal,
    clock: PlanClock,
) -> None:
    """The PUT after `check_shape` (`wanted`), `lock_for_leaders_write`
    (`engineers`) and the scope re-check on the locked row (router). Nothing
    is committed. Raises before any write on every error."""

    stored = await load_leader_rows(db, project.id)
    await check_base_version(db, principal, project, stored, body.base_version, wanted)
    new_leader = check_engineers(project, wanted, stored, engineers, body.rows, clock.week)

    before_rows = _ranges_of(stored)
    leader_before = project.leader_engineer_id
    before_state: dict[str, Any] = {
        "leaders": [r.as_json() for r in before_rows],
        "leader_engineer_id": str(leader_before) if leader_before else None,
        "leader_is_provisional": project.leader_is_provisional,
    }

    await db.execute(delete(ProjectLeader).where(ProjectLeader.project_id == project.id))
    for r in wanted:
        db.add(
            ProjectLeader(
                id=uuid.uuid4(),
                project_id=project.id,
                engineer_id=r.engineer_id,
                from_week=r.from_week,
                to_week=r.to_week,
                time_pct=r.time_pct,
            )
        )
    if wanted:
        # R65-3: the server sets the current leader; a person chose it.
        project.leader_engineer_id = new_leader
        project.leader_is_provisional = False
    changed = (
        _scheduling_key(before_rows) != _scheduling_key(wanted)
        or project.leader_engineer_id != leader_before
    )
    if changed and project.status not in NON_SCHEDULABLE_STATUSES:
        project.schedule_stale = True
    await db.flush()
    if project.leader_engineer_id != leader_before:
        # R38-6 pattern: one history row when the current leader changed.
        await record_leader_change(
            db,
            project_id=project.id,
            old_leader_id=leader_before,
            new_leader_id=project.leader_engineer_id,
            cause=CAUSE_PROJECT_UPDATE,
            actor_user_id=principal.user_id,
            clock=clock,
        )
    db.add(
        AuditLogEntry(
            actor_user_id=principal.user_id,
            action=AUDIT_PROJECT_LEADERS,
            entity_type="Project",
            entity_id=str(project.id),
            hub_id=project.hub_id,
            before_state=before_state,
            after_state={
                "leaders": [r.as_json() for r in wanted],
                "leader_engineer_id": (
                    str(project.leader_engineer_id) if project.leader_engineer_id else None
                ),
                "leader_is_provisional": project.leader_is_provisional,
                "schedule_stale": project.schedule_stale,
            },
        )
    )


# --- Engine input (P65-T03 part 2) ----------------------------------------------------


async def load_leader_schedules(
    db: AsyncSession, project_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, tuple[LeaderSpan, ...]]:
    """Every listed project's schedule as the engine's `LeaderSpan`s, sorted
    by `from_week`, in one statement. A project without rows is absent
    (R65-4: scheduled from its single leader). `time_pct` is not part of the
    engine input (R65-7)."""

    ids = list(set(project_ids))
    if not ids:
        return {}
    rows = (
        await db.execute(
            select(
                ProjectLeader.project_id,
                ProjectLeader.engineer_id,
                ProjectLeader.from_week,
                ProjectLeader.to_week,
            )
            .where(ProjectLeader.project_id.in_(ids))
            .order_by(ProjectLeader.project_id, ProjectLeader.from_week, ProjectLeader.id)
        )
    ).all()
    out: dict[uuid.UUID, list[LeaderSpan]] = {}
    for r in rows:
        out.setdefault(r.project_id, []).append(
            LeaderSpan(engineer_id=str(r.engineer_id), from_week=r.from_week, to_week=r.to_week)
        )
    return {pid: tuple(spans) for pid, spans in out.items()}


def engine_leader_spans(spans: Iterable[LeaderSpan]) -> tuple[LeaderSpan, ...]:
    """`ProjectInput.leader_schedule`: sorted by `from_week`; `()` for none."""

    return tuple(sorted(spans, key=lambda s: s.from_week))


async def engineer_inactive_weeks(
    db: AsyncSession, engineer_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, tuple[tuple[int, int | None], ...]]:
    """`EngineerInput.inactive_weeks` of the listed engineers: each stored
    deactivation period as an absolute inclusive range `(d + 1, r)` (`r` the
    reactivation week, None while open), the whole-week rule of R38 /
    `scheduling.active_weeks.covered_plan_weeks`. Engineers without a period
    are absent. An empty range (reactivated in the deactivation week) is
    dropped."""

    ids = set(engineer_ids)
    if not ids:
        return {}
    rows = (
        await db.execute(
            select(EngineerInactivePeriod)
            .where(EngineerInactivePeriod.engineer_id.in_(ids))
            .order_by(
                EngineerInactivePeriod.engineer_id,
                EngineerInactivePeriod.from_plan_year,
                EngineerInactivePeriod.from_week,
                EngineerInactivePeriod.id,
            )
        )
    ).scalars().all()
    out: dict[uuid.UUID, list[tuple[int, int | None]]] = {}
    for p in rows:
        start = year_relative_to_abs(p.from_plan_year, p.from_week) + 1
        end: int | None = None
        if p.to_plan_year is not None and p.to_week is not None:
            end = year_relative_to_abs(p.to_plan_year, p.to_week)
            if end < start:
                continue
        out.setdefault(p.engineer_id, []).append((start, end))
    return {eid: tuple(ranges) for eid, ranges in out.items()}


def segments_json(
    segments: Sequence[tuple[str, int, int]] | None,
    fte_by_engineer: Mapping[str, float] | None = None,
) -> list[dict[str, Any]] | None:
    """The engine's `StepSchedule.leader_segments` as the run row's JSONB
    (`[{engineer_id, from_week, to_week, fte}]`); None stays None.

    P65-R01 (R65-8 as amended): `fte` is the segment leader's FTE in the
    run's own input, frozen with the row so the weekly effort split
    (`services.run_step_effort`) does not move when an FTE is edited later.
    Internal: the Gantt serves only `{engineer_id, engineer_name, from_week,
    to_week}`. Omitted when the engineer is not in the input."""

    if not segments:
        return None
    out: list[dict[str, Any]] = []
    for eid, frm, to in segments:
        entry: dict[str, Any] = {"engineer_id": eid, "from_week": int(frm), "to_week": int(to)}
        fte = (fte_by_engineer or {}).get(eid)
        if fte is not None:
            entry["fte"] = float(fte)
        out.append(entry)
    return out


# --- Run rows (R65-8) -----------------------------------------------------------------


def served_leader_segments(
    raw: Sequence[Any] | None, engineer_names: Mapping[uuid.UUID, str]
) -> list[GanttLeaderSegment] | None:
    """A run row's stored `leader_segments` (JSONB) as the Gantt serves them,
    names resolved from `engineer_names`. None for NULL / empty. A malformed
    entry (not written by this codebase) is skipped rather than failing the
    whole Gantt read."""

    if not raw:
        return None
    out: list[GanttLeaderSegment] = []
    for seg in raw:
        if not isinstance(seg, Mapping):
            continue
        try:
            engineer_id = uuid.UUID(str(seg["engineer_id"]))
            from_week = int(seg["from_week"])
            to_week = int(seg["to_week"])
        except (KeyError, TypeError, ValueError):
            continue
        out.append(
            GanttLeaderSegment(
                engineer_id=engineer_id,
                engineer_name=engineer_names.get(engineer_id, ""),
                from_week=from_week,
                to_week=to_week,
            )
        )
    out.sort(key=lambda s: s.from_week)
    return out or None
