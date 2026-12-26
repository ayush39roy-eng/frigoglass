"""Read models for the Global RPD Dashboard surface
(`docs/PROJECT_AND_STACK.md` §2). Every field that concerns a *scheduling
outcome* (within-year, spillover, left-out) is sourced from the active
`ScheduleRun`'s snapshot tables — never independently calculated — per
Invariant I9. See `api/routers/dashboard.py` for the query that enforces
this.
"""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel

from models.enums import (
    HubName,
    LabRegion,
    ProjectPriority,
    ProjectStatus,
    ProjectType,
)
from schemas.category import CategoryCodeOut
from schemas.delivery import (
    DeliveryByYearOut,
    DeliveryUnavailable,
    LeftOutReason,
    TailWarningsOut,
)
from schemas.project_leaders import LeaderRef


class PipelineTotals(BaseModel):
    """`Spillover + Newly registered + Unregistered date = Total projects`
    (ADR 0030, `docs/API_CONTRACT_P17.md`).

    Portfolio *composition* by registration, not the schedule-outcome
    `SPILLOVER` flag (see `CompletingWithinYear`). Scope: EVERY project in the
    caller's scope and filter, Commercialized included (P17; before P17 it
    was excluded).

    * `spillover_count`   - `carry_over` is true.
    * `new_count`         - `carry_over` is false AND `reg_year` is not null.
    * `unregistered_count` - `carry_over` is false AND `reg_year` is null.

    The three are mutually exclusive and `total_count` is their sum. Each
    `*_share_pct` is count / `total_count` x 100, 2 dp, computed here (I19);
    0.0 when `total_count` is 0.
    """

    spillover_count: int
    new_count: int
    unregistered_count: int
    total_count: int
    spillover_share_pct: float
    new_share_pct: float
    unregistered_share_pct: float


class StatusOverview(BaseModel):
    """Counts for the four schedulable statuses named in
    `docs/PROJECT_AND_STACK.md` §2 ("In Buyoff / Under Industrialization / In
    Development / In Queue"). `Draft`/`Commercialized`/`On Hold` counts are
    included too (as `other_counts`) so the total is reconcilable, but are not
    part of the four named "status overview cards."
    """

    in_buyoff: int
    under_industrialization: int
    in_development: int
    in_queue: int
    other_counts: dict[str, int]
    # P17-T03 (ADR 0030, docs/API_CONTRACT_P17.md): five-card status overview.
    # Project STATUS `On Hold` (ADR 0017) is distinct from the stage-level
    # "On Hold" (stored `Blocked`) outcome; this field is the project status.
    commercialized_count: int
    on_hold_count: int
    total_count: int
    in_development_share_pct: float
    under_industrialization_share_pct: float
    in_queue_share_pct: float
    commercialized_share_pct: float
    on_hold_share_pct: float
    other_statuses_count: int
    other_statuses_counts: dict[str, int]
    other_statuses_share_pct: float


class HubTypePipelineRow(BaseModel):
    hub: HubName
    type: ProjectType | None
    count: int


