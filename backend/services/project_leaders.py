"""P66 (ADR 0075, DOMAIN_RULES "Leader team", R66-1 … R66-3, R66-8,
R66-10): a project's leader team.

Storage (R66-1): `project_leaders` rows `(position, engineer_id)` only for a
team of 2 or more; a team of one is just `projects.leader_engineer_id`; no
leader is NULL and no rows. `position` 0 is always `leader_engineer_id`.

Writes go through the project's normal edit path (`api.routers.projects`):

- `take_team_write` turns the request's `leader_engineer_ids` (and / or the
  single-field `leader_engineer_id`) into the target team, before any lock:
  422 `LEADER_TEAM_TOO_LARGE`, `LEADER_DUPLICATE`, `LEADER_IDS_MISMATCH`.
- `check_team_members` runs under the engineers' `FOR SHARE` (R38-5 order:
  engineers, then the project row): 422 `UNKNOWN_LEADER`, `LEADER_INACTIVE`,
  `LEADER_NOT_IN_CAPACITY_HUB`, `LEADER_CAT_NOT_ALLOWED` (R66-2) for the
  members the write adds.
- `write_team` replaces the rows.

The ADR 0074 week-range schedule (`PUT /projects/{id}/leaders`,
`LEADER_SCHEDULE_SET`, handovers, `time_pct`) is gone; run rows stored
before p75a keep their `leader_segments` (I14) and are still read by
`services.run_row_leaders`.

No financial field is read or written here.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import delete, exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from api.errors import HTTP_422, CodedHTTPException
from models.audit import AuditLogEntry
from models.engineer import Engineer
from models.enums import NON_SCHEDULABLE_STATUSES
from models.project import Project
from models.project_leader import ProjectLeader
from scheduling.greedy import _cat_not_allowed
from scheduling.types import EngineerInput, ProjectInput
from schemas.project_leaders import MAX_LEADER_TEAM, LeaderRef, ProjectLeadersRead
from services.audit_helpers import project_audit_state
from services.capacity_hubs import CapacityHubMap
from services.engineer_status import (
    CAUSE_ENGINEER_DEACTIVATED,
    CLOSED_STATUSES,
    leader_inactive_error,
    lock_engineers,
    record_leader_change,
    unknown_leader_error,
)
from services.plan_clock import PlanClock

#: The request / `base` / audit field of the team (R66-3).
TEAM_FIELD = "leader_engineer_ids"

LEADER_DUPLICATE = "LEADER_DUPLICATE"
LEADER_TEAM_TOO_LARGE = "LEADER_TEAM_TOO_LARGE"
LEADER_IDS_MISMATCH = "LEADER_IDS_MISMATCH"
LEADER_NOT_IN_CAPACITY_HUB = "LEADER_NOT_IN_CAPACITY_HUB"
LEADER_CAT_NOT_ALLOWED = "LEADER_CAT_NOT_ALLOWED"


def _error(code: str, loc: Sequence[str | int], msg: str) -> dict[str, Any]:
    return {"loc": list(loc), "msg": msg, "type": code.lower()}


def _coded(code: str, errors: list[dict[str, Any]]) -> CodedHTTPException:
    return CodedHTTPException(HTTP_422, code, errors)


# --- The target team of a write (before any lock) -------------------------------------


def check_team_shape(ids: Sequence[uuid.UUID]) -> None:
    """R66-2's shape: at most 8 (422 `LEADER_TEAM_TOO_LARGE`), distinct
    (422 `LEADER_DUPLICATE`, one entry per repeated index)."""

    if len(ids) > MAX_LEADER_TEAM:
        raise _coded(
            LEADER_TEAM_TOO_LARGE,
            [
                _error(
                    LEADER_TEAM_TOO_LARGE,
                    ["body", TEAM_FIELD],
                    f"A project can have at most {MAX_LEADER_TEAM} leaders.",
                )
            ],
        )
    seen: set[uuid.UUID] = set()
    dupes: list[dict[str, Any]] = []
    for i, eid in enumerate(ids):
        if eid in seen:
            dupes.append(
                _error(
                    LEADER_DUPLICATE, ["body", TEAM_FIELD, i],
                    "This engineer is already a leader of the project.",
                )
            )
        seen.add(eid)
    if dupes:
        raise _coded(LEADER_DUPLICATE, dupes)


def take_team_write(
    updates: dict[str, Any], stored_leader: uuid.UUID | None
) -> list[uuid.UUID] | None:
    """The team a write asks for, or None when it does not touch the team.
    Pops `leader_engineer_ids` from `updates` (not a `Project` column) and
    sets `updates["leader_engineer_id"]` to its first member (None for an
    empty list).

    - `leader_engineer_ids` sent: that team (shape checked). When
      `leader_engineer_id` is sent too it must equal the first member (422
      `LEADER_IDS_MISMATCH`).
    - Only `leader_engineer_id` sent and it differs from the stored main
      leader: a team of exactly that engineer (or none). Re-sending the
      stored main leader is not a change and keeps the team, so a client
      that round-trips the field does not shrink it."""

    if TEAM_FIELD in updates:
        raw = updates.pop(TEAM_FIELD)
        ids = list(raw) if raw is not None else []
        check_team_shape(ids)
        first = ids[0] if ids else None
        if "leader_engineer_id" in updates and updates["leader_engineer_id"] != first:
            raise _coded(
                LEADER_IDS_MISMATCH,
                [
                    _error(
                        LEADER_IDS_MISMATCH, ["body", "leader_engineer_id"],
                        "leader_engineer_id must be the first of leader_engineer_ids.",
                    )
                ],
            )
        updates["leader_engineer_id"] = first
        return ids
    if "leader_engineer_id" in updates and updates["leader_engineer_id"] != stored_leader:
        new = updates["leader_engineer_id"]
        return [new] if new is not None else []
    return None


# --- Reads ----------------------------------------------------------------------------


async def load_team(
    db: AsyncSession, project_id: uuid.UUID, leader_engineer_id: uuid.UUID | None
) -> list[uuid.UUID]:
    """The stored team, main leader first (R66-1): the rows of a team of 2+,
    else the single leader, else `[]`."""

    rows = list(
        (
            await db.execute(
                select(ProjectLeader.engineer_id)
                .where(ProjectLeader.project_id == project_id)
                .order_by(ProjectLeader.position)
            )
        )
        .scalars()
        .all()
    )
    if rows:
        return rows
    return [leader_engineer_id] if leader_engineer_id is not None else []


async def load_teams(
    db: AsyncSession, project_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, tuple[uuid.UUID, ...]]:
    """Every listed project's team of 2+ (rows by position), one statement.
    Projects without rows are absent (R66-4: a single leader)."""

    ids = list(set(project_ids))
    if not ids:
        return {}
    out: dict[uuid.UUID, list[uuid.UUID]] = {}
    for pid, eid in (
        await db.execute(
            select(ProjectLeader.project_id, ProjectLeader.engineer_id)
            .where(ProjectLeader.project_id.in_(ids))
            .order_by(ProjectLeader.project_id, ProjectLeader.position)
        )
    ).all():
        out.setdefault(pid, []).append(eid)
    return {pid: tuple(team) for pid, team in out.items()}


def served_leaders(project: Project) -> list[LeaderRef]:
    """`Project.leaders` (the column property) as `LeaderRef`s."""

    return [LeaderRef.model_validate(m) for m in (project.leaders or [])]


def read_team(project: Project) -> ProjectLeadersRead:
    """`GET /projects/{id}/leaders`. `project` must be freshly loaded."""

    return ProjectLeadersRead(
        project_id=project.id,
        leader_engineer_id=project.leader_engineer_id,
        leaders=served_leaders(project),
    )


def team_audit_value(team: Sequence[uuid.UUID]) -> list[str]:
    return [str(e) for e in team]


# --- Member checks (under lock) -------------------------------------------------------


def _member_cat_not_allowed(
    hub_name: str,
    category: str | None,
    engineer: Engineer,
    engineer_hub_name: str,
    category_workflow: Mapping[str, str],
) -> bool:
    """The leader picker's / scheduler's category predicate
    (`greedy._cat_not_allowed`, R38-3) on the project's target hub and
    category. A project without a category is not checked."""

    if category is None:
        return False
    return _cat_not_allowed(
        ProjectInput(
            project_id="",
            name="",
            hub=hub_name,
            status="In Queue",
            category=category,
            priority=None,
            frozen=False,
            leader_engineer_id=None,
        ),
        EngineerInput(
            engineer_id=str(engineer.id),
            name="",
            hub=engineer_hub_name,
            allowed_categories=tuple(engineer.allowed_categories or ()),
            fte=float(engineer.fte),
            counts_in_capacity=engineer.counts_in_capacity,
        ),
        category_workflow,
    )


def check_team_members(
    team: Sequence[uuid.UUID],
    stored: Sequence[uuid.UUID],
    engineers: Mapping[uuid.UUID, Engineer],
    *,
    target_hub_id: uuid.UUID,
    target_category: str | None,
    cmap: CapacityHubMap,
    category_workflow: Mapping[str, str],
) -> None:
    """R66-2 for the members `team` adds to `stored` (a member already on
    the team is not re-checked, as R38-4 for a kept leader). `engineers`
    holds the locked rows. Raises 422 `UNKNOWN_LEADER` → `LEADER_INACTIVE` →
    `LEADER_NOT_IN_CAPACITY_HUB` → `LEADER_CAT_NOT_ALLOWED`, each entry with
    loc `["body", "leader_engineer_ids", i]`."""

    kept = set(stored)
    added = [(i, eid) for i, eid in enumerate(team) if eid not in kept]
    if not added:
        return
    loc = ["body", TEAM_FIELD]
    unknown = [i for i, eid in added if eid not in engineers]
    if unknown:
        raise unknown_leader_error(loc=[*loc, unknown[0]])
    inactive = [i for i, eid in added if not engineers[eid].active]
    if inactive:
        raise leader_inactive_error(
            "This engineer is inactive and cannot lead a project. Choose an active engineer.",
            loc=[*loc, inactive[0]],
        )
    capacity_hub = cmap.resolve(target_hub_id)
    outside = [
        _error(
            LEADER_NOT_IN_CAPACITY_HUB, [*loc, i],
            "This engineer is not in the project's capacity hub.",
        )
        for i, eid in added
        if engineers[eid].hub_id != capacity_hub
    ]
    if outside:
        raise _coded(LEADER_NOT_IN_CAPACITY_HUB, outside)
    hub_name = cmap.name(target_hub_id).value
    not_allowed = [
        _error(
            LEADER_CAT_NOT_ALLOWED, [*loc, i],
            "This engineer is not allowed to lead this project's category.",
        )
        for i, eid in added
        if _member_cat_not_allowed(
            hub_name,
            target_category,
            engineers[eid],
            cmap.name(engineers[eid].hub_id).value,
            category_workflow,
        )
    ]
    if not_allowed:
        raise _coded(LEADER_CAT_NOT_ALLOWED, not_allowed)


async def check_reopen_team_active(
    db: AsyncSession, project: Project, stored: Sequence[uuid.UUID]
) -> None:
    """R38-4 for the other members of a stored team: a write that moves the
    project out of Commercialized / Cancelled without writing the team needs
    every member active (422 `LEADER_INACTIVE`; set the leaders in the same
    change). The main leader is `check_leader_write`'s."""

    others = list(stored[1:])
    if not others:
        return
    engineers = await lock_engineers(db, others, share=True)
    if any(e is None or not e.active for e in (engineers.get(i) for i in others)):
        raise leader_inactive_error(
            "A leader of this project is inactive. Set the leaders in the same change "
            "that reopens it.",
            loc=["body", TEAM_FIELD],
        )


