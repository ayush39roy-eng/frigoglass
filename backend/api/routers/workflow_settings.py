"""Workflow Settings (docs/API_CONTRACT_P9.md §3; ADRs 0007, 0008, 0009, 0010).

**RBAC.** Surface `workflow_settings`: Admin READ, Super Admin READ + WRITE.
`PUT /workflow-settings/chambers/{id}` is also the Capacity Planning path for
chamber downtime. A caller with `capacity_planning` WRITE (Hub Planner,
Admin) may use it for chambers in their own lab region(s)
(`services.hub_scope.scoped_lab_regions`, the P3-T03 chamber pattern). An
out-of-scope chamber is a 404, exactly like a missing one.

A chamber-PUT caller without `workflow_settings` READ (a Hub Planner) gets
back a payload *scoped to what they may see*: empty `workflows` and
`lead_times`, and only the hub calendars and chambers inside their scope.
The contract says every PUT "returns the full GET payload"; returning the
full lead-time table and every hub's calendar to a role with "–" on
Workflow Settings would contradict the §5 matrix. This is a recorded
deviation (docs/MEMORY.md P9-T03).

**Every successful PUT** writes one audit row, sets `schedule_stale = true`
on every schedulable project (`services.schedule_stale.
mark_all_schedulable_stale`; it never solves), and returns the count in
`X-Schedule-Stale-Count`.

**P33 (ADR 0045, contract P33 Parts A, C, G).** `GET /workflow-settings` and
`GET /workflow-settings/category-timelines` need `workflow_templates` READ
or `workflow_settings` READ. The lead-time table is the category template:
`lead_times[]` carry `gap_weeks` and the read-only `effort_weight_weeks`, and
`categories` lists each category with its `template_version`. The timelines
come from `scheduling.template_timeline` (`services.template_editor`).
`PUT /workflow-settings/lead-times` is retired (410 `USE_TEMPLATE_APPLY`):
the template is edited through `POST /workflow-templates/apply`
(`api.routers.workflow_templates`), so a template value reaches a project
only by the stage rule.

**Precedence validation (steps PUT).** The final authority is the
scheduler's own `scheduling.workflow.build_workflows`, called on the
proposed templates, so the API accepts exactly what the solver accepts
(I15). That function raises one generic `ValueError` type. A thin
pre-check runs first to pick the contract's specific 422 `code`:
`BAD_STEP_SET` (not exactly the workflow's steps, 14..26 since ADR 0073), `SELF_REFERENCE`,
`BAD_PREDECESSOR` (unknown, cross-workflow or duplicated reference),
`EMPTY_PREDECESSORS` (a non-first step with none). Whatever
`build_workflows` still rejects after that is a cycle (`CYCLE`). Changing a
step away from `lab` while a chamber lists it in `allowed_stages` is
rejected with `KIND_IN_USE` (I4: chambers book lab-kind steps only).
P58: changing a step TO `lab` while no chamber lists it is 409
`LAB_STEP_HAS_NO_CHAMBER` unless the body names the chambers that take it
(`add_to_chambers` / `add_to_chambers_like`), docs/API_CONTRACT_P58.md §1.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import any_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

import domain_constants as dc
from api.db import get_db
from api.deps import (
    get_current_principal,
    principal_can,
    require_permission,
    require_roles,
    require_workflow_templates_or_settings_read,
)
from api.errors import HTTP_422, CodedHTTPException
from core.principal import Principal
from core.rbac import Action, Surface
from models.audit import AuditLogEntry
from models.chamber import Chamber
from models.enums import RoleName, WorkflowStepKind
from models.hub import Hub, HubWorkCalendar
from models.user import User
from models.workflow import GLOBAL_TEMPLATE, Workflow, WorkflowLeadTime, WorkflowStepTemplate
from scheduling.effort_split import EffortSplitRejected
from scheduling.types import WorkflowStepTemplate as SchedWorkflowStepTemplate
from scheduling.weeks import plan_year_end_week
from scheduling.workflow import build_workflows
from schemas.workflow_settings import (
    AddStepRequest,
    AddStepResponse,
    BEquivalentRow,
    CategorySetting,
    CategoryTimeline,
    ChamberSetting,
    ChamberSettingUpdateRequest,
    HubCalendarSetting,
    HubCalendarUpdateRequest,
    LeadTimeSetting,
    StepsUpdateRequest,
    WorkflowSetting,
    WorkflowSettings,
    WorkflowStepSetting,
)
from services.audit_helpers import chamber_audit_state
from services.band_rank import lock_band_ranks
from services.capacity_supply import (
    calendar_figures,
    chamber_figures,
    load_calendars_by_region,
    region_holiday_weeks,
    round2,
)
from services.categories import load_catalog
from services.edit_conflict import (
    AuditRef,
    FieldConflict,
    check_base,
    field_refs,
    find_conflicts,
    path_changed,
    raise_edit_conflict,
)
from services.hub_scope import hub_scope_filter, scoped_lab_regions
from services.plan_clock import PlanClock, get_plan_clock
from services.project_effort import (
    TRIGGER_STEP_KIND_EDIT,
    rederive_all_projects,
    split_rejected_error,
)
from services.project_only_steps import check_projects_dag
from services.schedule_stale import mark_all_schedulable_stale
from services.scheduling_settings import horizon_weeks_for
from services.template_editor import category_timelines, load_categories
from services.workflow_previews import REFERENCE_CATEGORY, load_category_previews, ratio
from services.workflow_step_add import add_workflow_step

router = APIRouter(prefix="/workflow-settings", tags=["workflow-settings"])

_read = require_permission(Surface.WORKFLOW_SETTINGS, Action.READ)
_write = require_permission(Surface.WORKFLOW_SETTINGS, Action.WRITE)
#: ADR 0073 R64-1 (the ADR 0058 Super-Admin-only pattern).
_super_admin_only = require_roles(RoleName.SUPER_ADMIN)

STALE_COUNT_HEADER = "X-Schedule-Stale-Count"
AUDIT_ACTION_PREFIX = "workflow_settings."


# --- Read model --------------------------------------------------------------


async def build_settings_payload(
    db: AsyncSession, principal: Principal, *, full: bool, clock: PlanClock
) -> WorkflowSettings:
    """The `GET` payload. With `full=False` (a chamber-PUT caller without
    Workflow Settings READ) workflows and lead times are omitted, and
    calendars and chambers are limited to the caller's scope.
    """

    workflows: list[WorkflowSetting] = []
    lead_times: list[LeadTimeSetting] = []
    categories: list[CategorySetting] = []
    template_times: list[datetime] = []
    if full:
        # P33-T09 (contract C1): the B1 list with each `template_version`.
        categories = [
            CategorySetting(
                code=c.code,
                label=c.label,
                workflow_id=c.workflow_id,
                rank=c.rank,
                template_version=c.template_version,
            )
            for c in sorted((await load_categories(db)).values(), key=lambda c: (c.rank, c.code))
        ]
        wf_rows = (
            (
                await db.execute(
                    select(Workflow)
                    .options(selectinload(Workflow.step_templates))
                    .order_by(Workflow.id)
                )
            )
            .scalars()
            .all()
        )
        for wf in wf_rows:
            # ADR 0078 R69-4: the workflow's own steps only.
            steps = sorted(
                (t for t in wf.step_templates if t.project_id is None),
                key=lambda t: t.sequence_order,
            )
            template_times.extend(t.updated_at for t in steps)
            workflows.append(
                WorkflowSetting(
                    id=wf.id,
                    name=wf.name,
                    steps=[
                        WorkflowStepSetting(
                            step_id=t.id,
                            code=t.code,
                            name=t.name,
                            kind=t.kind,
                            sequence_order=t.sequence_order,
                            predecessor_ids=list(t.predecessor_ids or []),
                            # ADR 0073: a Super-Admin-added step (O–Z).
                            added=dc.is_added_step_id(t.id),
                        )
                        for t in steps
                    ],
                )
            )
        all_templates = (
            (await db.execute(select(WorkflowStepTemplate).where(GLOBAL_TEMPLATE))).scalars().all()
        )
        seq = {t.id: t.sequence_order for t in all_templates}
        step_kind_by_id = {t.id: t.kind for t in all_templates}
        # P33-T07: categories in rank order (the `categories` table).
        category_order = (await load_catalog(db)).rank_by_code
        lt_rows = (await db.execute(select(WorkflowLeadTime))).scalars().all()
        lead_times = [
            LeadTimeSetting(
                workflow_id=lt.workflow_id,
                category=lt.category,
                step_id=lt.step_id,
                weeks=lt.weeks,
                # P33-T09 (contract C1).
                gap_weeks=lt.gap_weeks,
                effort_weight_weeks=lt.effort_weight_weeks,
                # P62 (contract P62 §3.1): null on a non-lab step.
                lab_hold_weeks=(
                    lt.lab_hold_weeks
                    if step_kind_by_id.get(lt.step_id) == WorkflowStepKind.LAB
                    else None
                ),
            )
            for lt in sorted(
                lt_rows,
                key=lambda lt: (
                    lt.workflow_id,
                    category_order.get(lt.category, len(category_order) + 1),
                    lt.category,
                    seq.get(lt.step_id, 0),
                ),
            )
        ]

    cal_stmt = (
        select(Hub, HubWorkCalendar)
        .join(HubWorkCalendar, HubWorkCalendar.hub_id == Hub.id)
        .order_by(Hub.name)
    )
    if not full:
        hub_filter = hub_scope_filter(principal, Hub.id)
        if hub_filter is not None:
            cal_stmt = cal_stmt.where(hub_filter)
    hub_calendars: list[HubCalendarSetting] = []
    calendar_times: list[datetime] = []
    for hub, cal in (await db.execute(cal_stmt)).all():
        calendar_times.append(cal.updated_at)
        hub_calendars.append(
            HubCalendarSetting(
                hub_id=hub.id,
                hub=hub.name,
                weekdays_per_week=cal.weekdays_per_week,
                national_holiday_days=float(cal.national_holiday_days),
                medical_leave_days=float(cal.medical_leave_days),
                casual_leave_days=float(cal.casual_leave_days),
                annual_leave_days=float(cal.annual_leave_days),
                weeks_in_year=cal.weeks_in_year,
                working_weeks_per_engineer=round2(
                    calendar_figures(cal, clock.week).working_weeks_per_engineer
                ),
            )
        )

    chamber_stmt = select(Chamber).order_by(Chamber.lab_region, Chamber.code)
    if not full:
        regions = await scoped_lab_regions(db, principal)
        if regions is not None:
            chamber_stmt = chamber_stmt.where(Chamber.lab_region.in_(regions))
    calendars = await load_calendars_by_region(db)
    chambers: list[ChamberSetting] = []
    chamber_times: list[datetime] = []
    for c in (await db.execute(chamber_stmt)).scalars().all():
        chamber_times.append(c.updated_at)
        figures = chamber_figures(c, region_holiday_weeks(calendars, c.lab_region))
        chambers.append(
            ChamberSetting(
                chamber_id=c.id,
                code=c.code,
                lab_region=c.lab_region,
                platforms=c.platforms,
                efficiency=float(c.efficiency),
                maintenance_weeks=float(c.maintenance_weeks),
                breakdown_weeks=float(c.breakdown_weeks),
                calibration_weeks=float(c.calibration_weeks),
                working_weeks_per_chamber=round2(figures.working_weeks_per_chamber),
                efficient_lab_weeks=round2(figures.efficient_lab_weeks),
            )
        )

    last = (
        await db.execute(
            select(AuditLogEntry.occurred_at, User.full_name)
            .outerjoin(User, User.id == AuditLogEntry.actor_user_id)
            .where(AuditLogEntry.action.startswith(AUDIT_ACTION_PREFIX, autoescape=True))
            .order_by(AuditLogEntry.occurred_at.desc())
            .limit(1)
        )
    ).first()
    if last is not None:
        updated_at, updated_by = last[0], last[1]
    else:
        stamps = template_times + calendar_times + chamber_times
        updated_at, updated_by = (max(stamps) if stamps else datetime.now(UTC)), None

    return WorkflowSettings(
        workflows=workflows,
        lead_times=lead_times,
        categories=categories,
        hub_calendars=hub_calendars,
        chambers=chambers,
        # P37-T04 (API_CONTRACT_P37 §2): the request's calendar week.
        current_week=clock.week,
        # P53 (R53-2): the search limit and plan-year end of the next run.
        horizon_weeks=await horizon_weeks_for(db, clock.week),
        within_year_week=plan_year_end_week(clock.week),
        updated_at=updated_at,
        updated_by=updated_by,
    )


async def _finish_put(
    db: AsyncSession,
    response: Response,
    principal: Principal,
    *,
    action: str,
    entity_type: str,
    entity_id: str,
    hub_id: uuid.UUID | None,
    before_state: dict[str, Any],
    after_state: dict[str, Any],
    clock: PlanClock,
    full_payload: bool = True,
) -> WorkflowSettings:
    """The common tail of every PUT: stale flags, audit row, commit, header,
    payload.
    """

    stale_count = await mark_all_schedulable_stale(db)
    db.add(
        AuditLogEntry(
            actor_user_id=principal.user_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            hub_id=hub_id,
            before_state=before_state,
            after_state={**after_state, "schedule_stale_count": stale_count},
        )
    )
    await db.commit()
    response.headers[STALE_COUNT_HEADER] = str(stale_count)
    return await build_settings_payload(db, principal, full=full_payload, clock=clock)


@router.get("", response_model=WorkflowSettings)
async def get_workflow_settings(
    db: AsyncSession = Depends(get_db),
    # P33-T09 (contract Part A): `workflow_templates` READ or
    # `workflow_settings` READ (both {Admin, Super Admin} today).
    current_user: Principal = Depends(require_workflow_templates_or_settings_read),
    clock: PlanClock = Depends(get_plan_clock),
) -> WorkflowSettings:
    return await build_settings_payload(db, current_user, full=True, clock=clock)


# --- Previews (P13-T16, docs/API_CONTRACT_P13.md §5) -------------------------------

WorkflowParam = Literal["PDD", "OEM"]


@router.get("/category-timelines", response_model=list[CategoryTimeline])
async def get_category_timelines(
    workflow: WorkflowParam = "PDD",
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(require_workflow_templates_or_settings_read),
) -> list[CategoryTimeline]:
    """Per category of `workflow` (rank order), each step's start and length
    from the saved template (lengths and signed gaps) and the precedence DAG,
    no capacity, FTE 1.0, one leader (`scheduling.template_timeline`;
    contract P33 C2). With all gaps 0 and design steps totally ordered, every
    start and duration equals the pre-P33 walk. Read-only, so no audit row."""

    return await category_timelines(db, workflow)


@router.get("/b-equivalent", response_model=list[BEquivalentRow])
async def get_b_equivalent(
    workflow: WorkflowParam = "PDD",
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(_read),
) -> list[BEquivalentRow]:
    """Per category of `workflow`, process-derived design and lab weeks and
    their ratio to B (PDD) or B-OEM (OEM), 2 dp, computed here."""

    previews = await load_category_previews(db, workflow)
    reference = next((p for p in previews if p.category == REFERENCE_CATEGORY[workflow]), None)
    ref_design = reference.design_weeks if reference is not None else 0
    ref_lab = reference.lab_weeks if reference is not None else 0
    return [
        BEquivalentRow(
            category=p.category,
            design_weeks=p.design_weeks,
            lab_weeks=p.lab_weeks,
            design_ratio=ratio(p.design_weeks, ref_design),
            lab_ratio=ratio(p.lab_weeks, ref_lab),
        )
        for p in previews
    ]


# --- Steps / precedence (ADR 0009) ---------------------------------------------


def _step_error(code: str, detail: str) -> CodedHTTPException:
    return CodedHTTPException(HTTP_422, code, detail)


def _step_refs(workflow_id: str, step_id: str) -> Callable[[str], Sequence[AuditRef]]:
    """P47: a step's field in the `steps_update` audit states
    (`steps.<step_id>.<field>`)."""

    def refs(name: str) -> Sequence[AuditRef]:
        return (AuditRef("Workflow", workflow_id, path_changed(f"steps.{step_id}.{name}")),)

    return refs


LAB_STEP_HAS_NO_CHAMBER = "LAB_STEP_HAS_NO_CHAMBER"


async def _resolve_lab_chamber_coverage(
    db: AsyncSession,
    templates: dict[str, WorkflowStepTemplate],
    proposed: dict[str, Any],
    body: StepsUpdateRequest,
) -> list[tuple[Chamber, list[str]]]:
    """P58 (docs/API_CONTRACT_P58.md §1): a lab step that no chamber lists in
    `allowed_stages` can never be booked, so every project that reaches it is
    LEFT_OUT `no_chamber`. Making a step `lab` without saying where it may run
    is therefore refused (409 `LAB_STEP_HAS_NO_CHAMBER`, `steps` listed).

    With `add_to_chambers` / `add_to_chambers_like`, every proposed lab step
    of this workflow that no chamber lists (the newly lab ones, and any left
    uncovered by an earlier save) is appended to those chambers. Returns the
    (chamber, steps to append) pairs; the caller writes and audits them. A
    step that was already `lab` and uncovered does not block a save on its
    own (the save that caused it predates this rule)."""

    lab_ids = sorted(sid for sid, s in proposed.items() if s.kind == WorkflowStepKind.LAB)
    if not lab_ids:
        return []
    adding = body.add_to_chambers is not None or body.add_to_chambers_like is not None
    chamber_stmt = select(Chamber).order_by(Chamber.code)
    if adding:
        chamber_stmt = chamber_stmt.with_for_update().execution_options(populate_existing=True)
    chambers = list((await db.execute(chamber_stmt)).scalars().all())
    covered = {sid for c in chambers for sid in (c.allowed_stages or [])}
    uncovered = [sid for sid in lab_ids if sid not in covered]
    becoming = [sid for sid in uncovered if templates[sid].kind != WorkflowStepKind.LAB]
    if not adding:
        if becoming:
            # "PDD-J and PDD-L" (never a Python list repr).
            named = (
                ", ".join(becoming[:-1]) + " and " + becoming[-1]
                if len(becoming) > 1
                else becoming[0]
            )
            raise CodedHTTPException(
                status.HTTP_409_CONFLICT,
                LAB_STEP_HAS_NO_CHAMBER,
                f"No chamber accepts lab step(s) {named}. Every project reaching such a "
                "step could not be scheduled. Say which chambers may run them "
                "(add_to_chambers or add_to_chambers_like), or add them on the Chambers tab "
                "first.",
                extra={"steps": becoming},
            )
        return []

    if body.add_to_chambers is not None:
        by_id = {c.id: c for c in chambers}
        unknown = [str(cid) for cid in body.add_to_chambers if cid not in by_id]
        if unknown:
            raise _step_error("UNKNOWN_CHAMBER", f"unknown chamber id(s) {unknown}")
        targets = [by_id[cid] for cid in dict.fromkeys(body.add_to_chambers)]
    else:
        like = body.add_to_chambers_like
        targets = [c for c in chambers if like in (c.allowed_stages or [])]
        if not targets:
            raise _step_error(
                "UNKNOWN_LIKE_STEP",
                f"no chamber lists step {like!r}; name a lab step a chamber already accepts",
            )
    out: list[tuple[Chamber, list[str]]] = []
    for c in targets:
        missing = [sid for sid in uncovered if sid not in (c.allowed_stages or [])]
        if missing:
            out.append((c, missing))
    return out


@router.put("/steps/{workflow_id}", response_model=WorkflowSettings)
async def put_workflow_steps(
    workflow_id: str,
    body: StepsUpdateRequest,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(_write),
    clock: PlanClock = Depends(get_plan_clock),
) -> WorkflowSettings:
    workflow = await db.get(Workflow, workflow_id)
    if workflow is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown workflow")
    # ADR 0073 (P64-T03): the add-step lock order. The band-rank lock first
    # (a successful save marks every schedulable project stale; 5 s, else
    # 503 `BAND_RANK_BUSY`), then the workflow row `FOR UPDATE`, so a save
    # and `POST /workflow-settings/steps/{id}` serialise: whichever waits
    # re-reads the other's committed steps below (a save built before a step
    # was added is then a `BAD_STEP_SET`, never a lost successor link).
    await lock_band_ranks(db)
    await db.execute(select(Workflow.id).where(Workflow.id == workflow_id).with_for_update())
    # P47 (ADR 0059 C1): the workflow's step rows `FOR UPDATE` (id order),
    # re-read, so the `base` comparison and the write agree.
    templates_stmt = (
        select(WorkflowStepTemplate)
        .where(WorkflowStepTemplate.workflow_id == workflow_id, GLOBAL_TEMPLATE)
        .order_by(WorkflowStepTemplate.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    templates = {t.id: t for t in (await db.execute(templates_stmt)).scalars().all()}

    submitted = [s.step_id for s in body.steps]
    if len(submitted) != len(set(submitted)) or set(submitted) != set(templates):
        raise _step_error(
            "BAD_STEP_SET",
            f"steps must list each of the {len(templates)} steps of workflow "
            f"{workflow_id!r} exactly once",
        )
    first_id = min(templates.values(), key=lambda t: t.sequence_order).id
    for s in body.steps:
        if s.step_id in s.predecessor_ids:
            raise _step_error("SELF_REFERENCE", f"step {s.step_id!r} lists itself as a predecessor")
        if len(s.predecessor_ids) != len(set(s.predecessor_ids)):
            raise _step_error("BAD_PREDECESSOR", f"step {s.step_id!r} repeats a predecessor")
        unknown = [p for p in s.predecessor_ids if p not in templates]
        if unknown:
            raise _step_error(
                "BAD_PREDECESSOR",
                f"step {s.step_id!r} references {unknown}, which are not steps of "
                f"workflow {workflow_id!r}",
            )
        if s.step_id != first_id and not s.predecessor_ids:
            raise _step_error(
                "EMPTY_PREDECESSORS",
                f"step {s.step_id!r} has no predecessors; only the first step "
                f"({first_id!r}) may have none",
            )

    proposed = {s.step_id: s for s in body.steps}
    conflicts: list[FieldConflict] = []
    for s in body.steps:
        if s.base:
            template = templates[s.step_id]
            conflicts.extend(
                find_conflicts(
                    entity="workflow_step",
                    entity_id=s.step_id,
                    label=template.name,
                    base=s.base,
                    requested={"kind": s.kind, "predecessor_ids": s.predecessor_ids},
                    current={
                        "kind": template.kind,
                        "predecessor_ids": list(template.predecessor_ids or []),
                    },
                    refs=_step_refs(workflow_id, s.step_id),
                )
            )
    await raise_edit_conflict(db, current_user, conflicts)
    try:
        build_workflows(
            tuple(
                SchedWorkflowStepTemplate(
                    workflow_id=workflow_id,
                    step_id=t.id,
                    code=t.code,
                    name=t.name,
                    kind=proposed[t.id].kind.value,
                    sequence_order=t.sequence_order,
                    predecessor_ids=tuple(proposed[t.id].predecessor_ids),
                )
                for t in templates.values()
            )
        )
    except ValueError as exc:
        # Every other rejection reason was pre-checked above.
        raise _step_error("CYCLE", str(exc)) from exc
    # ADR 0078 (R69-6 as ruled): every project of the workflow with live
    # project-only steps keeps a valid DAG (422 `CYCLE` naming the project).
    await check_projects_dag(
        db,
        workflow_id,
        tuple(
            SchedWorkflowStepTemplate(
                workflow_id=workflow_id,
                step_id=t.id,
                code=t.code,
                name=t.name,
                kind=proposed[t.id].kind.value,
                sequence_order=t.sequence_order,
                predecessor_ids=tuple(proposed[t.id].predecessor_ids),
            )
            for t in templates.values()
        ),
    )

    leaving_lab = [
        sid
        for sid, s in proposed.items()
        if templates[sid].kind == WorkflowStepKind.LAB and s.kind != WorkflowStepKind.LAB
    ]
    if leaving_lab:
        in_use_stmt = select(Chamber.code).where(
            or_(*(any_(Chamber.allowed_stages) == sid for sid in leaving_lab))
        )
        in_use = (await db.execute(in_use_stmt)).scalars().all()
        if in_use:
            raise _step_error(
                "KIND_IN_USE",
                f"step(s) {sorted(leaving_lab)} are in the allowed_stages of chamber(s) "
                f"{sorted(in_use)}; remove them there before changing the kind",
            )

    chamber_additions = await _resolve_lab_chamber_coverage(db, templates, proposed, body)

    before = {
        sid: {"kind": t.kind.value, "predecessor_ids": list(t.predecessor_ids or [])}
        for sid, t in sorted(templates.items())
    }
    kinds_changed = any(templates[sid].kind != s.kind for sid, s in proposed.items())
    for sid, s in proposed.items():
        templates[sid].kind = s.kind
        templates[sid].predecessor_ids = list(s.predecessor_ids)
    await db.flush()
    rederived = 0
    if kinds_changed:
        # ADR 0041 R6: the effort split depends on which steps are design /
        # lab, so a step-kind edit re-derives every project with a figure
        # (frozen ones excepted, I10). R7 rejects the whole edit.
        try:
            results = await rederive_all_projects(
                db, trigger=TRIGGER_STEP_KIND_EDIT, actor_user_id=current_user.user_id
            )
        except EffortSplitRejected as exc:
            await db.rollback()
            raise split_rejected_error(exc) from exc
        rederived = sum(1 for r in results if r.changed)
    after = {
        sid: {"kind": t.kind.value, "predecessor_ids": list(t.predecessor_ids or [])}
        for sid, t in sorted(templates.items())
    }
    # P58: the chambers that now accept the new lab step(s), one audit row
    # each (the chamber's own before / after state), in this transaction.
    added_by_code: dict[str, list[str]] = {}
    for chamber, steps in chamber_additions:
        chamber_before = chamber_audit_state(chamber)
        chamber.allowed_stages = [*(chamber.allowed_stages or []), *steps]
        added_by_code[chamber.code] = steps
        db.add(
            AuditLogEntry(
                actor_user_id=current_user.user_id,
                action=f"{AUDIT_ACTION_PREFIX}chamber_allowed_stages_add",
                entity_type="Chamber",
                entity_id=str(chamber.id),
                hub_id=None,
                before_state=chamber_before,
                after_state={
                    **chamber_audit_state(chamber),
                    "added_stages": steps,
                    "via": f"{AUDIT_ACTION_PREFIX}steps_update",
                    "workflow_id": workflow_id,
                },
            )
        )
    if chamber_additions:
        await db.flush()
    return await _finish_put(
        db,
        response,
        current_user,
        clock=clock,
        action=f"{AUDIT_ACTION_PREFIX}steps_update",
        entity_type="Workflow",
        entity_id=workflow_id,
        hub_id=None,
        before_state={"steps": before},
        after_state={
            "steps": after,
            "effort_rederived_projects": rederived,
            **({"chamber_stages_added": added_by_code} if added_by_code else {}),
        },
    )


# --- Add a step (ADR 0073, R64-1 … R64-8) -------------------------------------------


@router.post(
    "/steps/{workflow_id}",
    response_model=AddStepResponse,
    status_code=status.HTTP_201_CREATED,
)
async def add_workflow_step_endpoint(
    workflow_id: str,
    body: AddStepRequest,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(_super_admin_only),
    clock: PlanClock = Depends(get_plan_clock),
) -> AddStepResponse:
    """Super Admin only (R64-1; 403 otherwise). One transaction
    (`services.workflow_step_add`): the step joins the template after
    `insert_after_step_id`, later steps shift +1, every existing project of
    the workflow gets a 0-week copy, the schedulable ones are marked stale
    (`X-Schedule-Stale-Count`), one `workflow_step.add` audit row. No run is
    dispatched. 404 for an unknown workflow; 422 codes in the service."""

    workflow = await db.get(Workflow, workflow_id)
    if workflow is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown workflow")
    result = await add_workflow_step(db, workflow, body, actor_user_id=current_user.user_id)
    await db.commit()
    response.headers[STALE_COUNT_HEADER] = str(result.stale_count)
    return AddStepResponse(
        step_id=result.step_id,
        projects_updated=result.projects_updated,
        settings=await build_settings_payload(db, current_user, full=True, clock=clock),
    )


# --- Lead times (ADR 0007): retired at P33-T10 ------------------------------------


@router.put(
    "/lead-times",
    status_code=status.HTTP_410_GONE,
    response_model=None,
    responses={status.HTTP_410_GONE: {"description": "USE_TEMPLATE_APPLY"}},
)
async def put_lead_times(
    current_user: Principal = Depends(get_current_principal),
) -> None:
    """Retired (ADR 0045 §5, contract P33 Part G): 410 `USE_TEMPLATE_APPLY`.
    The Lead times tab saves through `POST /workflow-templates/apply-preview`
    and `/apply`, so a template edit reaches a project only by the stage rule.
    Still authenticated (401 without a session); the body is not read."""

    raise CodedHTTPException(
        status.HTTP_410_GONE,
        "USE_TEMPLATE_APPLY",
        "Lead times are edited through the category template apply "
        "(POST /workflow-templates/apply).",
    )


# --- Hub calendars (ADR 0008) ------------------------------------------------------


def _calendar_state(cal: HubWorkCalendar) -> dict[str, Any]:
    return {
        "weekdays_per_week": cal.weekdays_per_week,
        "national_holiday_days": float(cal.national_holiday_days),
        "medical_leave_days": float(cal.medical_leave_days),
        "casual_leave_days": float(cal.casual_leave_days),
        "annual_leave_days": float(cal.annual_leave_days),
        "weeks_in_year": cal.weeks_in_year,
    }


@router.put("/hub-calendars/{hub_id}", response_model=WorkflowSettings)
async def put_hub_calendar(
    hub_id: uuid.UUID,
    body: HubCalendarUpdateRequest,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(_write),
    clock: PlanClock = Depends(get_plan_clock),
) -> WorkflowSettings:
    hub = await db.get(Hub, hub_id)
    if hub is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown hub")
    if hub.capacity_hub_id is not None:
        # P29 (ADR 0042 §1): a capacity member hub (OEM-HCK, OEM-Seitek) uses
        # its capacity hub's calendar; it has none of its own.
        raise CodedHTTPException(
            HTTP_422,
            "HUB_NOT_CAPACITY_HUB",
            "This hub uses its capacity hub's work calendar; edit that one instead.",
        )
    cal_stmt = select(HubWorkCalendar).where(HubWorkCalendar.hub_id == hub_id)
    if body.base:
        # P47 (ADR 0059 C1): the calendar row `FOR UPDATE`, re-read.
        cal_stmt = cal_stmt.with_for_update().execution_options(populate_existing=True)
    cal = (await db.execute(cal_stmt)).scalar_one_or_none()
    fields = body.model_dump(exclude={"base"})
    if cal is not None:
        # No stored calendar yet: this PUT creates it, nothing to compare.
        await check_base(
            db,
            current_user,
            entity="hub_calendar",
            entity_id=hub_id,
            label=hub.name.value,
            base=body.base,
            requested=fields,
            current=_calendar_state(cal),
            refs=field_refs("HubWorkCalendar", str(hub_id)),
            hub_id=hub_id,
        )
    weeks_in_year = cal.weeks_in_year if cal is not None else 52
    deduction = (
        body.national_holiday_days
        + body.medical_leave_days
        + body.casual_leave_days
        + body.annual_leave_days
    ) / body.weekdays_per_week
    if deduction >= weeks_in_year:
        raise CodedHTTPException(
            HTTP_422,
            "BAD_CALENDAR",
            "The leave and holiday days add up to the whole year or more.",
        )

    before = _calendar_state(cal) if cal is not None else {}
    if cal is None:
        cal = HubWorkCalendar(hub_id=hub_id, weeks_in_year=52, **fields)
        db.add(cal)
    else:
        for key, value in fields.items():
            setattr(cal, key, value)
    await db.flush()
    return await _finish_put(
        db,
        response,
        current_user,
        clock=clock,
        action=f"{AUDIT_ACTION_PREFIX}hub_calendar_update",
        entity_type="HubWorkCalendar",
        entity_id=str(hub_id),
        hub_id=hub_id,
        before_state=before,
        after_state=_calendar_state(cal),
    )


# --- Chamber downtime (ADR 0008) -----------------------------------------------------


@router.put("/chambers/{chamber_id}", response_model=WorkflowSettings)
async def put_chamber(
    chamber_id: uuid.UUID,
    body: ChamberSettingUpdateRequest,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    clock: PlanClock = Depends(get_plan_clock),
) -> WorkflowSettings:
    """Super Admin (Workflow Settings WRITE) edits any chamber. A caller with
    Capacity Planning WRITE edits chambers in their own lab region(s) only.
    Everyone else gets 403.
    """

    settings_writer = principal_can(current_user, Surface.WORKFLOW_SETTINGS, Action.WRITE)
    planning_writer = principal_can(current_user, Surface.CAPACITY_PLANNING, Action.WRITE)
    if not (settings_writer or planning_writer):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Requires write on workflow_settings or capacity_planning",
        )

    stmt = select(Chamber).where(Chamber.id == chamber_id)
    if not settings_writer:
        regions = await scoped_lab_regions(db, current_user)
        if regions is not None:
            stmt = stmt.where(Chamber.lab_region.in_(regions))
    # P62-R01 (S62-1): a plain scoped read first (404 / scope).
    chamber = (await db.execute(stmt)).scalar_one_or_none()
    if chamber is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Chamber not found")

    updates = body.model_dump(exclude_unset=True, exclude={"base"})
    for key, value in updates.items():
        if value is None:
            raise CodedHTTPException(
                HTTP_422, "NULL_NOT_ALLOWED", f"{key} may not be null"
            )
    # P62-R01 (S62-1, run-307 deadlock order): every successful PUT marks
    # every schedulable project stale (`_finish_put`), so the band-rank lock
    # comes FIRST (5 s, else 503 `BAND_RANK_BUSY`, nothing written), after
    # authorisation, lookup and validation, before the chamber row lock (the
    # `FOR UPDATE` re-read below, or the flush's UPDATE).
    await lock_band_ranks(db)
    if body.base:
        # P47 (ADR 0059 C1): the chamber row `FOR UPDATE`, re-read.
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
        chamber = (await db.execute(stmt)).scalar_one_or_none()
        if chamber is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Chamber not found")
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
    before = chamber_audit_state(chamber)
    for key, value in updates.items():
        setattr(chamber, key, value)
    if "platforms" in updates:
        chamber.max_concurrent = updates["platforms"]
    await db.flush()
    return await _finish_put(
        db,
        response,
        current_user,
        clock=clock,
        action=f"{AUDIT_ACTION_PREFIX}chamber_update",
        entity_type="Chamber",
        entity_id=str(chamber.id),
        hub_id=None,
        before_state=before,
        after_state=chamber_audit_state(chamber),
        full_payload=principal_can(current_user, Surface.WORKFLOW_SETTINGS, Action.READ),
    )