class CompletingWithinYearRow(BaseModel):
    """One project's outcome from the active `ScheduleRun` snapshot
    (`models.schedule.ScheduleRunProjectOutcome` joined to `Project`).
    """

    project_id: uuid.UUID
    project_name: str
    hub: HubName
    category: CategoryCodeOut | None
    #: ADR 0067: the EFFECTIVE band (null for Commercialized / Cancelled).
    priority: ProjectPriority | None
    #: ADR 0067: false for a Commercialized / Cancelled project ("Not applicable").
    priority_applicable: bool = True
    #: P13-T10 (docs/API_CONTRACT_P13.md §5): the project's type; null when
    #: unmapped.
    type: ProjectType | None
    within_year: bool
    spillover: bool
    left_out: bool
    #: P9-F02: `ScheduleRunProjectOutcome.blocked` — a Blocked stage held the
    #: project at its frontier (DOMAIN_RULES.md "Gate remediation rulings"
    #: 5). Surfaced here so a row's `blocked_count` membership is visible on
    #: the row itself, not just in the aggregate.
    blocked: bool
    cat_not_allowed: bool
    last_step_end_week: int | None
    #: P17-R03: the project's status (wire value; non-sensitive).
    status: ProjectStatus
    #: P17-R03: true when status is In Queue AND no stage has progress
    #: (every stage "Not Started"). Server-computed; see API_CONTRACT_P17.
    not_started: bool
    # --- P42 (ADR 0056, docs/API_CONTRACT_P42.md): stored flags (R42-4) ---
    #: The stored outcome's `counts_toward_year` (false: queued P3 or P4/Q).
    counts_toward_year: bool
    #: The stored outcome's `not_scheduled_priority` (non-frozen P4/Q).
    not_scheduled_priority: bool
    #: R42-6 exclusive bucket of this row (the counts above partition by it);
    #: null for a status-excluded On Hold / Cancelled / Draft or data-error row.
    outcome: ScheduleOutcome | None
    #: R42-1 band label; null when the project has no band. ADR 0067:
    #: "Not applicable" for a Commercialized / Cancelled project.
    priority_label: str | None
    #: The stored `projected_end_week` (end + delay); null when unscheduled.
    projected_end_week: int | None
    # --- P53 (ADR 0063, docs/API_CONTRACT_P53.md §4.2) ----------------------
    #: The band in the run input; null on every pre-P53 row. ADR 0067: null
    #: for a Commercialized / Cancelled project (counted under Other).
    priority_at_run: str | None = None
    #: The delivery-table year this row is counted in (null when not listed
    #: by year).
    delivery_year: int | None = None
    #: R53-2: null when placed.
    left_out_reason: LeftOutReason | None = None
    #: R53-9: scheduled and finishing after Y0 + 1.
    far_finish: bool = False


class PriorityDeliveryBand(BaseModel):
    """P17-R03: one priority band's delivery figures, counted by the server
    over every project in scope/filter (not only those with an outcome row).
    `total == in_flight_total + not_started_total + delivered_total +
    other_total`; `within_year == in_flight_within_year +
    not_started_within_year + delivered_within_year`. Shares are 2 dp (I19),
    0.0 on a zero denominator.
    """

    priority: ProjectPriority
    #: P42 (R42-1): the band's label.
    priority_label: str
    total: int
    within_year: int
    in_flight_total: int
    in_flight_within_year: int
    not_started_total: int
    not_started_within_year: int
    delivered_total: int
    delivered_within_year: int
    other_total: int
    # --- P42 (R42-6, I53): projects of the band whose active-run outcome is
    # non-counting. A project with no outcome row counts (default true). ---
    #: Outcome `QUEUED` (counts_toward_year false, not P4-excluded).
    queued_total: int
    #: Outcome `NOT_SCHEDULED_PRIORITY`.
    not_scheduled_priority_total: int
    #: `total - queued_total - not_scheduled_priority_total`: the denominator
    #: of `within_year_share_pct`.
    counting_total: int
    #: P42: counting projects of `in_flight_total` / `not_started_total`, the
    #: denominators of the two shares below.
    in_flight_counting_total: int
    not_started_counting_total: int
    #: within_year / counting_total (P42: was / total)
    within_year_share_pct: float
    #: in_flight_within_year / in_flight_counting_total (P42: was / in_flight_total)
    in_flight_within_year_share_pct: float
    #: not_started_within_year / not_started_counting_total (P42: was / not_started_total)
    not_started_within_year_share_pct: float
    #: shares of `total`
    in_flight_share_pct: float
    not_started_share_pct: float
    delivered_share_pct: float
    other_share_pct: float


class DeliveryRegionRow(BaseModel):
    """Owner request 2026-11-16: one country's share of the four exclusive
    outcome buckets of `CompletingWithinYear`, counted from the SAME scoped,
    filtered outcome rows of the same active run, grouped by the project's
    hub's lab region (DOMAIN_RULES "Hubs and lab-region mapping": OEM-HCK and
    OEM-Seitek count under Greece). Counts only, like the top-level
    response; the client derives the delivery rate."""

    region: LabRegion
    within_year_count: int
    spillover_count: int
    left_out_count: int
    blocked_count: int
    #: P42 (R42-6): the two non-counting buckets, same rows.
    queued_count: int
    not_scheduled_priority_count: int