# --- Writes ---------------------------------------------------------------------------


async def write_team(db: AsyncSession, project_id: uuid.UUID, team: Sequence[uuid.UUID]) -> None:
    """Replace the rows: none for a team of 0 or 1 (R66-1), else one per
    member by position. The caller holds the project row lock and sets
    `leader_engineer_id` to `team[0]`."""

    await db.execute(delete(ProjectLeader).where(ProjectLeader.project_id == project_id))
    await db.flush()
    if len(team) >= 2:
        for pos, eid in enumerate(team):
            db.add(
                ProjectLeader(id=uuid.uuid4(), project_id=project_id, engineer_id=eid, position=pos)
            )
        await db.flush()


# --- Deactivation (R66-10) ------------------------------------------------------------


def team_projects_stmt(engineer_id: uuid.UUID) -> Any:
    """Open projects whose stored team (2+) has `engineer_id`, by id."""

    return (
        select(Project)
        .where(
            exists().where(
                ProjectLeader.project_id == Project.id,
                ProjectLeader.engineer_id == engineer_id,
            ),
            Project.status.not_in(list(CLOSED_STATUSES)),
        )
        .order_by(Project.id)
    )


@dataclass(frozen=True)
class TeamDrop:
    """What `drop_member` changed on one project."""

    project: Project
    main_changed: bool
    schedulable: bool


