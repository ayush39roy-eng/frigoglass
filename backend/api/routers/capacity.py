"""RPD Capacity surface — read models only (`docs/PROJECT_AND_STACK.md` §2).
No mutations in this file.

**RBAC (P3-T02)**: every endpoint requires a validated OIDC token (401) and
`CAPACITY`/`READ` (Portfolio Manager, Hub Planner, Executive Viewer, Admin —
Engineer/Auditor get 403).

**Hub-scoped (P3-T03)**: every endpoint below is filtered to the caller's
own hub(s) via `services.hub_scope` unless `current_user.hub_scope_all` —
`hub_load_vs_capacity` filters the `Hub` rows themselves (so a Hub Planner's
response only contains their own hub(s)' rows); `class_breakdown` filters
the underlying `Project` join; `utilization_matrix` filters `Engineer` by
hub and `Chamber` by the caller's scoped lab region(s)
(`services.hub_scope.scoped_lab_regions` — see `api/routers/chambers.py`'s
module docstring for why Chamber can't be filtered by hub_id directly).

**Supply (P9-T03, ADR 0008).** The capacity *supply* figures are the
client's formulas from docs/DOMAIN_RULES.md "Capacity supply", computed by
`services.capacity_supply` from the stored hub calendars and chamber
downtime (I17). They are reporting figures; downtime does not gate
week-level booking. FTE gates design speed (ADR 0032, superseding ADR 0002:
a design step spans `ceil(duration / fte)` elapsed weeks), but every *load*
figure here sums effort (`duration_weeks`), never the elapsed span. The
*load* figures come from the
active `ScheduleRun` snapshot and reconcile with Invariants I6/I7. Step
kinds are read from that run's `workflow_snapshot` (`services.active_run`).

**Booked % and areas (P11, ADR 0016).** Every hub row also carries
`booked_pct = load / capacity × 100` and an `available` / `near_full` /
`full` status, for year and remaining, design and lab, plus its `area`. The
summary adds the Europe / India roll-up (`areas`), built from the in-scope
hub rows only, with each lab region counted once (I19). Reporting figures:
they never gate booking.

**Global hub filter (P12, ADR 0020).** Every GET here takes an optional
`hub_id`, ANDed with the RBAC scope (never widening; out of scope → empty
rows / zero totals, not 403). `/capacity/hubs` then serves only that hub's
row, and `areas[]` only the area containing it (its design figures are that
hub's; its lab figures stay region-wide, ADR 0020 §4).

**Country filter (P13, ADR 0025).** Every GET here also takes an optional
`region` (`LabRegion`), ANDed the same way: hub rows are reduced to the
region's hubs, so `areas[]` reduces to the containing area (Greece/Romania →
Europe, India → India) and the lab figures/chambers to that lab region.

**Capacity hubs (P29, ADR 0042, `docs/API_CONTRACT_P29.md`).** The hub
table serves the four CAPACITY hubs; R&D-Greece's row aggregates OEM-HCK and
OEM-Seitek (`members`, `selected_member`), and supply counts only engineers
with `counts_in_capacity`. The engineer lists (utilization matrix, heatmap)
resolve a member-hub filter to its capacity hub (`services.capacity_hubs`).
The class breakdown is a per-project count and keeps the six hubs in `by_hub`.

**Priority split (P13-T11, `docs/API_CONTRACT_P13.md` §6).** Each hub row
carries `design_load_by_priority` / `lab_load_by_priority` (`P1`..`P4`,
`Queue`), built in the same loop and on the same basis as `design_load_weeks`
/ `lab_load_weeks`, so they sum to them (`services.capacity_priority`). Each
class row carries the same split of its counts plus `by_hub`. The
utilization matrix is engineer × week and chamber × week, not the hub table,
so per §6 it gains nothing: the hub-level split is served on the hub rows,
and no engineer-level figure is added (OQ #8).
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

import domain_constants as dc
from api.db import get_db
from api.deps import require_permission
from api.query_params import HubIdListQuery, RegionListQuery
from core.principal import Principal
from core.rbac import Action, Surface
from models.audit import AuditLogEntry
from models.chamber import Chamber
from models.engineer import Engineer
from models.enums import (
    NON_SCHEDULABLE_STATUSES,
    HubName,
    LabRegion,
    ProjectPriority,
    RoleName,
    WorkflowStepKind,
)
from models.hub import Hub, HubWorkCalendar
from models.project import Project
from models.schedule import ScheduleRun, ScheduleRunProjectOutcome, ScheduleRunProjectStep
from scheduling.weeks import PLAN_YEAR_WEEKS, year_end, year_of, year_start
from schemas.capacity import (
    CapacityArea,
    CapacityChamberRow,
    CapacityHubMember,
    CapacityTotals,
    ChamberWeekLoad,
    ClassBreakdown,
    ClassBreakdownHubRow,
    ClassBreakdownRow,
    EngineerUtilizationResponse,
    EngineerUtilizationRow,
    EngineerWeekLoad,
    EngineerWeekUtilization,
    HubCapacityRow,
    HubCapacitySummary,
    LabRegionCapacityRow,
    PriorityCountSplit,
    PriorityLoadSplit,
    UtilizationMatrix,
    YearRemaining,
)
from services.active_run import get_active_run, step_kinds_for_run
from services.capacity_hubs import (
    capacity_rows_for_request,
    counted_fte_by_capacity_hub,
    engineer_hub_filter,
    load_capacity_hub_map,
)
from services.capacity_priority import (
    PRIORITY_BUCKET_LABELS,
    PRIORITY_BUCKETS,
    SCHEDULABLE_STATUSES,
    count_split,
    need_to_finish,
    priority_bucket,
    split_to_total,
)
from services.capacity_supply import (
    area_for_region,
    booking,
    calendar_figures,
    chamber_figures,
    design_capacity,
    gap_and_completion,
    hub_weekdays_per_week,
    lab_remaining_fraction,
    load_calendars_by_region,
    region_holiday_weeks,
    region_weekdays_per_week,
    round2,
    to_days,
)
from services.categories import load_catalog
from services.delivery_serving import run_leader_tails
from services.demand_load import load_demand
from services.hub_scope import (
    hub_id_list,
    narrowed_hub_filter,
    narrowed_lab_regions,
    region_list,
)
from services.lab_hold import run_row_held_weeks, run_row_lab_weeks
from services.plan_clock import PlanClock, get_plan_clock
from services.run_row_leaders import books_engineer_filter, row_weeks_by_engineer
from services.run_step_effort import engineer_effort_for_rows

router = APIRouter(prefix="/capacity", tags=["capacity"])

#: P42 (ADR 0056 R42-3): bands a non-frozen project is never scheduled in.
_NOT_SCHEDULED_BANDS: tuple[ProjectPriority, ...] = tuple(
    ProjectPriority(code) for code in sorted(dc.NOT_SCHEDULED_PRIORITIES)
)

_read = require_permission(Surface.CAPACITY, Action.READ)


async def _active_run(db: AsyncSession) -> ScheduleRun | None:
    return await get_active_run(db)


@router.get("/hub-load", response_model=HubCapacitySummary)
@router.get("/hubs", response_model=HubCapacitySummary)
async def hub_load_vs_capacity(
    hub_id: HubIdListQuery = None,
    region: RegionListQuery = None,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(_read),
    clock: PlanClock = Depends(get_plan_clock),
) -> HubCapacitySummary:
    """Per-capacity-hub load vs. supply (docs/API_CONTRACT_P9.md §4, ADR 0008;
    ADR 0042, docs/API_CONTRACT_P29.md §2).

    Served at `/capacity/hub-load` (the pre-P9 path the frontend calls) and at
    `/capacity/hubs` (the path named in the contract doc). Same handler.

    ADR 0042: one row per CAPACITY hub (R&D-Greece, R&D-India, PD-India,
    PD-Romania). R&D-Greece's row aggregates its own projects and those of
    its member hubs OEM-HCK and OEM-Seitek; its supply is Greece's calendar
    × Σ fte of Greece's engineers with `counts_in_capacity`. A row is served
    when any of its hubs is in the caller's scope AND the `hub_id` / `region`
    filter (so `hub_id` = OEM-HCK gives the Greece row with
    `selected_member` = OEM-HCK); its aggregate figures always cover every
    member (ADR 0042 §8, like the ADR 0016 area figures), and `members` lists
    only the in-scope hubs.

    The region-level lab figures sum over every project and chamber of the
    row's lab region, including hubs outside the caller's scope, because lab
    capacity is shared across a region. Only the aggregate leaves this
    function.
    """

    cmap, row_scopes = await capacity_rows_for_request(db, current_user, hub_id, region)
    active_run = await _active_run(db)
    # P37-T04 (ADR 0052 §4 (c), I19): the remaining supply and the
    # `remaining_weeks` beside it are at the request's calendar week.
    current_week = clock.week

    # --- Booked load (I6/I7 rev., ADR 0041), from the active run only, per
    # PROJECT hub: Σ effort of the non-skipped rows the run booked. Served as
    # `*_load_booked_weeks`; no booked % is derived from it (I19 rev.).
    booked_design: dict[uuid.UUID, int] = defaultdict(int)
    booked_projects: dict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
    booked_lab_by_region: dict[LabRegion, float] = defaultdict(float)
    if active_run is not None:
        kinds = await step_kinds_for_run(db, active_run)
        steps = (
            await db.execute(
                select(
                    Project.id,
                    Project.hub_id,
                    Hub.lab_region,
                    ScheduleRunProjectStep.step_template_id,
                    ScheduleRunProjectStep.duration_weeks,
                    ScheduleRunProjectStep.skipped,
                    ScheduleRunProjectStep.lab_hold_weeks,
                )
                .join(Project, ScheduleRunProjectStep.project_id == Project.id)
                .join(Hub, Project.hub_id == Hub.id)
                .where(
                    ScheduleRunProjectStep.schedule_run_id == active_run.id,
                    # ADR 0072 (I68): a passed row books nothing.
                    ScheduleRunProjectStep.passed.is_(False),
                )
            )
        ).all()
        for step_project, step_hub_id, step_region, step_id, duration, skipped, hold in steps:
            # design-kind → design, lab-kind → lab (× 1.0); elapsed and
            # skipped rows add 0.
            if skipped:
                continue
            kind = kinds.get(step_id)
            if kind == WorkflowStepKind.DESIGN:
                booked_design[step_hub_id] += duration
                booked_projects[step_hub_id].add(step_project)
            elif kind == WorkflowStepKind.LAB:
                # ADR 0071 I66: the room weeks `h` (NULL = duration_weeks).
                booked_lab_by_region[step_region] += (
                    run_row_lab_weeks(duration, hold) * dc.LAB_STEP_CONSUMPTION_PER_PROJECT_WEEK
                )

    # --- Demand load (I25, ADR 0041), from live project + step rows, never
    # from the run. Every stored project; only aggregates leave (ADR 0042 §8).
    demand = await load_demand(db)
    demand_by_hub = demand.by_hub()
    # Priority split (R12: sums to the full-year demand), per project hub /
    # per lab region; lab is region-wide like the lab demand itself.
    design_by_priority: dict[uuid.UUID, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    lab_by_priority: dict[LabRegion, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    lab_full_year_by_hub: dict[uuid.UUID, float] = defaultdict(float)
    # P45-T01 (D45-2): the same split of the REMAINING demand (I25 rem; 0 for
    # a non-schedulable status and for a non-frozen P4/Q project, R42-6), so
    # it sums to `*_load_remaining_weeks`. Same snapshot, no extra query.
    design_rem_by_priority: dict[uuid.UUID, dict[str, float]] = defaultdict(
        lambda: defaultdict(float)
    )
    lab_rem_by_priority: dict[LabRegion, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for d in demand.projects.values():
        if not d.in_full_year:
            continue
        bucket = priority_bucket(d.priority, d.status)
        design_by_priority[d.hub_id][bucket] += d.design_full_year
        lab_by_priority[d.lab_region][bucket] += d.lab_full_year
        lab_full_year_by_hub[d.hub_id] += d.lab_full_year
        design_rem_by_priority[d.hub_id][bucket] += d.design_remaining
        lab_rem_by_priority[d.lab_region][bucket] += d.lab_remaining

    # --- Estimated load (OQ #12; deprecated by ADR 0041 R13): live project
    # fields, schedulable projects. Kept for one release.
    est_design: dict[uuid.UUID, float] = defaultdict(float)
    est_lab_by_region: dict[LabRegion, float] = defaultdict(float)
    est_rows = (
        await db.execute(
            select(
                Project.hub_id,
                Hub.lab_region,
                Project.estimated_design_weeks,
                Project.estimated_lab_weeks,
                Project.certification_testing_required,
            )
            .join(Hub, Project.hub_id == Hub.id)
            .where(Project.status.not_in(list(NON_SCHEDULABLE_STATUSES)))
            # P42 (R42-6, I25): a non-frozen P4/Q project is never scheduled,
            # so it leaves the remaining-demand figures (frozen ones book).
            .where(
                or_(
                    Project.frozen.is_(True),
                    Project.priority.is_(None),
                    Project.priority.not_in(_NOT_SCHEDULED_BANDS),
                )
            )
        )
    ).all()
    for est_hub_id, est_region, est_d, est_l, cert_required in est_rows:
        if est_d is not None:
            est_design[est_hub_id] += float(est_d)
        if est_l is not None and cert_required:
            est_lab_by_region[est_region] += float(est_l)

    # --- Supply (ADR 0008), per capacity hub (ADR 0042) ----------------------
    fte_by_capacity_hub, _counted, _not_counted = await counted_fte_by_capacity_hub(db, cmap)
    calendar_by_hub = {
        c.hub_id: c for c in (await db.execute(select(HubWorkCalendar))).scalars().all()
    }
    calendars = await load_calendars_by_region(db)
    chambers_by_region: dict[LabRegion, list[CapacityChamberRow]] = defaultdict(list)
    lab_year_by_region: dict[LabRegion, float] = defaultdict(float)
    for c in (await db.execute(select(Chamber).order_by(Chamber.code))).scalars().all():
        figures = chamber_figures(c, region_holiday_weeks(calendars, c.lab_region))
        lab_year_by_region[c.lab_region] += figures.efficient_lab_weeks
        chambers_by_region[c.lab_region].append(
            CapacityChamberRow(
                chamber_id=c.id,
                code=c.code,
                platforms=c.platforms,
                efficiency=float(c.efficiency),
                working_weeks_per_chamber=round2(figures.working_weeks_per_chamber),
                efficient_lab_weeks=round2(figures.efficient_lab_weeks),
            )
        )
    lab_fraction = lab_remaining_fraction(current_week)

    rows: list[HubCapacityRow] = []
    for scope in row_scopes:
        h = cmap.hubs[scope.capacity_hub_id]
        group = scope.all_member_ids
        cal_row = calendar_by_hub.get(h.id)
        cal = calendar_figures(cal_row, current_week)
        fte = fte_by_capacity_hub.get(h.id, 0.0)
        design_year, design_remaining = design_capacity(cal_row, fte, current_week)
        wd = hub_weekdays_per_week(cal_row)
        lab_wd = region_weekdays_per_week(calendars, h.lab_region)
        lab_year = lab_year_by_region.get(h.lab_region, 0.0)
        lab_remaining = lab_year * lab_fraction
        # I25: full-year and remaining demand of the capacity hub (own +
        # members), the scheduler package's `compute_demand_load`.
        d_load = demand.design_full_year(h.name.value)
        d_rem = demand.design_remaining(h.name.value)
        d_booked = sum(booked_design.get(m, 0) for m in group)
        d_split: dict[str, float] = defaultdict(float)
        for m in group:
            for member_bucket, member_weeks in design_by_priority.get(m, {}).items():
                d_split[member_bucket] += member_weeks
        d_rem_split: dict[str, float] = defaultdict(float)
        for m in group:
            for member_bucket, member_weeks in design_rem_by_priority.get(m, {}).items():
                d_rem_split[member_bucket] += member_weeks
        l_load = demand.lab_full_year(h.lab_region)
        l_rem = demand.lab_remaining(h.lab_region)
        l_booked = booked_lab_by_region.get(h.lab_region, 0.0)
        # P45-T01: full-year split (D45-1, the same figures as
        # `*_load_by_priority`), remaining split and the D45-2 need figures
        # on the served (2 dp) remaining split and remaining capacity.
        d_demand_split = split_to_total(d_split, d_load)
        l_demand_split = split_to_total(lab_by_priority.get(h.lab_region, {}), l_load)
        d_rem_served = split_to_total(d_rem_split, d_rem)
        l_rem_served = split_to_total(lab_rem_by_priority.get(h.lab_region, {}), l_rem)
        d_need_p1, d_need_p1_p2 = need_to_finish(d_rem_served, design_remaining)
        l_need_p1, l_need_p1_p2 = need_to_finish(l_rem_served, lab_remaining)
        # I19 rev.: year pairs full-year demand with the yearly capacity,
        # remaining pairs remaining demand with the remaining capacity; gap
        # and completion use the same pairs.
        d_gap_y, d_pct_y = gap_and_completion(d_load, design_year)
        d_gap_r, d_pct_r = gap_and_completion(d_rem, design_remaining)
        l_gap_y, l_pct_y = gap_and_completion(l_load, lab_year)
        l_gap_r, l_pct_r = gap_and_completion(l_rem, lab_remaining)
        # ADR 0016 / I19: booked % on the row's *served* (2 dp) figures.
        d_book_y = booking(d_load, round2(design_year))
        d_book_r = booking(d_rem, round2(design_remaining))
        l_book_y = booking(round2(l_load), round2(lab_year))
        l_book_r = booking(round2(l_rem), round2(lab_remaining))
        members = (
            [
                CapacityHubMember(
                    hub=cmap.name(m),
                    own=m == h.id,
                    project_count=sum(1 for d in demand_by_hub.get(m, []) if d.in_full_year),
                    design_load_weeks=sum(
                        d.design_full_year for d in demand_by_hub.get(m, []) if d.in_full_year
                    ),
                    design_load_remaining_weeks=sum(
                        d.design_remaining for d in demand_by_hub.get(m, []) if d.in_full_year
                    ),
                    design_load_booked_weeks=booked_design.get(m, 0),
                    booked_project_count=len(booked_projects.get(m, ())),
                )
                for m in scope.member_ids
            ]
            if len(group) > 1
            else []
        )
        rows.append(
            HubCapacityRow(
                hub=h.name,
                lab_region=h.lab_region,
                design_load_weeks=d_load,
                design_load_remaining_weeks=d_rem,
                design_load_booked_weeks=d_booked,
                design_load_estimated_weeks=round2(sum(est_design.get(m, 0.0) for m in group)),
                lab_load_weeks=round2(l_load),
                lab_load_remaining_weeks=round2(l_rem),
                lab_load_booked_weeks=round2(l_booked),
                lab_load_estimated_weeks=round2(est_lab_by_region.get(h.lab_region, 0.0)),
                engineer_fte_total=round2(fte),
                working_weeks_per_engineer=round2(cal.working_weeks_per_engineer),
                design_capacity_year=round2(design_year),
                design_capacity_remaining=round2(design_remaining),
                lab_capacity_year=round2(lab_year),
                lab_capacity_remaining=round2(lab_remaining),
                design_gap_year=round2(d_gap_y),
                design_completion_pct_year=_pct(d_pct_y),
                design_gap_remaining=round2(d_gap_r),
                design_completion_pct_remaining=_pct(d_pct_r),
                lab_gap_year=round2(l_gap_y),
                lab_completion_pct_year=_pct(l_pct_y),
                lab_gap_remaining=round2(l_gap_r),
                lab_completion_pct_remaining=_pct(l_pct_r),
                remaining_fraction=round(cal.remaining_fraction, 4),
                chambers=chambers_by_region.get(h.lab_region, []),
                design_capacity_weeks=round2(design_remaining),
                lab_capacity_units=round2(lab_remaining),
                lab_load_units=round2(sum(lab_full_year_by_hub.get(m, 0.0) for m in group)),
                design_booked_pct_year=d_book_y[0],
                design_booked_pct_remaining=d_book_r[0],
                lab_booked_pct_year=l_book_y[0],
                lab_booked_pct_remaining=l_book_r[0],
                design_booking_status_year=d_book_y[1],
                design_booking_status_remaining=d_book_r[1],
                lab_booking_status_year=l_book_y[1],
                lab_booking_status_remaining=l_book_r[1],
                area=area_for_region(h.lab_region),
                design_load_by_priority=PriorityLoadSplit(**d_demand_split),
                lab_load_by_priority=PriorityLoadSplit(**l_demand_split),
                design_demand_by_priority=PriorityLoadSplit(**d_demand_split),
                lab_demand_by_priority=PriorityLoadSplit(**l_demand_split),
                design_remaining_by_priority=PriorityLoadSplit(**d_rem_served),
                lab_remaining_by_priority=PriorityLoadSplit(**l_rem_served),
                design_need_p1_weeks=d_need_p1,
                design_need_p1_p2_weeks=d_need_p1_p2,
                lab_need_p1_weeks=l_need_p1,
                lab_need_p1_p2_weeks=l_need_p1_p2,
                weekdays_per_week=wd,
                capacity_days=_days(round2(design_year), round2(design_remaining), wd),
                load_days=_days(d_load, d_rem, wd),
                lab_weekdays_per_week=lab_wd,
                lab_capacity_days=_days(round2(lab_year), round2(lab_remaining), lab_wd),
                lab_load_days=_days(round2(l_load), round2(l_rem), lab_wd),
                members=members,
                selected_member=(
                    cmap.name(scope.selected_member) if scope.selected_member is not None else None
                ),
            )
        )

    # ADR 0024: weeks left in the 52-week planning year (the same basis as
    # the "remaining" capacity figures), not the scheduler's internal horizon.
    # P37-T04 (I19 rev.): the calendar week, as the remaining supply above;
    # before P37 it was the run's week, which agreed only while both were 42.
    remaining_weeks = clock.weeks_left_in_year
    return HubCapacitySummary(
        has_active_schedule_run=active_run is not None,
        schedule_run_version=active_run.version if active_run is not None else None,
        remaining_weeks=remaining_weeks,
        rows=rows,
        near_full_threshold_pct=dc.BOOKING_NEAR_FULL_PCT,
        full_threshold_pct=dc.BOOKING_FULL_PCT,
        areas=_area_rows(rows),
        totals=_totals(rows),
        lab_regions=_lab_region_rows(rows, chambers_by_region),
        priority_bucket_labels=dict(PRIORITY_BUCKET_LABELS),
    )


def _days(year_weeks: float, remaining_weeks: float, weekdays: float) -> YearRemaining:
    """P19-T03: served weeks → days on both bases (`to_days`, 2 dp)."""

    return YearRemaining(
        year=to_days(year_weeks, weekdays), remaining=to_days(remaining_weeks, weekdays)
    )


def _sum_pairs(pairs: list[YearRemaining]) -> YearRemaining:
    return YearRemaining(
        year=round2(sum(p.year for p in pairs)),
        remaining=round2(sum(p.remaining for p in pairs)),
    )


def _lab_region_rows(
    rows: list[HubCapacityRow],
    chambers_by_region: dict[LabRegion, list[CapacityChamberRow]],
) -> list[LabRegionCapacityRow]:
    """P19-T03 (§1): one row per distinct lab region of the served hub rows,
    copied from the region's first hub row, so it equals what the hub rows
    show (I17/I19). Ordered by region name: Greece, India, Romania."""

    first: dict[LabRegion, HubCapacityRow] = {}
    for row in rows:
        first.setdefault(row.lab_region, row)
    return [
        LabRegionCapacityRow(
            lab_region=region,
            weekdays_per_week=first[region].lab_weekdays_per_week,
            chamber_count=len(chambers_by_region.get(region, [])),
            capacity_weeks=YearRemaining(
                year=first[region].lab_capacity_year,
                remaining=first[region].lab_capacity_remaining,
            ),
            load_weeks=first[region].lab_load_weeks,
            load_remaining_weeks=first[region].lab_load_remaining_weeks,
            load_booked_weeks=first[region].lab_load_booked_weeks,
            capacity_days=first[region].lab_capacity_days,
            load_days=first[region].lab_load_days,
        )
        for region in sorted(first, key=lambda r: r.value)
    ]


def _totals(rows: list[HubCapacityRow]) -> CapacityTotals:
    """P13-T11 addendum: the total over the served hub rows (I9/I19).

    Design: Σ over every hub row. Lab: Σ over ONE row per distinct lab
    region (the region figure is repeated on each hub of the region). Inputs
    are the rows' served 2 dp figures, as in `_area_rows`.
    """

    region_rows: dict[LabRegion, HubCapacityRow] = {}
    for row in rows:
        region_rows.setdefault(row.lab_region, row)
    regions = sorted(region_rows, key=lambda r: r.value)
    lab_rows = [region_rows[r] for r in regions]

    d_load = sum(r.design_load_weeks for r in rows)
    d_load_rem = sum(r.design_load_remaining_weeks for r in rows)
    d_booked = sum(r.design_load_booked_weeks for r in rows)
    d_year = round2(sum(r.design_capacity_year for r in rows))
    d_rem = round2(sum(r.design_capacity_remaining for r in rows))
    l_load = round2(sum(r.lab_load_weeks for r in lab_rows))
    l_load_rem = round2(sum(r.lab_load_remaining_weeks for r in lab_rows))
    l_booked = round2(sum(r.lab_load_booked_weeks for r in lab_rows))
    l_year = round2(sum(r.lab_capacity_year for r in lab_rows))
    l_rem = round2(sum(r.lab_capacity_remaining for r in lab_rows))
    d_split: dict[str, float] = {
        b: sum(getattr(r.design_load_by_priority, b) for r in rows) for b in PRIORITY_BUCKETS
    }
    l_split: dict[str, float] = {
        b: sum(getattr(r.lab_load_by_priority, b) for r in lab_rows) for b in PRIORITY_BUCKETS
    }
    # I19 rev.: year = full-year demand / yearly capacity; remaining =
    # remaining demand / remaining capacity.
    d_book_y, d_book_r = booking(d_load, d_year), booking(d_load_rem, d_rem)
    l_book_y, l_book_r = booking(l_load, l_year), booking(l_load_rem, l_rem)
    return CapacityTotals(
        hubs=[r.hub for r in rows],
        lab_regions=regions,
        design_load_weeks=d_load,
        design_load_remaining_weeks=d_load_rem,
        design_load_booked_weeks=d_booked,
        design_capacity_year=d_year,
        design_capacity_remaining=d_rem,
        design_booked_pct_year=d_book_y[0],
        design_booked_pct_remaining=d_book_r[0],
        design_booking_status_year=d_book_y[1],
        design_booking_status_remaining=d_book_r[1],
        design_load_by_priority=PriorityLoadSplit(**split_to_total(d_split, d_load)),
        lab_load_weeks=l_load,
        lab_load_remaining_weeks=l_load_rem,
        lab_load_booked_weeks=l_booked,
        lab_capacity_year=l_year,
        lab_capacity_remaining=l_rem,
        lab_booked_pct_year=l_book_y[0],
        lab_booked_pct_remaining=l_book_r[0],
        lab_booking_status_year=l_book_y[1],
        lab_booking_status_remaining=l_book_r[1],
        lab_load_by_priority=PriorityLoadSplit(**split_to_total(l_split, l_load)),
        design_capacity_days=_sum_pairs([r.capacity_days for r in rows]),
        design_load_days=_sum_pairs([r.load_days for r in rows]),
        lab_capacity_days=_sum_pairs([r.lab_capacity_days for r in lab_rows]),
        lab_load_days=_sum_pairs([r.lab_load_days for r in lab_rows]),
    )


def _pct(value: float | None) -> float | None:
    return None if value is None else round2(value)


def _area_rows(rows: list[HubCapacityRow]) -> list[CapacityArea]:
    """ADR 0016 §3: roll the in-scope hub rows up into Europe and India.

    Design figures are summed over the area's hub rows. Lab figures are
    region-level and repeated on every hub row of the region, so they are
    taken from ONE row per region and summed over distinct regions. Every
    input is the row's served (2 dp) figure, so an area equals the sum of
    what the client sees on the hub rows. Areas are ordered Europe, then
    India; an area with no in-scope hub is omitted.
    """

    by_area: dict[str, list[HubCapacityRow]] = defaultdict(list)
    for row in rows:
        by_area[row.area].append(row)

    areas: list[CapacityArea] = []
    for area in dc.AREA_ORDER:
        hub_rows = by_area.get(area)
        if not hub_rows:
            continue
        region_rows: dict[LabRegion, HubCapacityRow] = {}
        for row in hub_rows:
            region_rows.setdefault(row.lab_region, row)
        regions = sorted(region_rows, key=lambda r: r.value)
        d_load = sum(r.design_load_weeks for r in hub_rows)
        d_load_rem = sum(r.design_load_remaining_weeks for r in hub_rows)
        d_booked = sum(r.design_load_booked_weeks for r in hub_rows)
        d_year = round2(sum(r.design_capacity_year for r in hub_rows))
        d_rem = round2(sum(r.design_capacity_remaining for r in hub_rows))
        l_load = round2(sum(region_rows[r].lab_load_weeks for r in regions))
        l_load_rem = round2(sum(region_rows[r].lab_load_remaining_weeks for r in regions))
        l_booked = round2(sum(region_rows[r].lab_load_booked_weeks for r in regions))
        l_year = round2(sum(region_rows[r].lab_capacity_year for r in regions))
        l_rem = round2(sum(region_rows[r].lab_capacity_remaining for r in regions))
        d_book_y, d_book_r = booking(d_load, d_year), booking(d_load_rem, d_rem)
        l_book_y, l_book_r = booking(l_load, l_year), booking(l_load_rem, l_rem)
        areas.append(
            CapacityArea(
                area=hub_rows[0].area,
                hubs=[r.hub for r in hub_rows],
                lab_regions=regions,
                design_load_weeks=d_load,
                design_load_remaining_weeks=d_load_rem,
                design_load_booked_weeks=d_booked,
                design_capacity_year=d_year,
                design_capacity_remaining=d_rem,
                lab_load_weeks=l_load,
                lab_load_remaining_weeks=l_load_rem,
                lab_load_booked_weeks=l_booked,
                lab_capacity_year=l_year,
                lab_capacity_remaining=l_rem,
                design_booked_pct_year=d_book_y[0],
                design_booked_pct_remaining=d_book_r[0],
                lab_booked_pct_year=l_book_y[0],
                lab_booked_pct_remaining=l_book_r[0],
                design_booking_status_year=d_book_y[1],
                design_booking_status_remaining=d_book_r[1],
                lab_booking_status_year=l_book_y[1],
                lab_booking_status_remaining=l_book_r[1],
            )
        )
    return areas


@router.get("/class-breakdown", response_model=ClassBreakdown)
async def class_breakdown(
    hub_id: HubIdListQuery = None,
    region: RegionListQuery = None,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(_read),
) -> ClassBreakdown:
    """A+/A/B/C deliverable (not left-out) vs. left-out counts, from the
    active ScheduleRun's outcomes.

    P13-F06: only projects whose live status is schedulable
    (`SCHEDULABLE_STATUSES`) are counted at all, so Commercialized, On Hold,
    Cancelled and Draft projects are in neither column, nor in the priority
    splits, `by_hub` or `total_count`.
    """

    # P33-T07 (ADR 0047 §4): one row per category of the table, in rank order.
    category_codes = (await load_catalog(db)).codes
    active_run = await _active_run(db)
    if active_run is None:
        empty_rows = [
            ClassBreakdownRow(
                category=c,
                deliverable_count=0,
                left_out_count=0,
                total_count=0,
                queued_count=0,
                not_scheduled_priority_count=0,
                deliverable_by_priority=PriorityCountSplit(**count_split({})),
                left_out_by_priority=PriorityCountSplit(**count_split({})),
                by_hub=[],
            )
            for c in category_codes
        ]
        return ClassBreakdown(
            has_active_schedule_run=False,
            schedule_run_version=None,
            rows=empty_rows,
            priority_bucket_labels=dict(PRIORITY_BUCKET_LABELS),
        )

    stmt = (
        select(
            Project.category,
            ScheduleRunProjectOutcome.left_out,
            Project.priority,
            Hub.name,
            ScheduleRunProjectOutcome.counts_toward_year,
            ScheduleRunProjectOutcome.not_scheduled_priority,
        )
        .join(Project, ScheduleRunProjectOutcome.project_id == Project.id)
        .join(Hub, Project.hub_id == Hub.id)
        .where(ScheduleRunProjectOutcome.schedule_run_id == active_run.id)
        .where(Project.category.is_not(None))
        .where(Project.status.in_(SCHEDULABLE_STATUSES))
    )
    hub_filter = narrowed_hub_filter(current_user, Project.hub_id, hub_id, region)
    if hub_filter is not None:
        stmt = stmt.where(hub_filter)
    result = (await db.execute(stmt)).all()

    deliverable: dict[str, int] = defaultdict(int)
    left_out: dict[str, int] = defaultdict(int)
    # P13 (contract §6): the same counts per priority bucket and per hub.
    deliverable_prio: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    left_out_prio: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    by_hub: dict[str, dict[HubName, list[int]]] = defaultdict(
        lambda: defaultdict(lambda: [0, 0])
    )
    queued: dict[str, int] = defaultdict(int)
    not_scheduled: dict[str, int] = defaultdict(int)
    for category, is_left_out, priority, hub_name, counts, nsp in result:
        if category is None:  # excluded by the query; narrows the type
            continue
        bucket = priority_bucket(priority)
        # P42 (R42-6, I53): deliverable / left out hold counting rows only.
        if nsp:
            not_scheduled[category] += 1
        elif not counts:
            queued[category] += 1
        elif is_left_out:
            left_out[category] += 1
            left_out_prio[category][bucket] += 1
            by_hub[category][hub_name][1] += 1
        else:
            deliverable[category] += 1
            deliverable_prio[category][bucket] += 1
            by_hub[category][hub_name][0] += 1

    rows = [
        ClassBreakdownRow(
            category=cat,
            deliverable_count=deliverable.get(cat, 0),
            left_out_count=left_out.get(cat, 0),
            total_count=deliverable.get(cat, 0) + left_out.get(cat, 0),
            queued_count=queued.get(cat, 0),
            not_scheduled_priority_count=not_scheduled.get(cat, 0),
            deliverable_by_priority=PriorityCountSplit(**count_split(deliverable_prio[cat])),
            left_out_by_priority=PriorityCountSplit(**count_split(left_out_prio[cat])),
            by_hub=[
                ClassBreakdownHubRow(hub=name, deliverable=counts[0], left_out=counts[1])
                for name, counts in sorted(by_hub[cat].items(), key=lambda kv: kv[0].value)
            ],
        )
        for cat in category_codes
    ]
    return ClassBreakdown(
        has_active_schedule_run=True,
        schedule_run_version=active_run.version,
        rows=rows,
        priority_bucket_labels=dict(PRIORITY_BUCKET_LABELS),
    )


@router.get("/utilization-matrix", response_model=UtilizationMatrix)
async def utilization_matrix(
    hub_id: HubIdListQuery = None,
    region: RegionListQuery = None,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(_read),
) -> UtilizationMatrix:
    """Engineer × week and chamber × week matrices, from the active
    ScheduleRun's step snapshot. See `schemas.capacity.EngineerWeekLoad`/
    `ChamberWeekLoad` for the sparse response shape.
    """

    active_run = await _active_run(db)
    if active_run is None:
        return UtilizationMatrix(
            has_active_schedule_run=False, schedule_run_version=None, engineers=[], chambers=[]
        )

    eng_stmt = select(Engineer).options(selectinload(Engineer.hub))
    # ADR 0042: engineers sit on capacity hubs, so a member-hub filter (OEM-HCK)
    # lists its capacity hub's engineers. The RBAC scope is unchanged.
    cmap = await load_capacity_hub_map(db)
    eng_hub_filter = engineer_hub_filter(current_user, cmap, hub_id, region)
    if eng_hub_filter is not None:
        eng_stmt = eng_stmt.where(eng_hub_filter)
    engineers = (await db.execute(eng_stmt)).scalars().all()

    chamber_stmt = select(Chamber)
    # ADR 0020 §4 / ADR 0025: a hub narrows the chambers to its own lab
    # region, a country to that region (the week counts stay region-wide:
    # chambers are shared across a region). Out of scope → no chambers.
    regions = await narrowed_lab_regions(db, current_user, hub_id, region)
    if regions is not None:
        chamber_stmt = chamber_stmt.where(Chamber.lab_region.in_(regions))
    chambers = (await db.execute(chamber_stmt)).scalars().all()

    eng_steps = (
        await db.execute(
            select(ScheduleRunProjectStep).where(
                ScheduleRunProjectStep.schedule_run_id == active_run.id,
                # ADR 0074 (R65-8): a row whose start week has no leader may
                # still book its segments' leaders; ADR 0075 (R66-8): a team
                # row books every member.
                or_(
                    ScheduleRunProjectStep.assigned_engineer_id.is_not(None),
                    ScheduleRunProjectStep.leader_segments.is_not(None),
                    ScheduleRunProjectStep.leader_team.is_not(None),
                ),
                # ADR 0072 (I68): never on a passed row; explicit all the same.
                ScheduleRunProjectStep.passed.is_(False),
            )
        )
    ).scalars().all()
    chamber_steps = (
        await db.execute(
            select(ScheduleRunProjectStep).where(
                ScheduleRunProjectStep.schedule_run_id == active_run.id,
                ScheduleRunProjectStep.assigned_chamber_id.is_not(None),
                # ADR 0072 (I68): never on a passed row; explicit all the same.
                ScheduleRunProjectStep.passed.is_(False),
            )
        )
    ).scalars().all()

    busy_weeks_by_engineer: dict[uuid.UUID | None, set[int]] = defaultdict(set)
    for step in eng_steps:
        # ADR 0074 (R65-8): each segment's weeks for its own leader; ADR 0075
        # (R66-8): every team member for the whole span.
        for eid, weeks in row_weeks_by_engineer(step).items():
            busy_weeks_by_engineer[eid].update(weeks)

    week_counts_by_chamber: dict[uuid.UUID | None, dict[int, int]] = defaultdict(
        lambda: defaultdict(int)
    )
    for step in chamber_steps:
        # ADR 0071 R62-0 / I64: a chamber is occupied in the row's held
        # weeks only (the last `h`; every week when NULL).
        for week in run_row_held_weeks(step.start_week, step.end_week, step.lab_hold_weeks):
            week_counts_by_chamber[step.assigned_chamber_id][week] += 1

    # P3-T09 (security remediation, finding #1 / OQ#8 dependency): `name` is
    # deliberately NOT included — see `schemas.capacity.EngineerWeekLoad`'s
    # docstring. Only `engineer_id`/`hub`/`busy_weeks` are served pending DPO
    # sign-off on `docs/OPEN_QUESTIONS.md` #8.
    engineer_rows = [
        EngineerWeekLoad(
            engineer_id=e.id,
            hub=e.hub.name,
            busy_weeks=sorted(busy_weeks_by_engineer.get(e.id, set())),
        )
        for e in engineers
    ]
    chamber_rows = [
        ChamberWeekLoad(
            chamber_id=c.id,
            code=c.code,
            lab_region=c.lab_region.value,
            max_concurrent=c.max_concurrent,
            week_counts=dict(sorted(week_counts_by_chamber.get(c.id, {}).items())),
        )
        for c in chambers
    ]

    return UtilizationMatrix(
        has_active_schedule_run=True,
        schedule_run_version=active_run.version,
        engineers=engineer_rows,
        chambers=chamber_rows,
    )


@router.get("/engineer-utilization", response_model=EngineerUtilizationResponse)
async def engineer_utilization(
    hub_id: HubIdListQuery = None,
    region: RegionListQuery = None,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(_read),
    clock: PlanClock = Depends(get_plan_clock),
) -> EngineerUtilizationResponse:
    """Engineers x Weeks utilization (ADR 0028, P4-T08).

    Booked = the active run's non-skipped design-kind step durations (effort
    weeks) on the assigned engineer; the same basis as the hub design load and
    `GET /planning/resource-load`, so `total_booked` is Σ `duration_weeks`
    and the hub's engineers' totals sum to it (I6). ADR 0032: a design row
    spans `ceil(duration / fte)` elapsed weeks, so each row's effort is spread
    evenly over its stored `[start_week, end_week]`
    (`duration_weeks / (end − start + 1)` per week); an In Progress / Blocked
    row puts its remaining effort on the booked tail and the done effort
    before it (`services.run_step_effort`). A 0.5 FTE leader therefore reads
    about 0.5 booked weeks per week against a weekly capacity of
    `wwpe × 0.5 / 52`. Capacity per week =
    `working_weeks_per_engineer * fte / 52` (ADR 0008). Hub scope is ANDed
    with the `hub_id` / `region` filters; an Engineer-role caller gets only
    their own row. Every read writes `capacity.engineer_utilization.read`
    (caller, filters, row count; never the figures).
    """

    active_run = await _active_run(db)
    eng_stmt = select(Engineer).options(selectinload(Engineer.hub)).order_by(Engineer.name)
    # ADR 0042: a member-hub filter (OEM-HCK) lists its capacity hub's
    # engineers; the RBAC scope on `Engineer.hub_id` is unchanged.
    cmap = await load_capacity_hub_map(db)
    hub_filter = engineer_hub_filter(current_user, cmap, hub_id, region)
    if hub_filter is not None:
        eng_stmt = eng_stmt.where(hub_filter)
    # ADR 0028 amendment (2026-10-19, P15 gate): any caller holding the
    # Engineer role sees only their own heatmap row, even with a role that can
    # read Capacity (GDPR, OQ #8). Deliberately NOT `is_engineer_self_scoped`,
    # which since the 2026-10-21 multi-role fix is False when a hub-scoped
    # role is also held (that helper scopes project rows, ADR 0012 MAX).
    if RoleName.ENGINEER in current_user.roles:
        eng_stmt = eng_stmt.where(Engineer.user_id == current_user.user_id)
    engineers = (await db.execute(eng_stmt)).scalars().all()

    booked: dict[uuid.UUID, dict[int, float]] = defaultdict(lambda: defaultdict(float))
    totals: dict[uuid.UUID, float] = defaultdict(float)
    if active_run is not None and engineers:
        kinds = await step_kinds_for_run(db, active_run)
        steps = (
            await db.execute(
                select(ScheduleRunProjectStep).where(
                    ScheduleRunProjectStep.schedule_run_id == active_run.id,
                    # ADR 0074 / 0075 (R66-8): or a segment leader / team member.
                    books_engineer_filter([e.id for e in engineers]),
                    ScheduleRunProjectStep.skipped.is_(False),
                    ScheduleRunProjectStep.passed.is_(False),
                )
            )
        ).scalars().all()
        design_steps = [
            s for s in steps if kinds.get(s.step_template_id) == WorkflowStepKind.DESIGN
        ]
        # R66-8 / R65-8: each engineer's share of each row, week by week
        # (`engineer_effort_for_rows`); a single row is all its assignee's.
        effort = await engineer_effort_for_rows(db, active_run, design_steps)
        for step in design_steps:
            for eid, weekly in effort.get(step.id, {}).items():
                cells = booked[eid]
                for week, value in weekly.items():
                    cells[week] += value
                if not step.leader_segments and not step.leader_team and not step.helpers:
                    # Unchanged single-leader total (the row's effort).
                    totals[eid] += step.duration_weeks
                else:
                    totals[eid] += sum(weekly.values())

    calendar_by_hub = {
        c.hub_id: c for c in (await db.execute(select(HubWorkCalendar))).scalars().all()
    }
    def _pct(booked_weeks: float, capacity_weeks: float) -> float:
        if capacity_weeks > 0:
            return round2(booked_weeks / capacity_weeks * 100)
        return 100.0 if booked_weeks > 0 else 0.0

    # P53 (R53-6): the plan-year window of the run (of the clock without
    # one); 1..52 for every 2026 run.
    window_year = year_of(active_run.current_week if active_run is not None else clock.week)
    first_week, last_week = year_start(window_year), year_end(window_year)
    # R53-9 (I63, OQ #8): the leader tail, served only here, beside the
    # engineer utilisation this caller may already see.
    tails = (
        (await run_leader_tails(db, active_run))[0]
        if active_run is not None and active_run.rules_epoch is not None and engineers
        else {}
    )
    rows: list[EngineerUtilizationRow] = []
    for e in engineers:
        cal = calendar_figures(calendar_by_hub.get(e.hub_id), clock.week)
        weekly_cap = cal.working_weeks_per_engineer * float(e.fte) / PLAN_YEAR_WEEKS
        mine = booked.get(e.id, {})
        weeks = [
            EngineerWeekUtilization(
                week=w,
                booked=round2(mine.get(w, 0.0)),
                capacity=round2(weekly_cap),
                utilization_pct=_pct(mine.get(w, 0.0), weekly_cap),
            )
            for w in range(first_week, last_week + 1)
        ]
        year_cap = weekly_cap * PLAN_YEAR_WEEKS
        tail = tails.get(e.id)
        # Σ effort (`duration_weeks`), exact; the cells are its weekly spread.
        total_booked = float(totals.get(e.id, 0))
        rows.append(
            EngineerUtilizationRow(
                id=e.id,
                name=e.name,
                hub=e.hub.name,
                role=", ".join(e.allowed_categories),
                counts_in_capacity=e.counts_in_capacity,
                total_booked=total_booked,
                total_capacity=round2(year_cap),
                utilization_pct=_pct(total_booked, year_cap),
                weeks=weeks,
                leader_tail_week=tail.leader_tail_week if tail is not None else None,
                leader_overloaded=tail.overloaded if tail is not None else False,
                far_finish_count=tail.far_finish_projects if tail is not None else 0,
            )
        )

    # Coalesce: one audit row per user per filter set per minute (a burst of reloads
    # must not grow the append-only table without bound).
    # ADR 0051: a list filter is recorded as its sorted, comma-joined values
    # (one value = the pre-ADR-0051 text), so the coalescing match is exact.
    hub_values = hub_id_list(hub_id)
    region_values = region_list(region)
    hub_text = ",".join(sorted(str(h) for h in hub_values)) or None
    region_text = ",".join(sorted(r.value for r in region_values)) or None
    recent = (
        await db.execute(
            select(AuditLogEntry.id)
            .where(
                AuditLogEntry.actor_user_id == current_user.user_id,
                AuditLogEntry.action == "capacity.engineer_utilization.read",
                AuditLogEntry.occurred_at >= datetime.now(UTC) - timedelta(minutes=1),
                AuditLogEntry.after_state["hub_id"].astext.is_not_distinct_from(hub_text),
                AuditLogEntry.after_state["region"].astext.is_not_distinct_from(region_text),
            )
            .limit(1)
        )
    ).first()
    if recent is None:
        # P30-R02 (S30-L2): the audit row's `hub_id` is a FK to `hubs`; an
        # unknown filter id would fail it (500). The filter is still recorded
        # in `after_state`; the column only names a hub that exists. The
        # response is unchanged (empty rows, like every other filter).
        # With several hubs requested the column names none (the filter is in
        # `after_state`); it is a single FK.
        audit_hub_id = (
            (
                await db.execute(select(Hub.id).where(Hub.id == hub_values[0]))
            ).scalar_one_or_none()
            if len(hub_values) == 1
            else None
        )
        db.add(
            AuditLogEntry(
                actor_user_id=current_user.user_id,
                action="capacity.engineer_utilization.read",
                entity_type="EngineerUtilization",
                entity_id="engineer-utilization",
                hub_id=audit_hub_id,
                before_state=None,
                after_state={
                    "hub_id": hub_text,
                    "region": region_text,
                    "row_count": len(rows),
                },
            )
        )
    await db.commit()
    return EngineerUtilizationResponse(
        week_range=(first_week, last_week),
        # P37-T04 (API_CONTRACT_P37 §2): the "now" column is the calendar
        # week; the booked cells are the active run's, at `run_week`.
        current_week=clock.week,
        run_week=active_run.current_week if active_run is not None else None,
        engineers=rows,
    )
