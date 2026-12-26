"""Capacity Planning surface — Chamber CRUD (`docs/PROJECT_AND_STACK.md` §2).

**"Apply Logic" / "Auto-assign" are explicitly OUT OF SCOPE here** — see
`api/routers/engineers.py`'s module docstring; the same P3-T06 deferral
applies to Chambers.

**RBAC (P3-T02)**: same enforcement as `api/routers/engineers.py` — reads
need `CAPACITY_PLANNING`/`READ`, mutations need `CAPACITY_PLANNING`/`WRITE`.

**Hub-scoped (P3-T03) — via lab region, not hub_id**: `Chamber` has no
`hub_id` column (`models/chamber.py`) — a lab region is shared by up to four
hubs (`docs/DOMAIN_RULES.md`'s hub/lab-region mapping table: R&D-India,
PD-India, OEM-HCK and OEM-Seitek all map to "India"). A Hub Planner's
visibility here is therefore resolved via `services.hub_scope.
scoped_lab_regions` (their scoped hub_ids -> the `LabRegion`s those hubs map
to) rather than a direct `.where(Chamber.hub_id.in_(...))`, since no such
column exists — see `docs/MEMORY.md`'s P3-T03 entry for the full rationale.
A Hub Planner therefore sees every chamber in their hub's lab region
(shared infrastructure), not zero chambers.
"""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from api.db import get_db
from api.deps import require_permission
from api.super_admin import ensure_super_admin
from core.principal import Principal
from core.rbac import Action, Surface
from models.audit import AuditLogEntry
from models.chamber import Chamber
from models.enums import WorkflowStepKind
from models.workflow import WorkflowStepTemplate
from schemas.capacity import YearRemaining
from schemas.chamber import ChamberCreateRequest, ChamberRead, ChamberUpdateRequest
from services.audit_helpers import chamber_audit_state
from services.band_rank import lock_band_ranks
from services.capacity_supply import (
    chamber_figures,
    lab_remaining_fraction,
    load_calendars_by_region,
    region_holiday_weeks,
    region_weekdays_per_week,
    round2,
    to_days,
)
from services.edit_conflict import check_base, field_refs
from services.hub_scope import is_lab_region_in_scope, scoped_lab_regions
from services.plan_clock import PlanClock, get_plan_clock
from services.schedule_stale import mark_all_schedulable_stale

router = APIRouter(prefix="/chambers", tags=["capacity-planning", "chambers"])

_read = require_permission(Surface.CAPACITY_PLANNING, Action.READ)
_write = require_permission(Surface.CAPACITY_PLANNING, Action.WRITE)

logger = logging.getLogger(__name__)

#: Postgres SQLSTATEs (P19-R01, S19-L2).
_UNIQUE_VIOLATION = "23505"
_NOT_NULL_VIOLATION = "23502"
_CHECK_VIOLATION = "23514"


def _integrity_http_error(exc: IntegrityError, action: str) -> HTTPException:
    """Map a flush-time IntegrityError to a client-safe HTTP error.

    P19-R01 (S19-L2): only a unique violation (the only unique key besides
    the primary key is `code`) is the 409 "code already exists"; before,
    every IntegrityError (an explicit `null` included) was reported as one.
    A NOT NULL or CHECK violation is a 422. Anything else is a generic 500.
    Only the SQLSTATE and constraint name are logged, never the DB message
    (it carries row values), and the exception is raised `from None`.
    """

    orig = exc.orig
    sqlstate = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    constraint = getattr(getattr(orig, "__cause__", None), "constraint_name", None)
    logger.warning(
        "chamber.%s integrity error sqlstate=%s constraint=%s", action, sqlstate, constraint
    )
    if sqlstate == _UNIQUE_VIOLATION:
        return HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Chamber code already exists"
        )
    if sqlstate in (_NOT_NULL_VIOLATION, _CHECK_VIOLATION):
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="The chamber values are not valid.",
        )
    return HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="The chamber could not be saved."
    )


async def _get_chamber_or_404(
    db: AsyncSession, chamber_id: uuid.UUID, principal: Principal, *, lock: bool = False
) -> Chamber:
    stmt = select(Chamber).where(Chamber.id == chamber_id)
    regions = await scoped_lab_regions(db, principal)
    if regions is not None:
        stmt = stmt.where(Chamber.lab_region.in_(regions))
    if lock:
        # P47 (ADR 0059 C1): the row `FOR UPDATE`, re-read.
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    result = await db.execute(stmt)
    chamber = result.scalar_one_or_none()
    if chamber is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Chamber not found")
    return chamber