class CompletingWithinYear(BaseModel):
    """Response for `GET /dashboard/completing-within-year`.

    `has_active_schedule_run=False` (with empty `rows` and all counts 0) is a
    legitimate, non-error state — nothing has necessarily triggered a
    `ScheduleRun` yet (see `api/routers/schedule_runs.py`'s
    `POST /schedule-runs/greedy-recalc`). Callers must handle it, not assume a
    run always exists.
    """

    has_active_schedule_run: bool
    schedule_run_version: int | None
    within_year_count: int
    spillover_count: int
    left_out_count: int
    #: P9-F02 (DOMAIN_RULES "Health badge", ruling 5): a project whose
    #: outcome has `blocked=True` (a Blocked stage held it at its frontier)
    #: is counted here, exclusively — never also in `within_year_count`,
    #: `spillover_count` or `left_out_count`, even if one of those raw
    #: outcome flags happens to also be set on the same row. Same single
    #: source of truth as the other three counts (Invariant I9's spirit): no
    #: independent recomputation, just the mutually-exclusive bucket the
    #: Project Workspace health badge already gives Blocked priority over
    #: (ruling 5: "after Left Out, before the finish-week rules" for the
    #: badge; here Blocked wins outright so the four counts partition the
    #: schedulable, non-excluded portfolio without overlap).
    blocked_count: int
    # --- P42 (ADR 0056 R42-6, I53, docs/API_CONTRACT_P42.md) ---
    #: Bucket precedence NOT_SCHEDULED_PRIORITY > QUEUED > BLOCKED >
    #: WITHIN_YEAR > SPILLOVER > LEFT_OUT: the four counts above hold
    #: counting rows only. Σ of the six counts + `excluded_count` = len(rows).
    queued_count: int
    not_scheduled_priority_count: int
    #: Rows in none of the six buckets (status-excluded On Hold / Cancelled /
    #: Draft, or a data error).
    excluded_count: int
    #: within + spillover + left_out + blocked: the counting denominator.
    counting_outcome_count: int
    #: within_year_count / counting_outcome_count × 100, 2 dp; 0.0 on 0.
    within_year_share_pct: float
    rows: list[CompletingWithinYearRow]
    #: P17-R03: always the five bands P1, P2, P3, P4, Q in that order.
    priority_delivery: list[PriorityDeliveryBand]
    #: Owner request 2026-11-16: always Greece, India, Romania, in that order,
    #: zero rows included. For each bucket, Σ over `regions` == the top-level
    #: count above.
    regions: list[DeliveryRegionRow]
    # --- P53 (ADR 0063 R53-3 / R53-7 / R53-9, API_CONTRACT_P53 §4.2) --------
    #: Over exactly the rows above (scope + filters). Row 1 total ==
    #: `within_year_count` (I59). Null for a pre-P53 run or no active run.
    delivery_by_year: DeliveryByYearOut | None = None
    delivery_by_year_unavailable: DeliveryUnavailable | None = None
    rules_epoch: str | None = None
    #: "Computed under the earlier rules …" for a pre-P53 run, else null.
    rules_label: str | None = None
    #: Counts only (no engineer names, OQ #8); null for a pre-P53 run.
    tail_warnings: TailWarningsOut | None = None


#: The active run's per-project outcome bucket (P13 register column).
#: P42 (R42-6): gains `NOT_SCHEDULED_PRIORITY` and `QUEUED` (they take
#: precedence over the other four).
ScheduleOutcome = Literal[
    "WITHIN_YEAR", "SPILLOVER", "LEFT_OUT", "BLOCKED", "QUEUED", "NOT_SCHEDULED_PRIORITY"
]