async def drop_member(
    db: AsyncSession,
    project: Project,
    engineer_id: uuid.UUID,
    *,
    actor_user_id: uuid.UUID | None,
    clock: PlanClock,
) -> TeamDrop:
    """R66-10: remove a deactivated engineer from an open project's team of
    2+, in the caller's transaction (the project row is locked). The next
    member becomes the main leader when it was the main leader; a team left
    with one member is stored as that single leader. One `project.update`
    audit row (`cause = "engineer_deactivated"`), one history row when the
    main leader changed, and `schedule_stale` for a schedulable project."""

    before_team = await load_team(db, project.id, project.leader_engineer_id)
    after_team = [e for e in before_team if e != engineer_id]
    before = project_audit_state(project)
    before[TEAM_FIELD] = team_audit_value(before_team)
    leader_before = project.leader_engineer_id
    await write_team(db, project.id, after_team)
    project.leader_engineer_id = after_team[0] if after_team else None
    schedulable = project.status not in NON_SCHEDULABLE_STATUSES
    if schedulable:
        project.schedule_stale = True
    await db.flush()
    main_changed = project.leader_engineer_id != leader_before
    if main_changed:
        await record_leader_change(
            db,
            project_id=project.id,
            old_leader_id=leader_before,
            new_leader_id=project.leader_engineer_id,
            cause=CAUSE_ENGINEER_DEACTIVATED,
            actor_user_id=actor_user_id,
            clock=clock,
        )
    after = project_audit_state(project)
    after[TEAM_FIELD] = team_audit_value(after_team)
    after["cause"] = CAUSE_ENGINEER_DEACTIVATED
    db.add(
        AuditLogEntry(
            actor_user_id=actor_user_id,
            action="project.update",
            entity_type="Project",
            entity_id=str(project.id),
            hub_id=project.hub_id,
            before_state=before,
            after_state=after,
        )
    )
    return TeamDrop(project=project, main_changed=main_changed, schedulable=schedulable)


