"""Domain constants shared verbatim from ``docs/DOMAIN_RULES.md``.

This module is the single source of truth for magic numbers referenced by both the
data model (this package) and `scheduling/` (algorithm-engineer's pure functions)
and the API/service layer. It contains **data only** — no scheduling logic, no DB
access, no I/O — so it is safe for `scheduling/` to import without violating its
"pure function, no DB/network access" constraint (P2-T01).

Every value here must trace back to `docs/DOMAIN_RULES.md`. If DOMAIN_RULES.md
changes, update this module in the same change and record why in `docs/MEMORY.md`.

**Revised 2026-09-27 (P9-T01, ADR 0007/0009):** the prototype-era
`CATEGORY_MULTIPLIERS` / `duration_weeks()` are gone — durations come from the
per-(workflow, category, step) lead-time table (`LEAD_TIME_SEED`, seeded into the
`workflow_lead_times` table and editable on Workflow Settings). The template seed
now carries both workflows (PDD and OEM), the client's step codes/names, the
three-way `kind` (design | lab | elapsed) and the seeded strict-chain
`predecessor_ids`.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

# --- Workflows (docs/DOMAIN_RULES.md "Workflow templates — two workflows") ---

#: (workflow_id, name)
WORKFLOW_SEED: Final[tuple[tuple[str, str], ...]] = (
    ("PDD", "Product Development & Design (non-OEM hubs)"),
    ("OEM", "OEM workflow (OEM-HCK, OEM-Seitek)"),
)

# (workflow_id, step_id, code, name, kind, sequence_order, predecessor_ids)
#
# `predecessor_ids` is the seeded strict chain (ADR 0009): `[]` for the first
# step of each workflow, `[previous step]` for every other. Super Admin may edit
# it on Workflow Settings; this tuple is only the seed.
WORKFLOW_STEP_TEMPLATE_SEED: Final[
    tuple[tuple[str, str, str, str, str, int, tuple[str, ...]], ...]
] = (
    # --- PDD workflow — every non-OEM hub -----------------------------------
    ("PDD", "PDD-A", "MKTG_BRF", "Marketing Brief", "design", 1, ()),
    ("PDD", "PDD-B", "FEAS_STD", "Feasibility Study (Conceptual Design)", "design", 2, ("PDD-A",)),
    ("PDD", "PDD-C", "BUS_CASE", "Business Case Approval", "elapsed", 3, ("PDD-B",)),
    (
        "PDD",
        "PDD-D",
        "TECH_BRIEF",
        "Final Technical Brief & Project Kick-off",
        "design",
        4,
        ("PDD-C",),
    ),
    ("PDD", "PDD-E", "DESIGN", "Design Detailing", "design", 5, ("PDD-D",)),
    ("PDD", "PDD-F", "POC", "Proof of Concept", "lab", 6, ("PDD-E",)),
    ("PDD", "PDD-G", "CAPEX", "Online CAPEX Approval", "elapsed", 7, ("PDD-F",)),
    ("PDD", "PDD-H", "CERT", "Certification Testing & Compliance", "lab", 8, ("PDD-G",)),
    ("PDD", "PDD-I", "TF_1", "TF-1", "design", 9, ("PDD-H",)),
    ("PDD", "PDD-J", "PROD_PR", "Pre-Production (Pr. Pr)", "design", 10, ("PDD-I",)),
    ("PDD", "PDD-K", "TF_2", "TF-2", "design", 11, ("PDD-J",)),
    ("PDD", "PDD-L", "PILOT", "Pilot", "elapsed", 12, ("PDD-K",)),
    ("PDD", "PDD-M", "TF_3", "TF-3", "design", 13, ("PDD-L",)),
    ("PDD", "PDD-N", "COMM", "Commercialization", "elapsed", 14, ("PDD-M",)),
    # --- OEM workflow — hubs OEM-HCK, OEM-Seitek -----------------------------
    ("OEM", "OEM-A", "COMM_BRF", "Commercial Brief", "design", 1, ()),
    (
        "OEM",
        "OEM-B",
        "TECH_BRIEF",
        "Final Technical Brief & Project Kick-off",
        "design",
        2,
        ("OEM-A",),
    ),
    ("OEM", "OEM-C", "BUS_CASE", "Business Case Approval", "elapsed", 3, ("OEM-B",)),
    ("OEM", "OEM-D", "DESIGN", "Design Detailing", "design", 4, ("OEM-C",)),
    ("OEM", "OEM-E", "POC", "Proof of Concept", "lab", 5, ("OEM-D",)),
    ("OEM", "OEM-F", "CAPEX", "Online CAPEX Approval", "elapsed", 6, ("OEM-E",)),
    ("OEM", "OEM-G", "TST_ANAL", "Test Results Analysis", "design", 7, ("OEM-F",)),
    ("OEM", "OEM-H", "CERT", "Certification Testing & Compliance", "lab", 8, ("OEM-G",)),
    ("OEM", "OEM-I", "TF_1", "TF-1", "design", 9, ("OEM-H",)),
    ("OEM", "OEM-J", "PROD_PR", "Pre-Production (Pr. Pr)", "design", 10, ("OEM-I",)),
    ("OEM", "OEM-K", "TF_2", "TF-2", "design", 11, ("OEM-J",)),
    ("OEM", "OEM-L", "PILOT", "Pilot", "elapsed", 12, ("OEM-K",)),
    ("OEM", "OEM-M", "TF_3", "TF-3", "design", 13, ("OEM-L",)),
    ("OEM", "OEM-N", "COMM", "Commercialization", "elapsed", 14, ("OEM-M",)),
)

#: The seeded steps of each workflow (A–N). Since ADR 0073 a workflow may
#: have more (a Super Admin adds O–Z, R64-2); this stays 14 because the
#: Excel plan import / import format keep their 14 step columns (R64-11).
STEPS_PER_WORKFLOW: Final[int] = 14

# --- Added workflow steps (docs/DOMAIN_RULES.md "Added workflow steps", ADR 0073) ---

#: Every letter a step id may carry (R64-2): A–N seeded, O–Z added.
STEP_ID_LETTERS: Final[str] = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
#: The seeded letters (A–N); any later letter is an added step.
SEEDED_STEP_LETTERS: Final[str] = STEP_ID_LETTERS[:STEPS_PER_WORKFLOW]
#: A workflow has 14..26 steps; `sequence_order` is 1..26 (R64-2).
MAX_STEPS_PER_WORKFLOW: Final[int] = len(STEP_ID_LETTERS)
#: Every step-id pattern (R64-2: `[A-Z]`; ADR 0078 R69-2 as ruled: a
#: project-only step `PS-<n>`).
STEP_ID_PATTERN: Final[str] = r"^((PDD|OEM)-[A-Z]|PS-[1-9][0-9]{0,6})$"


def step_letter_of(step_id: str) -> str | None:
    """The letter of a `{workflow}-{letter}` step id, else None."""

    head, sep, letter = step_id.rpartition("-")
    if not sep or not head or len(letter) != 1 or letter not in STEP_ID_LETTERS:
        return None
    return letter


def is_project_step_id(step_id: str) -> bool:
    """ADR 0078 (R69-2 as ruled): a project-only step id, `PS-<n>` (n >= 1, no
    leading zero, at most 7 digits). Same rule as
    `scheduling.project_steps.is_project_step_id`."""

    head, sep, digits = step_id.partition("-")
    return (
        head == "PS"
        and bool(sep)
        and 1 <= len(digits) <= 7
        and digits.isascii()
        and digits.isdigit()
        and digits[0] != "0"
    )


def is_added_step_id(step_id: str) -> bool:
    """ADR 0073: a step a Super Admin added (letter O–Z). It is outside the
    R2 effort split (R64-6 / R64-8): its split weight is 0 and immutable, so
    a typed effort figure never zeroes or resizes it; its length is the
    project's own copy (`plan_weeks`).

    ADR 0078 (R69-2 / R69-5 as ruled, F10): a project-only step (`PS-<n>`) is
    outside the effort split too, so this is True for it; every caller that
    keeps added steps out of the split keeps PS steps out as well."""

    if is_project_step_id(step_id):
        return True
    letter = step_letter_of(step_id)
    return letter is not None and letter not in SEEDED_STEP_LETTERS


# --- Lead times (docs/DOMAIN_RULES.md "Lead times", ADR 0007) ---------------
#
# Transcribed verbatim from the DOMAIN_RULES.md table (itself from the client
# workbook's `Final RPD` sheet, docs/CLIENT_FORMULAS.md §1). Row order is the
# table's row order; column order is step A..N. A `0` means the step is skipped
# for that category (no calendar time, no capacity — never floored to 1).
_LEAD_TIME_ROWS: Final[tuple[tuple[str, str, tuple[int, ...]], ...]] = (
    ("PDD", "A+", (1, 8, 4, 1, 6, 6, 2, 6, 2, 1, 2, 3, 1, 1)),
    ("PDD", "A", (1, 4, 4, 1, 6, 4, 2, 6, 2, 1, 2, 3, 1, 1)),
    ("PDD", "B", (1, 0, 0, 1, 4, 0, 0, 6, 0, 1, 2, 1, 1, 1)),
    ("PDD", "C", (1, 0, 0, 1, 2, 0, 0, 1, 0, 1, 1, 0, 0, 1)),
    ("OEM", "A-OEM", (1, 1, 1, 2, 2, 2, 4, 6, 0, 1, 0, 0, 0, 1)),
    ("OEM", "B-OEM", (1, 1, 1, 0, 0, 2, 2, 6, 0, 1, 0, 0, 0, 0)),
    ("OEM", "C-OEM", (0, 0, 0, 0, 0, 0, 2, 2, 0, 0, 0, 0, 0, 0)),
)

_STEP_LETTERS: Final[str] = SEEDED_STEP_LETTERS

#: (workflow_id, category, step_id, weeks) — 7 rows × 14 steps = 98 tuples.
LEAD_TIME_SEED: Final[tuple[tuple[str, str, str, int], ...]] = tuple(
    (workflow_id, category, f"{workflow_id}-{letter}", weeks)
    for workflow_id, category, row in _LEAD_TIME_ROWS
    for letter, weeks in zip(_STEP_LETTERS, row, strict=True)
)

#: The Σ column of the DOMAIN_RULES.md lead-time table, kept here so a seed /
#: settings-load can self-check against the contract.
LEAD_TIME_ROW_TOTALS: Final[Mapping[tuple[str, str], int]] = {
    ("PDD", "A+"): 44,
    ("PDD", "A"): 38,
    ("PDD", "B"): 18,
    ("PDD", "C"): 8,
    ("OEM", "A-OEM"): 21,
    ("OEM", "B-OEM"): 14,
    ("OEM", "C-OEM"): 4,
}

assert len(LEAD_TIME_SEED) == 98, "LEAD_TIME_SEED must be 7 categories × 14 steps"
for _wf, _cat, _row in _LEAD_TIME_ROWS:
    assert sum(_row) == LEAD_TIME_ROW_TOTALS[(_wf, _cat)], (
        f"lead-time row {_wf}/{_cat} does not sum to the DOMAIN_RULES.md Σ column"
    )

# --- Hubs and lab-region mapping ---

HUB_LAB_REGION: Final[Mapping[str, str]] = {
    "R&D-Greece": "Greece",
    "R&D-India": "India",
    "PD-India": "India",
    "PD-Romania": "Romania",
    # 2026-10-13 (client correction, migration p13a_oem_lab_region): OEM work
    # is run from Greece, so both OEM hubs use the Greece chambers and count
    # in the Europe area. They were "India" before.
    "OEM-HCK": "Greece",
    "OEM-Seitek": "Greece",
}

OEM_HUBS: Final[frozenset[str]] = frozenset({"OEM-HCK", "OEM-Seitek"})

#: ADR 0042 (2026-10-22, P29): hub -> its *capacity hub*. OEM-HCK and
#: OEM-Seitek are capacity children of R&D-Greece: Greece's engineers, work
#: calendar and supply serve all three, and Greece's load is the sum of its
#: own and the OEM projects. Every hub not listed is its own capacity hub
#: (`hubs.capacity_hub_id` null). The OEM hubs stay hubs for registration,
#: plant, filters, RBAC scoping, the Hub × Type table and the country filter.
HUB_CAPACITY_HUB: Final[Mapping[str, str]] = {
    "OEM-HCK": "R&D-Greece",
    "OEM-Seitek": "R&D-Greece",
}


def capacity_hub_name(hub: str) -> str:
    """The capacity hub of `hub` (itself when it has no parent, ADR 0042)."""

    return HUB_CAPACITY_HUB.get(hub, hub)


#: Which workflow a hub's projects follow (docs/DOMAIN_RULES.md: "A project's
#: workflow is a function of its hub (`Hub.is_oem`)").
WORKFLOW_ID_FOR_OEM_HUB: Final[str] = "OEM"
WORKFLOW_ID_FOR_NON_OEM_HUB: Final[str] = "PDD"

# --- Categories ---

#: The seeded categories of each workflow (seed default only since P33-T07;
#: the live rule reads `categories.workflow_id`).
OEM_CATEGORIES: Final[frozenset[str]] = frozenset({"A-OEM", "B-OEM", "C-OEM"})
NON_OEM_CATEGORIES: Final[frozenset[str]] = frozenset({"A+", "A", "B", "C"})

# --- Horizon constants ---

#: P37-T04 (ADR 0052): there is no current-week constant. "Today's" plan week
#: is `services.plan_clock.now().week` (ISO week of today in Europe/Athens, or
#: the `RPD_CURRENT_WEEK` pin), read per request / per run row, never at
#: import. A stored run carries its own `ScheduleRun.current_week`.
WITHIN_YEAR_WEEK: Final[int] = 52
#: The scheduler's internal search limit (tells spillover from LEFT_OUT).
#: No surface displays a week past WITHIN_YEAR_WEEK (ADR 0024).
HORIZON_WEEKS: Final[int] = 78

# --- Scheduling order (docs/DOMAIN_RULES.md "Scheduling order") ---

PRIORITY_ORDER: Final[tuple[str, ...]] = ("P1", "P2", "P3", "P4", "Q")

# Ordinal codes exactly as given in DOMAIN_RULES.md's status table. Only these
# four statuses participate in scheduling order; "Commercialized", "On Hold",
# "Cancelled" (2026-09-27) and "Draft" (a Project Registration hard-gate state
# not itself present in DOMAIN_RULES.md — see docs/MEMORY.md P1-T01 entry) are
# excluded from scheduling entirely.
SCHEDULABLE_STATUS_ORDER: Final[Mapping[str, int]] = {
    "In Buyoff": 0,
    "Under Industrialization": 1,
    "In Development": 2,
    "In Queue": 3,
}

# --- Priority band meaning (docs/DOMAIN_RULES.md "Priority band meaning",
#     ADR 0056 as ruled at P42-T01, R42-1..R42-4) ---

#: R42-1: the display label of each band. Score bands and the P1 capacity
#: fill are unchanged. Q is displayed as "Q" on surfaces; this is its label.
PRIORITY_LABELS: Final[Mapping[str, str]] = {
    "P1": "Must do this year",
    "P2": "Good to have this year",
    "P3": "In queue",
    "P4": "Miscellaneous",
    "Q": "Unprioritised",
}

#: R42-3: a non-frozen project in one of these bands, in a schedulable
#: status, is never scheduled (outcome `not_scheduled_priority`). A frozen
#: one books its locked capacity (R42-2). VIP does not override this.
NOT_SCHEDULED_PRIORITIES: Final[frozenset[str]] = frozenset({"P4", "Q"})

#: R42-4: the status of a P3 project that is "queued" (spare capacity only,
#: never counted toward the year).
QUEUED_STATUS: Final[str] = "In Queue"


def counts_toward_year(priority: str | None, status: str) -> bool:
    """R42-4, exact definition (frozen does not change it)::

        counts_toward_year(p) = NOT ( p.status ∈ SCHEDULABLE_STATUS_ORDER
                                      AND ( p.priority ∈ {P4, Q}
                                            OR (p.priority = P3 AND p.status = "In Queue") ) )

    A status-excluded project (Commercialized / On Hold / Cancelled / Draft)
    is True. Pure; the scheduler evaluates it on the run input and stores
    the result on the outcome row; no surface re-derives it from the live
    project (R42-4, I50)."""

    if status not in SCHEDULABLE_STATUS_ORDER:
        return True
    if priority in NOT_SCHEDULED_PRIORITIES:
        return False
    return not (priority == "P3" and status == QUEUED_STATUS)


#: P33-T07 (ADR 0047 §4): the SEED DEFAULT only — the seven codes, in rank
#: order 1..7, that migration `p33a_categories` seeds into the `categories`
#: table. Live readers use the table (`services.categories`); sort key 5 is
#: the table's rank (`ScheduleInput.categories`). Seed scripts and pure tests
#: use this tuple.
CATEGORY_ORDER: Final[tuple[str, ...]] = ("A+", "A", "B", "C", "A-OEM", "B-OEM", "C-OEM")

# --- Booking rules ---

#: ADR 0007: one platform-week per project-week (the prototype's 0.5 is retired).
LAB_STEP_CONSUMPTION_PER_PROJECT_WEEK: Final[float] = 1.0

# --- Capacity supply (docs/DOMAIN_RULES.md "Capacity supply", ADR 0008) ---

#: (hub_name, weekdays_per_week, national_holiday_days, medical_leave_days,
#:  casual_leave_days, annual_leave_days) — docs/CLIENT_FORMULAS.md §2.1.
#: One row per CAPACITY hub (ADR 0042, 2026-10-22). The two OEM hubs are not
#: in the workbook. P9-T01 seeded them with India's calendar (they were then
#: in the India lab region); 2026-10-13 moved their lab region to Greece and
#: left the calendar untouched; ADR 0042 retires their calendar rows
#: altogether: an OEM hub is a capacity child of R&D-Greece, so Greece's
#: calendar applies to its design work (migration `p29a_capacity_hubs`
#: deletes the two rows). A member hub never has a calendar of its own.
HUB_WORK_CALENDAR_SEED: Final[tuple[tuple[str, int, int, int, int, int], ...]] = (
    ("R&D-Greece", 5, 12, 0, 0, 25),
    ("R&D-India", 6, 13, 7, 7, 20),
    ("PD-India", 6, 13, 7, 7, 20),
    ("PD-Romania", 5, 13, 7, 0, 20),
)

assert all(h not in HUB_CAPACITY_HUB for h, *_r in HUB_WORK_CALENDAR_SEED), (
    "a capacity member hub (ADR 0042) carries no work calendar of its own"
)
assert all(h in HUB_LAB_REGION for h in HUB_CAPACITY_HUB), "unknown hub in HUB_CAPACITY_HUB"
assert all(
    HUB_CAPACITY_HUB[h] not in HUB_CAPACITY_HUB and HUB_CAPACITY_HUB[h] != h
    for h in HUB_CAPACITY_HUB
), "a capacity hub has no capacity hub of its own (ADR 0042)"

WEEKS_IN_YEAR: Final[int] = 52

# --- Booked % and areas (docs/DOMAIN_RULES.md "Booked % and areas", ADR 0016) ---

#: `booked_pct = load / capacity × 100`. Reporting thresholds only; they never
#: gate booking. Configurability is docs/OPEN_QUESTIONS.md #25.
BOOKING_NEAR_FULL_PCT: Final[int] = 85
BOOKING_FULL_PCT: Final[int] = 100

#: Area of each lab region. OEM hubs fall under Europe through their lab
#: region, Greece (2026-10-13 client correction; was India, OQ #26).
LAB_REGION_AREA: Final[Mapping[str, str]] = {
    "Greece": "Europe",
    "Romania": "Europe",
    "India": "India",
}

#: Areas in the order the Capacity surface serves them.
AREA_ORDER: Final[tuple[str, ...]] = ("Europe", "India")

# --- Prioritization scoring ---
# ADR 0037 (P26-T01): the dimensions, pillars and weights are NOT constants any
# more. They live in the `scoring_dimensions` / `rubric_versions` tables
# (editable by Admin / Super Admin); TOTAL_WEIGHT = Σ ACTIVE weights is derived
# from them on every read (`services.priority_scoring.Rubric`). The initial
# 13 are seed data in `seed/initial_scoring_rubric.py` and frozen in migration
# `p26a_scoring_rubric_tables`. Only the score range and the bands stay here.

# ADR 0033 (owner ruling 2026-10-21): a dimension may be scored 0 ("does not
# apply"), which earns 0 points. Supersedes the 1..5 range of ADR 0029.
DIMENSION_SCORE_MIN: Final[int] = 0
DIMENSION_SCORE_MAX: Final[int] = 5
# The seed's derived-dims search starts every dimension at 1 (its pre-ADR-0033
# behaviour), so seeded scores are unchanged by ADR 0033.
SEED_DIMENSION_SCORE_FLOOR: Final[int] = 1

# Band thresholds on normalised_pct = round(Σ points / TOTAL_WEIGHT * 100),
# points = score / 5 * weight (ADR 0029; TOTAL_WEIGHT from the rubric, ADR 0037).
PRIORITY_BAND_THRESHOLDS: Final[tuple[tuple[int, str], ...]] = (
    (70, "P1"),
    (55, "P2"),
    (40, "P3"),
    (0, "P4"),
)

# ADR 0038 (P27): Registration "project nature" tag -> rubric dimension KEY
# (stable, ADR 0037; never the label, so a rename does not break it). The
# pre-filled score is DIMENSION_SCORE_MAX. Order = canonical tag order.
SCORING_TAG_DIMENSION_KEY: Final[Mapping[str, str]] = {
    "new_customer": "new_customer",
    "strategic_project": "strategic_project",
    "new_options": "new_options",
    "regulatory_compliance": "regulatory_compliance",
    "new_models": "new_models",
    "improvement": "quality_improvements",
}
#: Display labels of `ProjectType` (the one backend source). ADR 0038
#: amendment (2026-10-22): `RC` reads "Regulatory / Business Compliance" and
#: is the client workbook's `BC` ("Business Continuity") type
#: (`seed/extract_client_2026.TYPE_MAP`, migration `p29b_bc_type_regulatory`).
PROJECT_TYPE_LABELS: Final[Mapping[str, str]] = {
    "NM": "New Model",
    "CO": "Cost Optimization",
    "RC": "Regulatory / Business Compliance",
    "NO": "New Option",
    "IMP": "Improvement",
    # ADR 0041 §4: the client's own type list (`Lists & Explanations` col J).
    "AC": "Alternative Component",
    "SER": "Service",
}

# ADR 0038 §6: the backfill / seed rule from `Project.type`. Every other type
# (and a null type) gets no tag. New Customer / Strategic Project have no source.
PROJECT_TYPE_SCORING_TAG: Final[Mapping[str, str]] = {
    "NM": "new_models",
    "NO": "new_options",
    "RC": "regulatory_compliance",
    "IMP": "improvement",
}

HARD_GATE_REASONS: Final[tuple[str, ...]] = (
    "Regulatory deadline within 6 months",
    "Customer certification at risk (Coke/Pepsi)",
    "Active safety non-compliance",
)

# --- Currency ---
# Rates are configurable at runtime (CurrencyRate table, backend/models/currency.py)
# per DOMAIN_RULES.md — these are only the documented v1 seed values, not hardcoded
# runtime constants.
CURRENCY_RATE_SEED: Final[Mapping[str, float | None]] = {
    "EUR": 1.0,
    "USD": 1.08,
    "INR": 97.0,
    # P21-T01: no rate is invented. `None` = "not configured" until a Super
    # Admin sets one (`PUT /currency-rates/{code}`).
    "EGP": None,
    "ZAR": None,
    "IDR": None,
}

#: Display names served by `GET /currency-rates` (static metadata, not rates).
CURRENCY_NAMES: Final[Mapping[str, str]] = {
    "EUR": "Euro",
    "USD": "US dollar",
    "INR": "Indian rupee",
    "EGP": "Egyptian pound",
    "ZAR": "South African rand",
    "IDR": "Indonesian rupiah",
}

# --- Outcome flags (docs/DOMAIN_RULES.md booking rules / invariants) ---
SCHEDULE_OUTCOME_FLAGS: Final[tuple[str, ...]] = (
    "ENG_CONFLICT",
    "OVERLAP",
    "LEFT_OUT",
    "CAT_NOT_ALLOWED",
    "SPILLOVER",
)

# --- Chamber seed (docs/CLIENT_FORMULAS.md §2.2, ADR 0008) --------------------
#
# (code, lab_region, platforms, efficiency, maintenance_weeks, breakdown_weeks,
#  calibration_weeks, allowed_stages). `max_concurrent` is seeded equal to
# `platforms` (ADR 0007). Codes keep the prototype-era `<REGION>-CH<n>` form
# and are mapped onto the workbook's per-region CH-1..CH-n rows (the mapping
# is recorded in docs/MEMORY.md P9-T01). `allowed_stages` carries only lab-kind
# step IDs: PDD-F/PDD-H, plus OEM-E/OEM-H on the Greece chambers, because the
# Greece region serves the two OEM hubs. That changed with the 2026-10-13 client
# correction; before it the India chambers carried them. India CH-4 is "only
# for industrialization / reliability — non-calibrated" in the workbook, so it
# books no POC/CERT step but still contributes its efficient lab weeks to
# supply, exactly as the workbook does. ADR 0035: efficiency, platforms and
# downtime are the workbook's and are seeded untouched (ADR 0024's tuning is
# retired). ADR 0041 §4 (P30-T02, decision (e) of
# docs/DATA_RECONCILIATION_2026.md): `allowed_stages` follow the client's own
# test-type mapping: "ALL test" -> {PDD-F, PDD-H}; "POC & Industrialization"
# -> {PDD-F}; "POC & Certification" -> {PDD-F, PDD-H, OEM-E, OEM-H} (Greece
# serves the OEM hubs); Romania (unspecified) -> {PDD-F, PDD-H}. India CH-4
# follows the client mapping "POC & Industrialization" (OQ #71). Migration
# `p30a` applies the same change to an upgraded database.
CHAMBER_SEED: Final[
    tuple[tuple[str, str, int, float, float, float, float, tuple[str, ...]], ...]
] = (
    ("IN-CH1", "India", 1, 0.7, 2, 1, 1, ("PDD-F",)),
    ("IN-CH2", "India", 4, 0.6, 2, 11, 1, ("PDD-F", "PDD-H")),
    ("IN-CH3", "India", 2, 0.6, 2, 7, 1, ("PDD-F", "PDD-H")),
    ("IN-CH4", "India", 1, 0.5, 2, 2, 1, ("PDD-F",)),
    ("GR-CH1", "Greece", 1, 0.7, 2, 8, 1, ("PDD-F", "PDD-H", "OEM-E", "OEM-H")),
    ("GR-CH2", "Greece", 2, 0.6, 2, 8, 1, ("PDD-F", "PDD-H", "OEM-E", "OEM-H")),
    ("RO-CH1", "Romania", 1, 0.7, 2, 3, 1, ("PDD-F", "PDD-H")),
    ("RO-CH2", "Romania", 4, 0.6, 2, 3, 1, ("PDD-F", "PDD-H")),
    ("RO-CH3", "Romania", 2, 0.6, 2, 3, 1, ("PDD-F", "PDD-H")),
    ("RO-CH4", "Romania", 1, 0.7, 2, 4, 1, ("PDD-F", "PDD-H")),
)

# --- Project charter vocabularies (ADR 0035) ----------------------------------
#
# The client workbook's controlled lists (`Lists & Explanations`, formula
# workbook): Plant (column C), Requesting Department (column D) and Product
# Type (column Q). `projects.plant`, `projects.requesting_department` and
# `projects.product_type` store the workbook value as written; these lists
# are reference vocabularies, not a write constraint. The 2026 pipeline uses
# one department outside the list, "Development" (docs/OPEN_QUESTIONS.md).
PLANT_OPTIONS: Final[tuple[str, ...]] = (
    "IND",
    "INN",
    "Multiplant",
    "ROM",
    "SAF",
    "OEM-HCK",
    "OEM-Seitek",
    "Egypt",
    "OEM-VEELINE",
    "OEM-NEW STAR",
)
REQUESTING_DEPARTMENT_OPTIONS: Final[tuple[str, ...]] = (
    "PD",
    "Marketing/Sales",
    "Quality",
    "Service",
    "Central Procurement Group",
    "Central Supply Chain",
    "Local Supply Chain",
    "Central R&PD",
    "Local R&PD",
    "Central Quality",
    "Local Quality",
    "CR&PD & CPG",
)
PRODUCT_TYPE_OPTIONS: Final[tuple[str, ...]] = ("ICM", "HA", "VF", "CF", "Other")
#: Column width of the three charter fields above.
PROJECT_LABEL_MAX_LENGTH: Final[int] = 100