#: P17-R09: the `type` filter of `GET /dashboard/projects`. A `ProjectType`
#: value, or `"Unmapped"` meaning `Project.type IS NULL` (the same sentinel as
#: the `/analytics` `by_type` bucket key). Anything else is rejected (422).
RegisterTypeFilter = ProjectType | Literal["Unmapped"]


class ProjectFilterRow(BaseModel):
    """One row of the "analytics breakdown with filters" endpoint — a light
    projection, not the full `ProjectRead` (Project Registration's job).
    """

    project_id: uuid.UUID
    project_name: str
    hub: HubName
    category: CategoryCodeOut | None
    status: ProjectStatus
    #: The STORED priority (kept for round-trips); see `priority_applicable`.
    priority: ProjectPriority | None
    #: ADR 0067: false for a Commercialized / Cancelled project; the UI shows
    #: "Not applicable" and the stored `priority` is not a band for it.
    priority_applicable: bool = True
    #: P12 (docs/API_CONTRACT_P12.md §5/§6): pinned as VIP (ADR 0022).
    is_vip: bool
    #: P68 (ADR 0077 R68-8 as ruled): schedules first ("Multi-resource"):
    #: the active run's outcome, else the engine's function on the live
    #: input.
    multi_resource: bool = False
    #: P12 (ADR 0021 §4), from `services.tracking.tracking_status_for`.
    tracking_status: Literal["live", "due", "overdue", "idle"]
    # --- P13 (ADR 0025, docs/API_CONTRACT_P13.md §3): register columns. All
    # additive. No financial field (TCOGS, gross margin, selling price,
    # customer name) is ever part of this projection.
    external_code: str | None
    type: ProjectType | None
    #: The hub's served lab region ("country").
    region: LabRegion
    #: OQ#8 (P3-T09 pattern, as on the Workspace): null unless the leader is
    #: the caller. `leader_engineer_id` is an id, not a name, and is served.
    leader_name: str | None
    leader_engineer_id: uuid.UUID | None
    #: P66 (ADR 0075 R66-1): the leader team, ordered, main leader first;
    #: `[]` = no leader (the register shows "Name +2" for a team of 3).
    leaders: list[LeaderRef]
    #: First workflow step that is neither Done nor skipped (the active run's
    #: skipped flag, else the ADR 0007 rule) — `services.project_cards`.
    current_step_code: str | None
    current_step_name: str | None
    #: The active run's projected finish week (`projected_end_week`); null
    #: with no active run or when the project is not scheduled in it.
    end_week: int | None
    #: The active run's exclusive outcome bucket, same precedence as
    #: `/dashboard/completing-within-year` (P42: NOT_SCHEDULED_PRIORITY >
    #: QUEUED > BLOCKED > ...); null if none.
    outcome: ScheduleOutcome | None
    #: P42 (R42-1): the band's label; null with no band. ADR 0067:
    #: "Not applicable" for a Commercialized / Cancelled project.
    priority_label: str | None
    #: P42 (R42-4): the active run's stored flags; null with no outcome row.
    counts_toward_year: bool | None
    not_scheduled_priority: bool | None
    reg_year: int | None
    carry_over: bool
    #: ADR 0035: the client workbook's charter fields, as written (null when
    #: the workbook leaves them blank). Not financial.
    plant: str | None
    requesting_department: str | None
    product_type: str | None
    #: 1-based rank by weighted score (descending, then name) within the
    #: filtered set; null when the project has no score.
    priority_rank: int | None
    # --- P35 (D35-1, D35-3): the Projects register's editable columns. Not
    # financial. Written through `PATCH /projects/{id}`.
    actual_start_week: int | None
    actual_end_week: int | None
    #: ADR 0041: the project's own effort figures (man-weeks, 2 dp); null =
    #: none, the calculated value applies.
    design_effort_weeks: float | None
    lab_effort_weeks: float | None
    #: Σ of the kind's step effective durations as if the project had no
    #: effort figure of its own (template / table value, certification rule
    #: for lab, the scheduler's skip predicate): what "reset" returns to.
    #: Whole weeks; `services.workspace.row_calculated_weeks`.
    design_weeks_calculated: int
    lab_weeks_calculated: int
    # --- P35-T08b (OQ #84 assumption, display warning only; never a scheduler
    # input): the status the current step implies, `services.expected_status`.
    #: Null for On Hold / Cancelled / In Buyoff / Draft; Commercialized when
    #: no step is current.
    expected_status: ProjectStatus | None
    #: True iff `expected_status` is set and differs from `status`.
    status_mismatch: bool
    # --- P54 (ADR 0064 R1): read-only, the same values as `ProjectRead` -----
    #: Position in the FULL priority band (dense 1..n, all hubs), equal to the
    #: Priority board card's `band_rank`; null when not a band member. Not the
    #: score-order `priority_rank`. Changed only via the ADR 0050 endpoints.
    band_rank: int | None
    #: Ranked projects in that band (the full band's `n`, all hubs); null
    #: exactly when `band_rank` is null. One grouped count per request.
    band_size: int | None
    #: P60 (ADR 0068): position among the same hub's projects of the band (by
    #: `band_rank`) and that count; null exactly when `band_rank` is null.
    #: Not hub-scoped (the same values as `ProjectRead`).
    hub_rank: int | None = None
    hub_band_size: int | None = None
    # --- P67 (ADR 0076): continuous rank numbers, derived, never stored -----
    #: The rank number running on across the bands P1, P2, P3,
    #: P4, Q (R67-2): `band_rank` + the ranked projects of every higher band
    #: (full band, every hub; never hub-scoped). Null exactly when
    #: `band_rank` is null.
    overall_rank: int | None = None
    #: The project's band's range in overall numbers (R67-4),
    #: e.g. 33 and 60 for "P2 ranks are 33–60"; null when unranked.
    overall_rank_first: int | None = None
    overall_rank_last: int | None = None
    #: The same within the project's hub (R67-3): `hub_rank` + the
    #: same hub's ranked projects of every higher band; null when unranked.
    hub_overall_rank: int | None = None
    #: The hub's range in its band in hub overall numbers (R67-4).
    hub_overall_rank_first: int | None = None
    hub_overall_rank_last: int | None = None