# --- Engine output → run rows (R66-8) -------------------------------------------------


def team_json(team: Sequence[tuple[str, float]] | None) -> list[dict[str, Any]] | None:
    """The engine's `StepSchedule.leader_team` (`((engineer_id, fte), …)`)
    as the run row's JSONB `[{engineer_id, fte}]`; None stays None."""

    if not team:
        return None
    return [{"engineer_id": str(eid), "fte": float(fte)} for eid, fte in team]


def team_rate(team: Sequence[tuple[str, float]] | None) -> float | None:
    """R66-5: `F = Σ fte` over the members with FTE > 0, or None."""

    if not team:
        return None
    total = sum(float(f) for _, f in team if float(f) > 0)
    return total if total > 0 else None


def served_leader_team(
    leader_team: Sequence[Any] | None,
    leader_segments: Sequence[Any] | None,
    engineer_names: Mapping[uuid.UUID, str],
) -> list[LeaderRef] | None:
    """`GanttStepRow.leader_team`: a run row's stored team (R66-8), names from
    `engineer_names`. A row of a run stored before p75a with ADR 0074
    `leader_segments` serves its distinct segment leaders in week order, so
    old runs still name everyone who worked on the step. None for a single
    leader. A malformed entry is skipped."""

    ids: list[uuid.UUID] = []
    if leader_team:
        for m in leader_team:
            try:
                ids.append(uuid.UUID(str(m["engineer_id"])))
            except (KeyError, TypeError, ValueError):
                continue
    elif leader_segments:
        segs: list[tuple[int, uuid.UUID]] = []
        for seg in leader_segments:
            try:
                segs.append((int(seg["from_week"]), uuid.UUID(str(seg["engineer_id"]))))
            except (KeyError, TypeError, ValueError):
                continue
        for _, eid in sorted(segs, key=lambda s: s[0]):
            if eid not in ids:
                ids.append(eid)
    if not ids:
        return None
    return [LeaderRef(engineer_id=e, name=engineer_names.get(e, "")) for e in ids]