async def _chamber_reads(
    db: AsyncSession, chambers: list[Chamber], *, current_week: int
) -> list[ChamberRead]:
    """`ChamberRead` plus the ADR 0008 derived figures (P9-T03)."""

    calendars = await load_calendars_by_region(db)
    fraction = lab_remaining_fraction(current_week)
    out: list[ChamberRead] = []
    for c in chambers:
        figures = chamber_figures(c, region_holiday_weeks(calendars, c.lab_region))
        wd = region_weekdays_per_week(calendars, c.lab_region)
        cap = YearRemaining(
            year=round2(figures.efficient_lab_weeks),
            remaining=round2(figures.efficient_lab_weeks * fraction),
        )
        out.append(
            ChamberRead(
                id=c.id,
                code=c.code,
                lab_region=c.lab_region,
                max_concurrent=c.max_concurrent,
                platforms=c.platforms,
                efficiency=float(c.efficiency),
                maintenance_weeks=float(c.maintenance_weeks),
                breakdown_weeks=float(c.breakdown_weeks),
                calibration_weeks=float(c.calibration_weeks),
                allowed_stages=list(c.allowed_stages or []),
                working_weeks_per_chamber=round2(figures.working_weeks_per_chamber),
                efficient_lab_weeks=round2(figures.efficient_lab_weeks),
                created_at=c.created_at,
                updated_at=c.updated_at,
                weekdays_per_week=wd,
                working_weeks=round2(figures.working_weeks_per_chamber),
                capacity_weeks=cap,
                capacity_days=YearRemaining(
                    year=to_days(cap.year, wd), remaining=to_days(cap.remaining, wd)
                ),
            )
        )
    return out


async def _validate_allowed_stages(db: AsyncSession, allowed_stages: list[str]) -> None:
    """Per `models/chamber.py`'s docstring: `allowed_stages` should only
    contain lab-kind step IDs — "app-layer validation (P3) should reject
    design-step IDs here." This is that validation.
    """

    if not allowed_stages:
        return
    result = await db.execute(
        select(WorkflowStepTemplate.id, WorkflowStepTemplate.kind).where(
            WorkflowStepTemplate.id.in_(allowed_stages),
            # ADR 0078 (R69-4 as ruled): a project-only step (live or
            # removed) is never a chamber stage; it reaches a chamber only
            # through its own `chamber_ids`.
            WorkflowStepTemplate.project_id.is_(None),
        )
    )
    found = {row.id: row.kind for row in result.all()}
    unknown = [s for s in allowed_stages if s not in found]
    if unknown:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Unknown workflow step id(s) in allowed_stages: {unknown}",
        )
    non_lab = [s for s in allowed_stages if found[s] != WorkflowStepKind.LAB]
    if non_lab:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"allowed_stages must be lab-kind steps only, got design-kind: {non_lab}",
        )


@router.get("", response_model=list[ChamberRead])
async def list_chambers(
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(_read),
    clock: PlanClock = Depends(get_plan_clock),
) -> list[ChamberRead]:
    """List chambers, hub-scoped (P3-T03) via lab region: a Hub Planner sees
    every chamber in their hub(s)' lab region(s) (`services.hub_scope.
    scoped_lab_regions`), not just chambers named after their own hub (there
    is no such 1:1 mapping — see module docstring).
    """

    stmt = select(Chamber)
    regions = await scoped_lab_regions(db, current_user)
    if regions is not None:
        stmt = stmt.where(Chamber.lab_region.in_(regions))
    result = await db.execute(stmt.order_by(Chamber.code))
    return await _chamber_reads(db, list(result.scalars().all()), current_week=clock.week)


@router.get("/{chamber_id}", response_model=ChamberRead)
async def get_chamber(
    chamber_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(_read),
    clock: PlanClock = Depends(get_plan_clock),
) -> ChamberRead:
    chamber = await _get_chamber_or_404(db, chamber_id, current_user)
    return (await _chamber_reads(db, [chamber], current_week=clock.week))[0]


@router.post("", response_model=ChamberRead, status_code=status.HTTP_201_CREATED)
async def create_chamber(
    body: ChamberCreateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(_write),
    clock: PlanClock = Depends(get_plan_clock),
) -> ChamberRead:
    await _validate_allowed_stages(db, body.allowed_stages)

    regions = await scoped_lab_regions(db, current_user)
    if not is_lab_region_in_scope(regions, body.lab_region):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot create a chamber in a lab region outside your assigned hub scope.",
        )

    chamber = Chamber(**body.model_dump())
    db.add(chamber)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise _integrity_http_error(exc, "create") from None

    db.add(
        AuditLogEntry(
            actor_user_id=current_user.user_id,
            action="chamber.create",
            entity_type="Chamber",
            entity_id=str(chamber.id),
            hub_id=None,
            before_state=None,
            after_state=chamber_audit_state(chamber),
        )
    )
    await db.commit()
    await db.refresh(chamber)
    return (await _chamber_reads(db, [chamber], current_week=clock.week))[0]


def _plan_inputs(chamber: Chamber) -> tuple[object, ...]:
    """The chamber fields the scheduler reads for eligibility and capacity
    (`ChamberInput.allowed_stages` / `max_concurrent` / `lab_region`)."""

    return (
        tuple(chamber.allowed_stages or ()),
        chamber.max_concurrent,
        chamber.lab_region,
    )