class ProjectFilterResult(BaseModel):
    total_count: int
    rows: list[ProjectFilterRow]


class NamedId(BaseModel):
    """A leader option for the register's filter. `name` is null unless the
    engineer is the caller (OQ#8, P3-T09 pattern)."""

    id: uuid.UUID
    name: str | None


class StepFacet(BaseModel):
    code: str
    name: str


class ProjectFacets(BaseModel):
    """`GET /dashboard/projects/facets` (P13 §3): only values present in the
    caller's scoped, filtered set."""

    leaders: list[NamedId]
    steps: list[StepFacet]


class RegionSummaryRow(BaseModel):
    """One country of `GET /dashboard/region-summary` (ADR 0025 §4).

    `total_count`, `spillover_count`, `newly_registered_count` and
    `unregistered_count` use the `PipelineTotals` basis (every project,
    ADR 0030), so the chips under the pipeline cards reconcile with them. `status_counts` uses
    the `StatusOverview` basis (every status, Commercialized included), so
    the chips under each status card reconcile with it. Every share is
    computed here, 2 dp; a zero denominator gives 0.0.
    """

    region: LabRegion
    total_count: int
    #: `total_count` / the portfolio `total_count` × 100.
    share_pct: float
    spillover_count: int
    newly_registered_count: int
    #: P17: carry_over false AND reg_year null.
    unregistered_count: int
    #: P17: each count / the portfolio's matching `PipelineTotals` count x 100
    #: (so the regions' shares of one card sum to ~100); 0.0 on a zero
    #: denominator.
    spillover_share_pct: float
    newly_registered_share_pct: float
    unregistered_share_pct: float
    #: Every `ProjectStatus` wire value, 0 if none.
    status_counts: dict[str, int]
    #: Per status: this region's count / that status's count across the
    #: filtered portfolio × 100.
    status_share_pct: dict[str, float]


