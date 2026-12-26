"""Step helpers and multi-resource priority (ADR 0077 as ruled at P68-T02;
DOMAIN_RULES "Step helpers and multi-resource priority", R68-1 ... R68-12, I73).

An Admin may put extra engineers ("helpers") on one design step of a project
for a number of days (`StepHelperInput.help_days`, weeks are stored x 5). A
helper speeds the step up; a project with a leader team of 2+ or a usable
helper is `multi_resource` and schedules first, like a VIP (key 2).

Everything here is pure and deterministic, and uses exact rational arithmetic
(`fractions.Fraction`; an FTE is its `Numeric(3, 2)` decimal, `exact_fte`).

- **Usable helper** (R68-4 as ruled): in the run input with a finite FTE > 0,
  not a booked leader member of the project (`helper_is_leader` otherwise),
  no open-ended inactive range (R38-1) starting at or before the step's
  earliest start, and effective days `n_i > 0` (`effective_help_days`: the
  full `help_days` on a Not Started step; on an In Progress / Blocked tail the
  days already passed since `max(actual_start_week, added_week)` are used up,
  `helper_used_up`). An unusable helper is listed in the row's
  `helper_warnings` and contributes nothing.
- **Span** (R68-5): the smallest `D >= 1` with
  `F*D + sum_i h_i*min(D, n_i/5) >= d` (`helper_span`); `ceil(d/F)` with no
  usable helper, so ADR 0032 / R66-5 are unchanged.
- **Booking** (R68-6 / R68-7): helper `i` is booked whole weeks
  `from .. from + B_i - 1`, `B_i = ceil(min(D, n_i/5)) <= D`
  (`helper_weeks_booked`). A searched step waits for its helpers; an In
  Progress tail never moves and accepts its helpers in helper order
  (`greedy._accept_tail_helpers`).
- **Effort** (R68-9 as ruled, F1 fixed): capacities `c_L = F*D`,
  `c_i = h_i*min(D, n_i/5)`, `C = c_L + sum c_i >= d`; helper `i` takes
  `d*c_i/C` (stored to 6 dp, `helper_efforts`), the leader side the rest,
  so every share is >= 0, the row total is `d` and no week exceeds an FTE.
  `row_engineer_weeks` is the ONE per-engineer, per-week split of a run row
  that the I1 check and every backend reader use.
- **multi_resource** (R68-8 as ruled): `multi_resource` (one function) and
  key 2 `schedules_first = is_vip or multi_resource or keep_first`.
- **What-if / plan import** (R68-10 as ruled): `strip_teams_and_helpers`
  sets `keep_first` from the unstripped input, then strips teams and helpers.

A project with no team and no helper takes none of these paths (I73(g)).
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from fractions import Fraction
from typing import TYPE_CHECKING, Any

from scheduling.leaders import LeaderTeam, exact_fte
from scheduling.types import (
    EngineerInput,
    ProjectInput,
    ScheduleInput,
    StepHelperBooking,
    StepHelperInput,
    StepHelperWarning,
)

if TYPE_CHECKING:
    from scheduling.workflow import ProjectPlan, Workflow

#: R68-1: at most this many helpers per step.
MAX_HELPERS_PER_STEP = 8
#: R68-1: the domain of `StepHelperInput.help_days` (a typed week is x 5).
HELP_DAYS_MIN = 1
HELP_DAYS_MAX = 520
#: Working days per week (R68-4: `n/5` weeks).
DAYS_PER_WEEK = 5

#: The helper is not in the input, has FTE <= 0 (or not finite), or has an
#: open-ended inactive range from the step's earliest start (R68-4).
HELPER_UNUSABLE = "helper_unusable"
#: The helper is a booked leader member of the project (R68-2 defence in depth).
HELPER_IS_LEADER = "helper_is_leader"
#: An In Progress / Blocked tail: every help day has already passed (R68-4).
HELPER_USED_UP = "helper_used_up"
#: An In Progress / Blocked tail: the helper is not free and supplying in its
#: weeks from the fixed tail start (R68-7), so the tail goes without them.
HELPER_BUSY = "helper_busy"
#: A frozen or pinned step with work: helpers are ignored (R68-7).
HELPER_IGNORED_FIXED = "helper_ignored_fixed"
HELPER_WARNING_CODES: tuple[str, ...] = (
    HELPER_UNUSABLE,
    HELPER_IS_LEADER,
    HELPER_USED_UP,
    HELPER_BUSY,
    HELPER_IGNORED_FIXED,
)

#: R68-9: helper efforts are stored to this many decimal places.
EFFORT_DECIMALS = 6

_IN_PROGRESS = "In Progress"
_BLOCKED = "Blocked"


# --- Input -----------------------------------------------------------------------


def sorted_helpers(helpers: Iterable[StepHelperInput]) -> tuple[StepHelperInput, ...]:
    """The helper order (R68-1): by `(step_id, engineer_id)`, then the values,
    so even malformed duplicates order deterministically (I8)."""

    return tuple(
        sorted(
            helpers,
            key=lambda h: (
                str(h.step_id),
                str(h.engineer_id),
                repr(h.help_days),
                repr(h.added_week),
            ),
        )
    )


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def validate_step_helpers(project: ProjectInput, workflow: Workflow) -> None:
    """R68-1 / R68-2 shape, as engine input validation (`ValueError`, never a
    silent default): every helper names a `design` step of the project's
    workflow (`workflow` is the project's own, project-only steps included)
    and a non-empty engineer id; `help_days` is an int in 1..520 and
    `added_week` an int >= 1; one row per (step, engineer); at most 8 per
    step. Activity, FTE and leader membership are run-time facts, never an
    error (R68-4: warnings)."""

    helpers = project.step_helpers
    if not helpers:
        return
    pid = project.project_id
    if not isinstance(helpers, tuple):
        raise ValueError(f"project {pid!r}: step_helpers must be a tuple")
    seen: set[tuple[str, str]] = set()
    per_step: dict[str, int] = {}
    for h in sorted_helpers(helpers):
        where = f"project {pid!r}: step_helpers for step {h.step_id!r}, engineer {h.engineer_id!r}"
        if not isinstance(h, StepHelperInput):
            raise ValueError(f"project {pid!r}: step_helpers holds {type(h).__name__}")
        step = workflow.steps_by_id.get(h.step_id)
        if step is None:
            raise ValueError(f"{where}: not a step of the project")
        if step.kind != "design":
            raise ValueError(f"{where}: a helper may only be on a design step (kind {step.kind!r})")
        if not isinstance(h.engineer_id, str) or not h.engineer_id:
            raise ValueError(f"{where}: engineer_id is not an engineer id")
        if not _is_int(h.help_days) or not HELP_DAYS_MIN <= h.help_days <= HELP_DAYS_MAX:
            raise ValueError(
                f"{where}: help_days={h.help_days!r} is outside {HELP_DAYS_MIN}..{HELP_DAYS_MAX}"
            )
        if not _is_int(h.added_week) or h.added_week < 1:
            raise ValueError(f"{where}: added_week={h.added_week!r} is not a week")
        key = (h.step_id, h.engineer_id)
        if key in seen:
            raise ValueError(f"{where}: appears more than once")
        seen.add(key)
        per_step[h.step_id] = per_step.get(h.step_id, 0) + 1
        if per_step[h.step_id] > MAX_HELPERS_PER_STEP:
            raise ValueError(
                f"project {pid!r}: step {h.step_id!r} has more than {MAX_HELPERS_PER_STEP} helpers"
            )


# --- R68-4: usable helpers ---------------------------------------------------------


def effective_help_days(
    helper: StepHelperInput, *, status: str, actual_start_week: int | None, current_week: int
) -> int:
    """`n_i` (R68-4 as ruled): `help_days` on a Not Started step; on an In
    Progress / Blocked step `max(0, help_days - 5*max(0, cw - max(actual_start,
    added_week)))` (days that have passed since the help could start are used
    up; OQ #132 default (a): counted from `added_week`)."""

    if status not in (_IN_PROGRESS, _BLOCKED):
        return helper.help_days
    began = (
        helper.added_week
        if actual_start_week is None
        else max(actual_start_week, helper.added_week)
    )
    return max(0, helper.help_days - DAYS_PER_WEEK * max(0, current_week - began))


def open_ended_inactive_from(engineer: EngineerInput) -> int | None:
    """The first week of the engineer's earliest open-ended inactive range
    (R38-1: `(a, None)`), or None when they have none."""

    starts = [a for a, b in engineer.inactive_weeks if b is None]
    return min(starts) if starts else None


@dataclass(frozen=True)
class HelperPlan:
    """A usable helper of one step, as the plan sees it (R68-4).

    `rate` is the helper's exact FTE `h_i`, `days` its effective days `n_i`
    (> 0) and `inactive_from` the start of an open-ended inactive range (None
    = none): the helper stays usable at an earliest start `w` only while
    `inactive_from > w` (`usable_at`)."""

    engineer_id: str
    fte: float
    rate: Fraction
    days: int
    inactive_from: int | None = None

    def usable_at(self, earliest_start: int) -> bool:
        return self.inactive_from is None or self.inactive_from > earliest_start

    @property
    def help_weeks(self) -> Fraction:
        """`n_i / 5`, the most weeks this helper can contribute."""

        return Fraction(self.days, DAYS_PER_WEEK)


def classify_helpers(
    helpers: Sequence[StepHelperInput],
    *,
    status: str,
    actual_start_week: int | None,
    current_week: int,
    earliest_start: int,
    engineers_by_id: Mapping[str, EngineerInput],
    leader_ids: frozenset[str],
) -> tuple[tuple[HelperPlan, ...], tuple[StepHelperWarning, ...]]:
    """R68-4: split one step's helpers (helper order) into the usable ones and
    the warnings for the rest."""

    usable: list[HelperPlan] = []
    warnings: list[StepHelperWarning] = []
    for h in helpers:
        eng = engineers_by_id.get(h.engineer_id)
        if eng is None or not (math.isfinite(eng.fte) and eng.fte > 0):
            warnings.append(StepHelperWarning(h.engineer_id, HELPER_UNUSABLE))
            continue
        if h.engineer_id in leader_ids:
            warnings.append(StepHelperWarning(h.engineer_id, HELPER_IS_LEADER))
            continue
        inactive_from = open_ended_inactive_from(eng)
        if inactive_from is not None and inactive_from <= earliest_start:
            warnings.append(StepHelperWarning(h.engineer_id, HELPER_UNUSABLE))
            continue
        days = effective_help_days(
            h, status=status, actual_start_week=actual_start_week, current_week=current_week
        )
        if days <= 0:
            warnings.append(StepHelperWarning(h.engineer_id, HELPER_USED_UP))
            continue
        usable.append(HelperPlan(h.engineer_id, eng.fte, exact_fte(eng.fte), days, inactive_from))
    return tuple(usable), tuple(warnings)


def leader_rate(
    project: ProjectInput, engineers_by_id: Mapping[str, EngineerInput]
) -> Fraction | None:
    """`F` (R66-5): the leader team's exact rate, or the single leader's exact
    FTE; None when no leader resolves or the rate is not > 0 (no_leader /
    data_error: helpers never stand in for a leader, R68-4)."""

    if project.leader_team:
        rate = LeaderTeam.of(project, engineers_by_id).rate
        return rate if rate > 0 else None
    if project.leader_engineer_id is None:
        return None
    eng = engineers_by_id.get(project.leader_engineer_id)
    if eng is None or not (math.isfinite(eng.fte) and eng.fte > 0):
        return None
    return exact_fte(eng.fte)


def booked_leader_ids(
    project: ProjectInput, engineers_by_id: Mapping[str, EngineerInput]
) -> frozenset[str]:
    """The project's booked leader members (R66-6 / R66-8): a team's booked
    members, or the single leader when present."""

    if project.leader_team:
        return frozenset(LeaderTeam.of(project, engineers_by_id).ids)
    lid = project.leader_engineer_id
    return frozenset({lid}) if lid is not None and lid in engineers_by_id else frozenset()


# --- R68-5 / R68-6: span and booked weeks --------------------------------------------


def _capacity(rate: Fraction, span: int, helpers: Sequence[HelperPlan]) -> Fraction:
    return rate * span + sum(
        (h.rate * min(Fraction(span), h.help_weeks) for h in helpers), Fraction(0)
    )


def helper_span(effort: int | Fraction, rate: Fraction, helpers: Sequence[HelperPlan]) -> int:
    """R68-5: the smallest integer `D >= 1` with `F*D + sum h_i*min(D, n_i/5)
    >= d`; 0 when `d <= 0`. The left side strictly increases in `D` (F > 0),
    so `D` is unique and `<= ceil(d/F)`; with no helper it is `ceil(d/F)`.
    `ValueError` for a rate that is not > 0."""

    d = Fraction(effort)
    if d <= 0:
        return 0
    if not rate > 0:
        raise ValueError(f"leader rate {rate!r} is not > 0")
    hi = math.ceil(d / rate)
    if not helpers:
        return hi
    lo = 1
    while lo < hi:
        mid = (lo + hi) // 2
        if _capacity(rate, mid, helpers) >= d:
            hi = mid
        else:
            lo = mid + 1
    return lo


def helper_weeks_booked(span: int, helper: HelperPlan) -> int:
    """R68-6: `B_i = ceil(min(D, n_i/5))` whole weeks, `<= D`."""

    return math.ceil(min(Fraction(span), helper.help_weeks))


def _round_effort(value: Fraction) -> Fraction:
    return Fraction(round(value, EFFORT_DECIMALS))


def helper_efforts(
    effort: int | Fraction, rate: Fraction, span: int, helpers: Sequence[HelperPlan]
) -> tuple[Fraction, ...]:
    """R68-9 as ruled (F1): each helper's share of `effort` (the effort this
    booking places: `d` of a searched step, the remaining `r` of a tail),
    `effort*c_i/C`, rounded to 6 dp, with `c_L = F*D`, `c_i = h_i*min(D,
    n_i/5)` and `C = c_L + sum c_i`. The leader side takes the rest, so no
    share is negative (`C >= effort` by the choice of `D`)."""

    d = Fraction(effort)
    if d <= 0 or not helpers:
        return tuple(Fraction(0) for _ in helpers)
    caps = [h.rate * min(Fraction(span), h.help_weeks) for h in helpers]
    total = rate * span + sum(caps, Fraction(0))
    return tuple(_round_effort(d * c / total) for c in caps)


def helper_bookings(
    effort: int | Fraction, rate: Fraction, span: int, start: int, helpers: Sequence[HelperPlan]
) -> tuple[StepHelperBooking, ...]:
    """The row's `helpers` (R68-9 as ruled), in helper order."""

    efforts = helper_efforts(effort, rate, span, helpers)
    return tuple(
        StepHelperBooking(
            engineer_id=h.engineer_id,
            fte=h.fte,
            from_week=start,
            weeks_booked=helper_weeks_booked(span, h),
            effort=float(e),
        )
        for h, e in zip(helpers, efforts, strict=True)
    )


# --- R68-8: multi-resource and key 2 ---------------------------------------------------


def multi_resource(
    project: ProjectInput, plan: ProjectPlan | None, engineers_by_id: Mapping[str, EngineerInput]
) -> bool:
    """R68-8 as ruled — the ONE function (greedy sort, CP-SAT objective, I30 /
    I37a / I73, Monte Carlo and the served badge all read it or the stored
    outcome field). A schedulable project is multi-resource when:

    - (a) its run leader team books 2 or more members (R66-8 `leader_team` not
      None); or
    - (b) it is not frozen and some design step has a usable helper in the
      run's plan: not skipped, passed, Done, pinned or held, remaining > 0
      (`StepPlan.helpers` is set exactly on those steps).

    `plan` is the project's plan analysed with the run's helper context
    (`workflow.analyse_project(..., current_week=, engineers_by_id=)`); a
    data-error plan contributes nothing to (b)."""

    if project.leader_team and LeaderTeam.of(project, engineers_by_id).row_team() is not None:
        return True
    if project.frozen or not project.step_helpers or plan is None or plan.data_error is not None:
        return False
    return any(sp.helpers for sp in plan.steps.values())


def schedules_first(project: ProjectInput, is_multi_resource: bool) -> bool:
    """Scheduling order key 2 (ADR 0077 as ruled): `is_vip OR multi_resource
    OR keep_first`. `keep_first` is only ever True in the What-if and the
    plan import (R68-10)."""

    return project.is_vip or is_multi_resource or project.keep_first


def multi_resource_by_project(schedule_input: ScheduleInput) -> dict[str, bool]:
    """`multi_resource` for every project of `schedule_input`, keyed and
    ordered by project id: False for a project that is not scheduled
    (excluded status, a non-frozen P4/Q) or that the input cannot analyse.
    What the run computes for its outcomes; what a reader serves for a
    project with no outcome in the active run (R68-8 "Serving")."""

    # Local import: `scheduling.workflow` imports this module.
    import domain_constants as dc
    from scheduling.greedy import is_not_scheduled_priority
    from scheduling.workflow import (
        analyse_project,
        build_lead_time_table,
        build_workflows,
        leader_fte_of,
    )

    workflows = build_workflows(schedule_input.workflow_steps)
    table = build_lead_time_table(schedule_input.lead_times)
    engineers_by_id = {e.engineer_id: e for e in schedule_input.engineers}
    fte_by_engineer = {e.engineer_id: e.fte for e in schedule_input.engineers}
    out: dict[str, bool] = {}
    for p in sorted(schedule_input.projects, key=lambda q: q.project_id):
        wf = workflows.get(p.workflow_id)
        if (
            p.status not in dc.SCHEDULABLE_STATUS_ORDER
            or is_not_scheduled_priority(p)
            or wf is None
            or p.category is None
            or any((p.workflow_id, p.category, s.step_id) not in table for s in wf.steps)
        ):
            out[p.project_id] = False
            continue
        plan = (
            analyse_project(
                p,
                wf,
                table,
                leader_fte=leader_fte_of(p, fte_by_engineer),
                current_week=schedule_input.current_week,
                engineers_by_id=engineers_by_id,
            )
            if p.step_helpers
            else None
        )
        out[p.project_id] = multi_resource(p, plan, engineers_by_id)
    return out


def strip_teams_and_helpers(schedule_input: ScheduleInput) -> ScheduleInput:
    """R66-9 / R68-10 as ruled: the What-if and the plan import run every
    project with its main leader only and without helpers, but first set
    `keep_first = keep_first or multi_resource` on the **unstripped** input,
    so the baseline's key-2 order equals the live order (F5). Returns
    `schedule_input` itself when no project carries a team or a helper (so
    every pre-P68 What-if / import input is unchanged)."""

    if not any(p.leader_team or p.step_helpers for p in schedule_input.projects):
        return schedule_input
    multi = multi_resource_by_project(schedule_input)
    return replace(
        schedule_input,
        projects=tuple(
            replace(
                p,
                leader_team=(),
                step_helpers=(),
                keep_first=p.keep_first or multi.get(p.project_id, False),
            )
            if p.leader_team or p.step_helpers
            else p
            for p in schedule_input.projects
        ),
    )


# --- R68-9: the per-engineer split of a run row ----------------------------------------


def _field(obj: Any, name: str) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(name)
    return getattr(obj, name, None)


def _row_helpers(row: Any) -> list[tuple[Any, int, int, Fraction]]:
    """`(engineer_id, from_week, weeks_booked, effort)` of a row's helpers; a
    `StepHelperBooking` or a stored mapping. A malformed entry is skipped."""

    out: list[tuple[Any, int, int, Fraction]] = []
    for h in _field(row, "helpers") or ():
        try:
            eid = _field(h, "engineer_id")
            frm = int(_field(h, "from_week"))
            n = int(_field(h, "weeks_booked"))
            effort = Fraction(str(_field(h, "effort")))
        except (TypeError, ValueError):
            continue
        if eid is None or n <= 0:
            continue
        out.append((eid, frm, n, effort))
    return out


def _row_members(row: Any) -> list[tuple[Any, float | None]]:
    out: list[tuple[Any, float | None]] = []
    for m in _field(row, "leader_team") or ():
        if isinstance(m, Mapping):
            eid, fte = m.get("engineer_id"), m.get("fte")
        else:
            eid, fte = m[0], m[1]
        try:
            value: float | None = float(fte) if fte is not None else None
        except (TypeError, ValueError):
            value = None
        out.append((eid, value))
    return out


def _member_shares(
    members: list[tuple[Any, float | None]], *, fixed: bool
) -> list[tuple[Any, Fraction]]:
    """R66-8: `fte/F` on a non-fixed row (members with FTE > 0), `1/k` on a
    fixed row or when no FTE > 0 is stored."""

    if not fixed:
        usable = [
            (eid, exact_fte(f))
            for eid, f in members
            if f is not None and math.isfinite(f) and f > 0
        ]
        total = sum((f for _e, f in usable), Fraction(0))
        if usable and total > 0:
            by_id = dict(usable)
            return [
                (eid, by_id[eid] / total if eid in by_id else Fraction(0)) for eid, _f in members
            ]
    k = len(members)
    return [(eid, Fraction(1, k)) for eid, _f in members]


def row_engineer_weeks(
    row: Any,
    *,
    fixed: bool = False,
    weekly: Mapping[int, int | float | Fraction] | None = None,
) -> tuple[tuple[Any, int, Fraction], ...]:
    """R68-9 as ruled — the ONE split of a design run row's effort into
    `(engineer_id, week, effort)`, used by the I1 check and by every
    engineer-level reader (per-engineer Capacity, Planning resource load,
    engineer status, delivery leader tails, the Gantt tooltip, exports).

    `row` is a `StepSchedule` or any object / mapping with `kind`, `skipped`,
    `duration_weeks`, `start_week`, `end_week`, `assigned_engineer_id`,
    `leader_team` (`[(id, fte)]` or `[{engineer_id, fte}]`) and `helpers`
    (`StepHelperBooking`s or `[{engineer_id, from_week, weeks_booked,
    effort}]`). Engineer ids are returned exactly as the row holds them.

    - A non-design, skipped or 0-effort row: `()`.
    - Helper `i`: `effort_i / B_i` on each week `from_week .. from_week + B_i
      - 1`.
    - The leader side: `weekly` is the row's effort per week before any
      helper (the reader's own spread, e.g. the backend's tail-aware
      `spread_effort`; default: `duration_weeks` evenly over `start_week ..
      end_week`). The weeks before the booking (`< from_week`, the done part of
      a tail) keep their value; the booked weeks share the booked part minus
      the helpers' efforts evenly (never below 0 per week). Without helpers
      this is `weekly` unchanged.
    - The leader side is split across `leader_team` by R66-8 (`fte/F`, or `1/k`
      when `fixed`: frozen, Done, pinned), else all to `assigned_engineer_id`.

    Shares are exact `Fraction`s; for a row this engine wrote they sum to
    `duration_weeks` and no helper week exceeds the helper's FTE."""

    kind = _field(row, "kind")
    if (kind is not None and kind != "design") or _field(row, "skipped"):
        return ()
    d = Fraction(str(_field(row, "duration_weeks") or 0))
    start, end = _field(row, "start_week"), _field(row, "end_week")
    if d <= 0 or start is None or end is None or end < start:
        return ()
    if weekly is None:
        per = d / (end - start + 1)
        base = {w: per for w in range(start, end + 1)}
    else:
        base = {int(w): Fraction(str(v)) for w, v in sorted(weekly.items())}
    helpers = _row_helpers(row)
    out: list[tuple[Any, int, Fraction]] = []
    leader_weeks = dict(base)
    if helpers:
        booked_from = min(frm for _e, frm, _n, _x in helpers)
        booked = [w for w in sorted(base) if w >= booked_from]
        if booked:
            part = sum((base[w] for w in booked), Fraction(0)) - sum(
                (x for _e, _f, _n, x in helpers), Fraction(0)
            )
            per_week = max(Fraction(0), part) / len(booked)
            for w in booked:
                leader_weeks[w] = per_week
        for eid, frm, n, x in helpers:
            for w in range(frm, frm + n):
                out.append((eid, w, x / n))
    members = _row_members(row)
    leader_out: list[tuple[Any, int, Fraction]] = []
    if members:
        shares = _member_shares(members, fixed=fixed)
        for w in sorted(leader_weeks):
            for eid, share in shares:
                leader_out.append((eid, w, leader_weeks[w] * share))
    else:
        lead = _field(row, "assigned_engineer_id")
        if lead is not None:
            leader_out = [(lead, w, leader_weeks[w]) for w in sorted(leader_weeks)]
    return tuple(leader_out + out)


__all__ = [
    "DAYS_PER_WEEK",
    "EFFORT_DECIMALS",
    "HELPER_BUSY",
    "HELPER_IGNORED_FIXED",
    "HELPER_IS_LEADER",
    "HELPER_UNUSABLE",
    "HELPER_USED_UP",
    "HELPER_WARNING_CODES",
    "HELP_DAYS_MAX",
    "HELP_DAYS_MIN",
    "MAX_HELPERS_PER_STEP",
    "HelperPlan",
    "booked_leader_ids",
    "classify_helpers",
    "effective_help_days",
    "helper_bookings",
    "helper_efforts",
    "helper_span",
    "helper_weeks_booked",
    "leader_rate",
    "multi_resource",
    "multi_resource_by_project",
    "open_ended_inactive_from",
    "row_engineer_weeks",
    "schedules_first",
    "sorted_helpers",
    "strip_teams_and_helpers",
    "validate_step_helpers",
]