def _changes_plan_inputs(chamber: Chamber, updates: dict[str, object]) -> bool:
    """Whether applying `updates` would change `_plan_inputs(chamber)`, i.e.
    whether this PATCH will mark the plan stale (P62-R01)."""

    def value(name: str) -> object:
        return updates[name] if name in updates else getattr(chamber, name, None)

    stages = value("allowed_stages")
    proposed = (
        tuple(stages) if isinstance(stages, list | tuple) else (),
        value("max_concurrent"),
        value("lab_region"),
    )
    return proposed != _plan_inputs(chamber)


@router.patch("/{chamber_id}", response_model=ChamberRead)
async def update_chamber(
    chamber_id: uuid.UUID,
    body: ChamberUpdateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(_write),
    clock: PlanClock = Depends(get_plan_clock),
) -> ChamberRead:
    # P62-R01 (S62-1): a plain scoped read first (404 / scope). The row lock
    # comes further down, after the band-rank lock when one is needed.
    chamber = await _get_chamber_or_404(db, chamber_id, current_user)
    updates = body.model_dump(exclude_unset=True, exclude={"base"})

    if body.allowed_stages is not None:
        await _validate_allowed_stages(db, body.allowed_stages)

    if body.lab_region is not None:
        regions = await scoped_lab_regions(db, current_user)
        if not is_lab_region_in_scope(regions, body.lab_region):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    "Cannot move a chamber to a lab region outside your assigned hub scope."
                ),
            )

    # P62-R01 (S62-1, run-307 deadlock order): a PATCH that changes a plan
    # input marks every schedulable project stale, a bulk `UPDATE projects`
    # that can deadlock with a persisting run's `clear_stale_for_run`. So it
    # takes the band-rank lock FIRST (5 s, else 503 `BAND_RANK_BUSY`, nothing
    # written): after lookup, validation and scope, before the chamber row
    # lock (the `FOR UPDATE` re-read below, or the flush's UPDATE). Same
    # order as template apply. A label-only or downtime edit takes no lock.
    if _changes_plan_inputs(chamber, updates):
        await lock_band_ranks(db)
    if body.base:
        # P47 (ADR 0059 C1): the row `FOR UPDATE`, re-read, compared after
        # the lab-region scope check above (P47-R01), before any write.
        chamber = await _get_chamber_or_404(db, chamber_id, current_user, lock=True)
    await check_base(
        db,
        current_user,
        entity="chamber",
        entity_id=chamber.id,
        label=chamber.code,
        base=body.base,
        requested=updates,
        current=lambda name: getattr(chamber, name, None),
        refs=field_refs("Chamber", str(chamber.id)),
    )
    before_state = chamber_audit_state(chamber)
    before_plan_inputs = _plan_inputs(chamber)
    for field_name, value in updates.items():
        setattr(chamber, field_name, value)

    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise _integrity_http_error(exc, "update") from None
    after_state = chamber_audit_state(chamber)
    if _plan_inputs(chamber) != before_plan_inputs:
        # P62-T04 (P62-F2 report): a change of which steps a chamber takes,
        # its platforms or its region changes the plan's input, so the plan
        # is "not recalculated" until the next run. Same rule as the
        # Workflow Settings PUTs (every schedulable project stale; no run is
        # dispatched, ADR 0069).
        await mark_all_schedulable_stale(db)

    db.add(
        AuditLogEntry(
            actor_user_id=current_user.user_id,
            action="chamber.update",
            entity_type="Chamber",
            entity_id=str(chamber.id),
            hub_id=None,
            before_state=before_state,
            after_state=after_state,
        )
    )
    await db.commit()
    await db.refresh(chamber)
    return (await _chamber_reads(db, [chamber], current_week=clock.week))[0]


@router.delete("/{chamber_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_chamber(
    chamber_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(_write),
) -> None:
    """Delete a chamber. Fails with 409 if still referenced by a workflow step
    or schedule-run snapshot — same rationale as `engineers.delete_engineer`.

    ADR 0058 D1.3: Super Admin only (403 `SUPER_ADMIN_ONLY` for every other
    role with Capacity Planning write, checked before the lookup).
    """

    ensure_super_admin(current_user)
    chamber = await _get_chamber_or_404(db, chamber_id, current_user)
    before_state = chamber_audit_state(chamber)

    db.add(
        AuditLogEntry(
            actor_user_id=current_user.user_id,
            action="chamber.delete",
            entity_type="Chamber",
            entity_id=str(chamber.id),
            hub_id=None,
            before_state=before_state,
            after_state=None,
        )
    )
    await db.delete(chamber)
    try:
        await db.commit()
    except IntegrityError:
        # FK references only; raised `from None` so the DB message (row
        # values) never reaches a traceback in the log (P19-R01).
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot delete chamber: still referenced by existing schedule data.",
        ) from None