class RegionSummary(BaseModel):
    #: Equals `PipelineTotals.total_count` for the same filter.
    total_count: int
    #: Always Greece, India, Romania, in that order, zero rows included.
    regions: list[RegionSummaryRow]


# --- P13-T10: Dashboard analytics (docs/API_CONTRACT_P13.md §5) ---------------


class AnalyticsBucket(BaseModel):
    """One slice of a composition chart. `key` is the type / category / hub
    / registration-year value as a string, or the sentinel `"Unmapped"`
    (null type or category) / `"Unknown"` (null `reg_year`)."""

    key: str
    count: int
    #: `count` / the filtered pipeline total × 100, 2 dp; 0.0 when the total
    #: is 0. Computed here, never in the browser (I19).
    share_pct: float


class CompletingHubTypeRow(BaseModel):
    """ "Completing within year: Hub × Type" — one (hub, type) cell present in
    the filtered pipeline."""

    hub: HubName
    #: Null when the project's type is unmapped.
    type: ProjectType | None
    pipeline_count: int
    #: Projects of this cell whose active-run bucket is `WITHIN_YEAR` (the
    #: `/completing-within-year` exclusive bucket: Blocked wins).
    completing_count: int
    #: P42 (I53): `pipeline_count` minus the cell's projects whose active-run
    #: outcome is QUEUED or NOT_SCHEDULED_PRIORITY.
    counting_count: int
    #: `completing_count` / `counting_count` × 100, 2 dp; 0.0 when 0
    #: (P42: was / `pipeline_count`).
    completing_pct: float


class CompletingByTypeRow(BaseModel):
    """Pipeline vs completing, per type (`key` as in `AnalyticsBucket`)."""

    key: str
    pipeline_count: int
    completing_count: int
    #: P42 (I53): as `CompletingHubTypeRow.counting_count`.
    counting_count: int
    #: completing_count / counting_count.
    completing_pct: float


class CompletingByHubRow(BaseModel):
    """The cross-tab's per-hub Total column: the sum of that hub's
    `completing_hub_type` cells, same basis."""

    key: HubName
    pipeline_count: int
    completing_count: int
    #: P42 (I53): as `CompletingHubTypeRow.counting_count`.
    counting_count: int
    #: `completing_count` / `counting_count` × 100, 2 dp (P42: was / pipeline).
    completing_pct: float


class DashboardAnalytics(BaseModel):
    """`GET /dashboard/analytics`.

    **Basis**: the `PipelineTotals` basis — every project (ADR 0030;
    Commercialized included since P17) — in the caller's scope, ANDed with `hub_id` / `region`.
    Each list's counts therefore sum to `PipelineTotals.total_count` for the
    same filter.

    **Completing** is the active run's exclusive `WITHIN_YEAR` bucket (as on
    `/completing-within-year`), counted inside the same basis. Without an
    active run both `completing_*` lists are empty and
    `has_active_schedule_run` is false.
    """

    #: Every `ProjectType` in enum order (zeros included), then `"Unmapped"`
    #: if any project has no type.
    by_type: list[AnalyticsBucket]
    #: Every category in rank order (the `categories` table) (zeros included), then
    #: `"Unmapped"` if any project has no category.
    by_category: list[AnalyticsBucket]
    #: Every hub in the caller's scope and filter, by name (zeros included).
    by_hub: list[AnalyticsBucket]
    #: Registration years ascending, then `"Unknown"` if any are null.
    by_reg_year: list[AnalyticsBucket]
    #: (hub, type) cells with `pipeline_count > 0`; hub name, then type enum
    #: order, unmapped last.
    completing_hub_type: list[CompletingHubTypeRow]
    #: Same keys and order as `by_type`.
    completing_by_type: list[CompletingByTypeRow]
    #: Hubs with `pipeline_count > 0`, in `by_hub` order; each row sums that
    #: hub's `completing_hub_type` cells. Empty without an active run.
    completing_by_hub: list[CompletingByHubRow]
    has_active_schedule_run: bool
