"""P68 (ADR 0077, DOMAIN_RULES "Step helpers and multi-resource priority",
R68-1 … R68-3 and R68-11 as ruled in MEMORY "P68-T02"): a project's step
helpers.

Writes go through the project's normal edit path (`api.routers.projects`:
registration create and the project PATCH), as `step_helpers` (the FULL
list, replacing the stored one):

- `take_helpers_write` pops the request field and checks its shape before
  any lock: 422 `HELPER_AMOUNT_RANGE`, `HELPER_DUPLICATE`, `HELPER_LIMIT`.
- `check_helpers` runs under the engineers' `FOR SHARE` (R38-5 order:
  engineers, then the project row): 422 `HELPER_STEP_NOT_DESIGN`,
  `UNKNOWN_HELPER`, `HELPER_INACTIVE`, `HELPER_IS_LEADER` (R68-2).
- `write_helpers` replaces the rows. `added_week` is the plan-clock week
  (ADR 0052) of a new row or of an amount change; a kept amount keeps it.
- `drop_leader_helpers` (R68-2 append): a leader-team write that makes a
  helper a leader deletes that helper row in the same transaction.
- `drop_engineer_helpers` (R68-11): deactivation removes the engineer from
  every open project's helpers (`cause = "engineer_deactivated"`).

Hub scope: a helper may come from any hub (R68-2). The engineer-level
helper load is served only on the rows of a project the caller can read
(Gantt tooltip, project read), never as a cross-hub list (OQ #8).

No financial field is read or written here.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import delete, exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from api.errors import HTTP_422, CodedHTTPException
from models.audit import AuditLogEntry
from models.engineer import Engineer
from models.enums import NON_SCHEDULABLE_STATUSES, WorkflowStepKind
from models.project import Project
from models.project_step_helper import UNIT_WEEKS, ProjectStepHelper
from models.workflow import WorkflowStepTemplate, project_templates_filter
from scheduling.step_helpers import HELP_DAYS_MAX, HELP_DAYS_MIN, MAX_HELPERS_PER_STEP
from schemas.gantt import GanttStepHelper
from schemas.step_helpers import StepHelperRead
from services.audit_helpers import project_audit_state
from services.engineer_status import CAUSE_ENGINEER_DEACTIVATED, CLOSED_STATUSES

#: The request / `base` / audit field (R68-3).
HELPERS_FIELD = "step_helpers"

HELPER_AMOUNT_RANGE = "HELPER_AMOUNT_RANGE"
HELPER_DUPLICATE = "HELPER_DUPLICATE"
HELPER_LIMIT = "HELPER_LIMIT"
HELPER_STEP_NOT_DESIGN = "HELPER_STEP_NOT_DESIGN"
UNKNOWN_HELPER = "UNKNOWN_HELPER"
HELPER_INACTIVE = "HELPER_INACTIVE"
HELPER_IS_LEADER = "HELPER_IS_LEADER"

#: A typed week amount is 1..104 (R68-1); days are 1..520.
WEEKS_MAX = HELP_DAYS_MAX // 5
DAYS_PER_WEEK = 5


def _error(code: str, loc: Sequence[str | int], msg: str) -> dict[str, Any]:
    return {"loc": list(loc), "msg": msg, "type": code.lower()}


def _coded(code: str, errors: list[dict[str, Any]]) -> CodedHTTPException:
    return CodedHTTPException(HTTP_422, code, errors)


@dataclass(frozen=True)
class HelperWant:
    """One requested helper, in stored terms."""

    index: int
    step_id: str
    engineer_id: uuid.UUID
    help_days: int
    unit: str

    @property
    def key(self) -> tuple[str, uuid.UUID]:
        return (self.step_id, self.engineer_id)


# --- Shape (before any lock) ------------------------------------------------------------


def take_helpers_write(updates: dict[str, Any]) -> list[HelperWant] | None:
    """The helpers a write asks for, or None when it does not touch them.
    Pops `step_helpers` from `updates` (not a `Project` column). `None` sent
    explicitly is the caller's `NULL_NOT_ALLOWED`. Checks, in order: amount
    range per unit (`HELPER_AMOUNT_RANGE`), one row per (step, engineer)
    (`HELPER_DUPLICATE`), at most 8 per step (`HELPER_LIMIT`)."""

    if HELPERS_FIELD not in updates:
        return None
    raw = updates.pop(HELPERS_FIELD)
    if raw is None:
        return None
    loc = ["body", HELPERS_FIELD]
    wanted: list[HelperWant] = []
    bad_amount: list[dict[str, Any]] = []
    for i, item in enumerate(raw):
        data = item if isinstance(item, Mapping) else item.model_dump()
        unit = str(data["unit"])
        amount = int(data["amount"])
        top = WEEKS_MAX if unit == UNIT_WEEKS else HELP_DAYS_MAX
        if not HELP_DAYS_MIN <= amount <= top:
            bad_amount.append(
                _error(
                    HELPER_AMOUNT_RANGE,
                    [*loc, i, "amount"],
                    f"The amount must be 1–{top} {unit}.",
                )
            )
            continue
        wanted.append(
            HelperWant(
                index=i,
                step_id=str(data["step_id"]),
                engineer_id=uuid.UUID(str(data["engineer_id"])),
                help_days=amount * DAYS_PER_WEEK if unit == UNIT_WEEKS else amount,
                unit=unit,
            )
        )
    if bad_amount:
        raise _coded(HELPER_AMOUNT_RANGE, bad_amount)
    seen: set[tuple[str, uuid.UUID]] = set()
    dupes: list[dict[str, Any]] = []
    for w in wanted:
        if w.key in seen:
            dupes.append(
                _error(
                    HELPER_DUPLICATE,
                    [*loc, w.index],
                    "This engineer is already a helper on this step.",
                )
            )
        seen.add(w.key)
    if dupes:
        raise _coded(HELPER_DUPLICATE, dupes)
    per_step: dict[str, int] = {}
    for w in wanted:
        per_step[w.step_id] = per_step.get(w.step_id, 0) + 1
    over = sorted(sid for sid, n in per_step.items() if n > MAX_HELPERS_PER_STEP)
    if over:
        raise _coded(
            HELPER_LIMIT,
            [
                _error(
                    HELPER_LIMIT,
                    loc,
                    f"A step can have at most {MAX_HELPERS_PER_STEP} helpers ({sid}).",
                )
                for sid in over
            ],
        )
    return sorted(wanted, key=lambda w: (w.step_id, str(w.engineer_id)))


# --- Reads ------------------------------------------------------------------------------


async def load_helpers(db: AsyncSession, project_id: uuid.UUID) -> list[ProjectStepHelper]:
    return list(
        (
            await db.execute(
                select(ProjectStepHelper)
                .where(ProjectStepHelper.project_id == project_id)
                .order_by(ProjectStepHelper.step_id, ProjectStepHelper.engineer_id)
            )
        )
        .scalars()
        .all()
    )


def helper_audit_entry(step_id: str, engineer_id: uuid.UUID, help_days: int, unit: str) -> dict[
    str, Any
]:
    amount = help_days // DAYS_PER_WEEK if unit == UNIT_WEEKS else help_days
    return {
        "step_id": step_id,
        "engineer_id": str(engineer_id),
        "amount": amount,
        "unit": unit,
    }


def helpers_audit_value(rows: Iterable[ProjectStepHelper | HelperWant]) -> list[dict[str, Any]]:
    """The audit / `base` form: `[{step_id, engineer_id, amount, unit}]`
    sorted by (step_id, engineer_id)."""

    return sorted(
        (helper_audit_entry(r.step_id, r.engineer_id, r.help_days, r.unit) for r in rows),
        key=lambda e: (e["step_id"], e["engineer_id"]),
    )


def normalise_base(value: Any) -> list[dict[str, Any]] | None:
    """`base.step_helpers` in the audit form (None when not a list)."""

    if not isinstance(value, list):
        return None
    out: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, Mapping):
            return None
        try:
            out.append(
                {
                    "step_id": str(item["step_id"]),
                    "engineer_id": str(uuid.UUID(str(item["engineer_id"]))),
                    "amount": int(item["amount"]),
                    "unit": str(item["unit"]),
                }
            )
        except (KeyError, TypeError, ValueError):
            return None
    return sorted(out, key=lambda e: (e["step_id"], e["engineer_id"]))


def served_helpers(project: Project) -> list[StepHelperRead]:
    """`Project.step_helpers` (the column property) as `StepHelperRead`s."""

    out: list[StepHelperRead] = []
    for h in project.step_helpers or []:
        unit = str(h["unit"])
        days = int(h["help_days"])  # type: ignore[call-overload]
        out.append(
            StepHelperRead(
                step_id=str(h["step_id"]),
                step_name=str(h["step_name"]),
                engineer_id=uuid.UUID(str(h["engineer_id"])),
                engineer_name=str(h["engineer_name"]),
                amount=days // DAYS_PER_WEEK if unit == UNIT_WEEKS else days,
                unit=unit,
                help_days=days,
                added_week=int(h["added_week"]),  # type: ignore[call-overload]
            )
        )
    return out


def served_step_helpers(
    helpers: Sequence[Any] | None, engineer_names: Mapping[uuid.UUID, str]
) -> list[GanttStepHelper] | None:
    """`GanttStepRow.helpers`: a run row's stored helpers (R68-9) with
    names and booked weeks only (no FTE or effort share: security L-1);
    None when none. A malformed entry is skipped."""

    out: list[GanttStepHelper] = []
    for h in helpers or ():
        try:
            eid = uuid.UUID(str(h["engineer_id"]))
            out.append(
                GanttStepHelper(
                    engineer_id=eid,
                    name=engineer_names.get(eid, ""),
                    from_week=int(h["from_week"]),
                    weeks_booked=int(h["weeks_booked"]),
                )
            )
        except (KeyError, TypeError, ValueError):
            continue
    return out or None


async def project_design_step_ids(
    db: AsyncSession, project_id: uuid.UUID | None, workflow_id: str
) -> dict[str, WorkflowStepKind]:
    """Every step a helper may name, with its kind: the workflow's steps and
    (for an existing project) its live project-only steps."""

    stmt = select(WorkflowStepTemplate.id, WorkflowStepTemplate.kind).where(
        WorkflowStepTemplate.workflow_id == workflow_id
    )
    if project_id is None:
        stmt = stmt.where(WorkflowStepTemplate.project_id.is_(None))
    else:
        stmt = stmt.where(project_templates_filter(project_id))
    return {sid: kind for sid, kind in (await db.execute(stmt)).all()}


# --- Rule checks (under the engineers' lock) --------------------------------------------


def check_helpers(
    wanted: Sequence[HelperWant],
    *,
    steps: Mapping[str, WorkflowStepKind],
    engineers: Mapping[uuid.UUID, Engineer],
    team: Collection[uuid.UUID],
) -> None:
    """R68-2: the step is a design step of the project
    (`HELPER_STEP_NOT_DESIGN`), the engineer exists (`UNKNOWN_HELPER`), is
    active (`HELPER_INACTIVE`) and is not on the leader team after this
    write (`HELPER_IS_LEADER`). Any hub is allowed."""

    loc = ["body", HELPERS_FIELD]
    not_design = [
        _error(
            HELPER_STEP_NOT_DESIGN,
            [*loc, w.index, "step_id"],
            "Helpers can only be added to a design step of this project.",
        )
        for w in wanted
        if steps.get(w.step_id) != WorkflowStepKind.DESIGN
    ]
    if not_design:
        raise _coded(HELPER_STEP_NOT_DESIGN, not_design)
    unknown = [
        _error(UNKNOWN_HELPER, [*loc, w.index, "engineer_id"], "Unknown engineer.")
        for w in wanted
        if w.engineer_id not in engineers
    ]
    if unknown:
        raise _coded(UNKNOWN_HELPER, unknown)
    inactive = [
        _error(
            HELPER_INACTIVE,
            [*loc, w.index, "engineer_id"],
            "This engineer is inactive and cannot help on a step.",
        )
        for w in wanted
        if not engineers[w.engineer_id].active
    ]
    if inactive:
        raise _coded(HELPER_INACTIVE, inactive)
    leaders = set(team)
    is_leader = [
        _error(
            HELPER_IS_LEADER,
            [*loc, w.index, "engineer_id"],
            "This engineer is a leader of the project; a leader cannot also be a helper.",
        )
        for w in wanted
        if w.engineer_id in leaders
    ]
    if is_leader:
        raise _coded(HELPER_IS_LEADER, is_leader)


# --- Writes -----------------------------------------------------------------------------


async def write_helpers(
    db: AsyncSession, project_id: uuid.UUID, wanted: Sequence[HelperWant], *, week: int
) -> bool:
    """Replace the project's helper rows with `wanted`. A row whose amount
    (`help_days`) is unchanged keeps its `added_week` (a unit change alone,
    e.g. 1 week → 5 days, is not an amount change); a new row or a changed
    amount takes `week` (R68-1 as ruled). Returns True when anything
    changed. The caller holds the project row lock."""

    stored = {(h.step_id, h.engineer_id): h for h in await load_helpers(db, project_id)}
    want = {w.key: w for w in wanted}
    changed = False
    for key, row in stored.items():
        if key not in want:
            await db.delete(row)
            changed = True
    await db.flush()
    for key, w in want.items():
        found = stored.get(key)
        if found is None:
            db.add(
                ProjectStepHelper(
                    id=uuid.uuid4(),
                    project_id=project_id,
                    step_id=w.step_id,
                    engineer_id=w.engineer_id,
                    help_days=w.help_days,
                    unit=w.unit,
                    added_week=week,
                )
            )
            changed = True
            continue
        if found.help_days != w.help_days:
            found.help_days = w.help_days
            found.added_week = week
            changed = True
        if found.unit != w.unit:
            found.unit = w.unit
            changed = True
    await db.flush()
    return changed


async def drop_leader_helpers(
    db: AsyncSession, project_id: uuid.UUID, leader_ids: Collection[uuid.UUID]
) -> list[dict[str, Any]]:
    """R68-2 (append, as ruled): a leader-team write that makes a helper a
    leader deletes that helper's rows on this project, in the same
    transaction. Returns the deleted rows in the audit form."""

    ids = sorted(set(leader_ids))
    if not ids:
        return []
    rows = [h for h in await load_helpers(db, project_id) if h.engineer_id in ids]
    removed = helpers_audit_value(rows)
    for row in rows:
        await db.delete(row)
    if rows:
        await db.flush()
    return removed


async def delete_step_helpers(db: AsyncSession, project_id: uuid.UUID, step_id: str) -> list[
    dict[str, Any]
]:
    """R69-9: the helpers of one removed project-only step."""

    rows = [h for h in await load_helpers(db, project_id) if h.step_id == step_id]
    removed = helpers_audit_value(rows)
    if rows:
        await db.execute(
            delete(ProjectStepHelper).where(
                ProjectStepHelper.project_id == project_id, ProjectStepHelper.step_id == step_id
            )
        )
        await db.flush()
    return removed


# --- Deactivation (R68-11) --------------------------------------------------------------


def helper_projects_stmt(engineer_id: uuid.UUID) -> Any:
    """Open projects (not Commercialized / Cancelled) where `engineer_id` is
    a helper, by id."""

    return (
        select(Project)
        .where(
            exists().where(
                ProjectStepHelper.project_id == Project.id,
                ProjectStepHelper.engineer_id == engineer_id,
            ),
            Project.status.not_in(list(CLOSED_STATUSES)),
        )
        .order_by(Project.id)
    )


async def drop_engineer_helpers(
    db: AsyncSession,
    project: Project,
    engineer_id: uuid.UUID,
    *,
    actor_user_id: uuid.UUID | None,
) -> bool:
    """R68-11: remove a deactivated engineer from one open project's helper
    list, silently, in the caller's transaction (the project row is locked).
    One `project.update` audit row (`cause = "engineer_deactivated"`, old /
    new `step_helpers`) and `schedule_stale` for a schedulable project.
    Returns whether the project is schedulable."""

    stored = await load_helpers(db, project.id)
    before = project_audit_state(project)
    before[HELPERS_FIELD] = helpers_audit_value(stored)
    for row in stored:
        if row.engineer_id == engineer_id:
            await db.delete(row)
    schedulable = project.status not in NON_SCHEDULABLE_STATUSES
    if schedulable:
        project.schedule_stale = True
    await db.flush()
    after = project_audit_state(project)
    after[HELPERS_FIELD] = helpers_audit_value(h for h in stored if h.engineer_id != engineer_id)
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
    return schedulable
