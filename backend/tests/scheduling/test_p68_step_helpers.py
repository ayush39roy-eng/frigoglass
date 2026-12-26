"""P68-T03 goldens — step helpers and multi-resource priority (ADR 0077 as ruled
at P68-T02; DOMAIN_RULES "Step helpers and multi-resource priority", R68-1 ...
R68-12, I73; "Scheduling order" key 2 = `schedules_first`).

Every expected week is hand-derived from the ruling's replacement text:

- R68-5: the span `D` is the smallest integer >= 1 with
  `F*D + sum_i h_i*min(D, n_i/5) >= d` (exact decimals);
- R68-6: helper `i` is booked whole weeks `s .. s + B_i - 1`,
  `B_i = ceil(min(D, n_i/5))`; a searched step waits for its helpers;
- R68-7: an In Progress tail starts at `t = max(cw, gate, actual_start)`,
  never moves, and accepts helpers in helper order (`helper_busy` otherwise);
  `n_i` on a tail loses the days since `max(actual_start, added_week)`;
- R68-9: helper effort `d*c_i/C` (6 dp), the leader side the rest.

The fixture workflow is the P66 two-step design chain (`PDD-A` 6 weeks,
`PDD-B` 3 weeks), current week 31. Every run passes `validate_invariants`
(I1 over leaders and helpers, I21 / I71 as amended, I73).

Goldens 1-4 and 9 of the ruling's list are here; 5-8 are in
`test_p69_project_steps.py`.
"""

from __future__ import annotations

from dataclasses import replace
from fractions import Fraction

import pytest

from scheduling import (
    EngineerInput,
    LeadTime,
    ProjectInput,
    ProjectScheduleOutcome,
    ScheduleInput,
    ScheduleOutput,
    StepHelperBooking,
    StepHelperInput,
    StepHelperWarning,
    StepPinInput,
    StepSchedule,
    WorkflowStepTemplate,
    canonical_schedule_input_asdict,
    canonical_schedule_output_asdict,
    helper_span,
    multi_resource_by_project,
    row_engineer_weeks,
    run_cp_sat,
    run_greedy_sgs,
    strip_teams_and_helpers,
    validate_invariants,
)
from scheduling.cp_sat import objective_weights
from scheduling.delivery import tail_flags
from scheduling.monte_carlo import forecast_delivery
from scheduling.step_helpers import (
    HELPER_BUSY,
    HELPER_IGNORED_FIXED,
    HELPER_IS_LEADER,
    HELPER_UNUSABLE,
    HELPER_USED_UP,
    HelperPlan,
    effective_help_days,
    helper_efforts,
    multi_resource,
)
from scheduling.whatif import Scenario, WhatIfBaseline, simulate
from tests.scheduling._fixtures import progress

CW = 31
CATS = ("A+", "A", "B", "C")


def _eng(eid: str, fte: float = 1.0, **kw: object) -> EngineerInput:
    return EngineerInput(eid, eid, "R&D-Greece", CATS, fte, **kw)  # type: ignore[arg-type]


ENG_A = _eng("eng-a")
ENG_C = _eng("eng-c")
ENG_D = _eng("eng-d")
ENG_H = _eng("eng-h")  # a 1.0 FTE helper
ENG_W = _eng("eng-w", 0.5)  # a 0.5 FTE helper
ENG_U = _eng("eng-u")
ENG_V = _eng("eng-v")
ENGINEERS = (ENG_A, ENG_C, ENG_D, ENG_H, ENG_W, ENG_U, ENG_V)

TEMPLATE = (
    WorkflowStepTemplate("PDD", "PDD-A", "A", "Design A", "design", 1, ()),
    WorkflowStepTemplate("PDD", "PDD-B", "B", "Design B", "design", 2, ("PDD-A",)),
)


def _leads(a: int = 6, b: int = 3) -> tuple[LeadTime, ...]:
    return tuple(
        LeadTime("PDD", c, sid, w) for c in CATS for sid, w in (("PDD-A", a), ("PDD-B", b))
    )


def _helper(step: str, eid: str, days: int, added: int = CW) -> StepHelperInput:
    return StepHelperInput(step_id=step, engineer_id=eid, help_days=days, added_week=added)


def _project(pid: str = "p", *team: str, **kw: object) -> ProjectInput:
    base: dict[str, object] = dict(
        project_id=pid,
        name=pid,
        hub="R&D-Greece",
        status="In Development",
        category="A",
        priority="P1",
        frozen=False,
        leader_engineer_id=team[0] if team else "eng-a",
        leader_team=tuple(team),
    )
    base.update(kw)
    return ProjectInput(**base)  # type: ignore[arg-type]


def _si(
    *projects: ProjectInput,
    engineers: tuple[EngineerInput, ...] = ENGINEERS,
    leads: tuple[LeadTime, ...] | None = None,
) -> ScheduleInput:
    return ScheduleInput(
        projects=projects,
        engineers=engineers,
        chambers=(),
        current_week=CW,
        workflow_steps=TEMPLATE,
        lead_times=_leads() if leads is None else leads,
    )


def _greedy(si: ScheduleInput) -> dict[str, ProjectScheduleOutcome]:
    out = run_greedy_sgs(si)
    assert validate_invariants(si, out) == ()
    return {o.project_id: o for o in out.project_outcomes}


def _rows(o: ProjectScheduleOutcome) -> dict[str, StepSchedule]:
    return {s.step_id: s for s in o.steps}


def _span(o: ProjectScheduleOutcome, sid: str) -> tuple[int, int]:
    r = _rows(o)[sid]
    return r.start_week, r.end_week


def _invariants(si: ScheduleInput, out: ScheduleOutput) -> set[str]:
    return {v.invariant for v in validate_invariants(si, out, check_determinism=False)}


# --- I73(g): no change without the feature -----------------------------------------------


def test_new_fields_are_omitted_from_the_canonical_forms_at_their_defaults() -> None:
    si = _si(_project("p"))
    data = canonical_schedule_input_asdict(si)
    for key in ("step_helpers", "keep_first", "extra_steps", "step_order"):
        assert key not in data["projects"][0]
    out = canonical_schedule_output_asdict(run_greedy_sgs(si))
    assert "multi_resource" not in out["project_outcomes"][0]
    for step in out["project_outcomes"][0]["steps"]:
        assert "helpers" not in step and "helper_warnings" not in step


def test_canonical_input_keeps_set_helpers_in_helper_order() -> None:
    p = _project("p", step_helpers=(_helper("PDD-B", "eng-h", 5), _helper("PDD-A", "eng-w", 10)))
    data = canonical_schedule_input_asdict(_si(p))["projects"][0]
    assert [(h["step_id"], h["engineer_id"]) for h in data["step_helpers"]] == [
        ("PDD-A", "eng-w"),
        ("PDD-B", "eng-h"),
    ]
    flagged = canonical_schedule_input_asdict(_si(replace(p, keep_first=True)))["projects"][0]
    assert flagged["keep_first"] is True


# --- Golden 1: a single leader with a days helper and a weeks helper ----------------------


def test_golden_1_single_leader_with_a_days_helper_and_a_weeks_helper() -> None:
    """eng-a (F = 1) on PDD-A (d = 6) with eng-h (h = 1.0, n = 3 days) and
    eng-w (h = 0.5, n = 10 days = 2 weeks).

    R68-5: F*D + 1*min(D, 0.6) + 0.5*min(D, 2) >= 6:
      D=4: 4 + 0.6 + 1 = 5.6 < 6;  D=5: 5 + 0.6 + 1 = 6.6 >= 6  ->  D = 5.
    R68-6: B_h = ceil(min(5, 0.6)) = 1 (31); B_w = ceil(min(5, 2)) = 2 (31..32).
    R68-9: c_L = 5, c_h = 0.6, c_w = 1.0, C = 6.6:
      eng-h 6*0.6/6.6 = 0.545454.. -> 0.545455; eng-w 6*1/6.6 -> 0.909091;
      leader 6 - 1.454546 = 4.545454 over 5 weeks.
    PDD-A 31..35; PDD-B (no helper, d = 3) 36..38."""

    p = _project("p", step_helpers=(_helper("PDD-A", "eng-h", 3), _helper("PDD-A", "eng-w", 10)))
    si = _si(p)
    o = _greedy(si)["p"]
    assert (_span(o, "PDD-A"), _span(o, "PDD-B")) == ((31, 35), (36, 38))
    a = _rows(o)["PDD-A"]
    assert a.duration_weeks == 6 and a.assigned_engineer_id == "eng-a"
    assert a.helpers == (
        StepHelperBooking("eng-h", 1.0, 31, 1, 0.545455),
        StepHelperBooking("eng-w", 0.5, 31, 2, 0.909091),
    )
    assert a.helper_warnings is None and _rows(o)["PDD-B"].helpers is None
    assert o.multi_resource
    shares = row_engineer_weeks(a)
    assert sum(x for _e, _w, x in shares) == 6
    by_eng: dict[str, Fraction] = {}
    for eid, _w, x in shares:
        by_eng[eid] = by_eng.get(eid, Fraction(0)) + x
    assert by_eng == {
        "eng-a": Fraction("4.545454"),
        "eng-h": Fraction("0.545455"),
        "eng-w": Fraction("0.909091"),
    }
    weekly_a = {w: x for eid, w, x in shares if eid == "eng-a"}
    assert sorted(weekly_a) == [31, 32, 33, 34, 35]
    assert all(x <= 1 for x in weekly_a.values())
    assert {w for eid, w, _x in shares if eid == "eng-w"} == {31, 32}
    # The served multi_resource of the live input agrees with the run.
    assert multi_resource_by_project(si) == {"p": True}
    out = canonical_schedule_output_asdict(run_greedy_sgs(si))["project_outcomes"][0]
    assert out["multi_resource"] is True
    assert out["steps"][0]["helpers"][0] == {
        "engineer_id": "eng-h",
        "fte": 1.0,
        "from_week": 31,
        "weeks_booked": 1,
        "effort": 0.545455,
    }


def test_helper_span_matches_ceil_d_over_f_without_helpers() -> None:
    assert helper_span(6, Fraction(1), []) == 6
    assert helper_span(6, Fraction(3, 2), []) == 4
    assert helper_span(0, Fraction(1), []) == 0
    h = HelperPlan("x", 1.0, Fraction(1), 10)
    assert helper_span(1, Fraction(1), [h, h]) == 1
    assert helper_span(104, Fraction(1, 100), [h]) == 10200  # 0.01*D + 2 >= 104 -> D = 10200
    with pytest.raises(ValueError, match="rate"):
        helper_span(1, Fraction(0), [])


# --- Golden 2: a team plus a helper; F1's over-covered case --------------------------------


def test_golden_2_team_plus_helper_over_covered_keeps_the_leader_share_non_negative() -> None:
    """PDD-A d = 1. Team (eng-a, eng-c), F = 2, helper eng-h (1.0, 10 days):
    2D + min(D, 2) >= 1 -> D = 1 (31). c_L = 2, c_h = 1, C = 3 >= d (over
    covered). eng-h effort 1/3 -> 0.333333; leader side 0.666667, split
    1:1 across a and c (R66-8), never negative (F1). B (d = 3, no helper):
    ceil(3/2) = 2 weeks, 32..33."""

    leads = _leads(a=1, b=3)
    p = _project("p", "eng-a", "eng-c", step_helpers=(_helper("PDD-A", "eng-h", 10),))
    si = _si(p, leads=leads)
    o = _greedy(si)["p"]
    assert (_span(o, "PDD-A"), _span(o, "PDD-B")) == ((31, 31), (32, 33))
    a = _rows(o)["PDD-A"]
    assert a.leader_team == (("eng-a", 1.0), ("eng-c", 1.0))
    assert a.helpers == (StepHelperBooking("eng-h", 1.0, 31, 1, 0.333333),)
    shares = {(eid, w): x for eid, w, x in row_engineer_weeks(a)}
    assert shares[("eng-h", 31)] == Fraction("0.333333")
    assert shares[("eng-a", 31)] == shares[("eng-c", 31)] == Fraction("0.666667") / 2
    assert all(x >= 0 for x in shares.values()) and sum(shares.values()) == 1

    # F1 exactly: a single leader (F = 1) and two helpers (h = 1, n = 10), d = 1:
    # D = 1, C = 3, each helper 1/3, the leader 1 - 0.666666 = 0.333334 >= 0.
    p1 = _project("q", step_helpers=(_helper("PDD-A", "eng-h", 10), _helper("PDD-A", "eng-u", 10)))
    o1 = _greedy(_si(p1, leads=leads))["q"]
    a1 = _rows(o1)["PDD-A"]
    assert (a1.start_week, a1.end_week) == (31, 31)
    assert [h.effort for h in a1.helpers or ()] == [0.333333, 0.333333]
    lead = sum(x for eid, _w, x in row_engineer_weeks(a1) if eid == "eng-a")
    assert lead == Fraction("0.333334") and lead >= 0


def test_helper_efforts_never_exceed_the_booked_effort() -> None:
    hs = [HelperPlan("x", 1.0, Fraction(1), 10), HelperPlan("y", 0.5, Fraction(1, 2), 3)]
    for d in range(1, 30):
        span = helper_span(d, Fraction(7, 10), hs)
        efforts = helper_efforts(d, Fraction(7, 10), span, hs)
        assert all(e >= 0 for e in efforts) and sum(efforts) <= d
    assert helper_efforts(0, Fraction(1), 0, hs) == (Fraction(0), Fraction(0))


# --- Golden 3: a tail with one helper busy and one used up ---------------------------------


def test_golden_3_tail_with_a_busy_helper_and_a_used_up_helper() -> None:
    """`p` (P2): PDD-A In Progress since 29, remaining 4. Helpers on PDD-A:
    eng-h (10 days, added 30) and eng-u (5 days, added 29).

    R68-4: n_u = 5 - 5*max(0, 31 - max(29, 29)) = 5 - 10 -> 0: used up.
           n_h = 10 - 5*max(0, 31 - max(29, 30)) = 5 (one week).
    The frozen `f` (leader eng-h, from 30) books eng-h 30..35 before any
    tail. Tail t = 31: accepting eng-h needs D' = 3 (3 + min(3,1) >= 4), B = 1
    on week 31, where eng-h is busy -> helper_busy. With A = {} the tail is
    ceil(4/1) = 4 weeks, 31..34 (row 29..34). PDD-B 35..37.
    The plan still counts eng-h as usable (busy is not unusable), so `p` is
    multi-resource and walks before the P1 `q`."""

    p = _project(
        "p",
        priority="P2",
        step_progress=(
            progress(
                "PDD-A", "In Progress", percent_complete=50, actual_start_week=29,
                remaining_weeks_override=4,
            ),
        ),
        step_helpers=(
            _helper("PDD-A", "eng-h", 10, added=30), _helper("PDD-A", "eng-u", 5, added=29),
        ),
    )  # fmt: skip
    f = _project("f", leader_engineer_id="eng-h", frozen=True, actual_start_week=30)
    q = _project("q", leader_engineer_id="eng-d", priority="P1")
    si = _si(p, f, q)
    by = _greedy(si)
    a = _rows(by["p"])["PDD-A"]
    assert (a.start_week, a.end_week) == (29, 34) and a.helpers is None
    assert a.helper_warnings == (
        StepHelperWarning("eng-h", HELPER_BUSY),
        StepHelperWarning("eng-u", HELPER_USED_UP),
    )
    assert _span(by["p"], "PDD-B") == (35, 37)
    assert by["p"].multi_resource and not by["q"].multi_resource
    assert run_greedy_sgs(si).scheduling_order == ("f", "p", "q")


def test_tail_accepts_a_free_helper() -> None:
    """PDD-A In Progress since 29 (d = 6), remaining 4; eng-v (10 days, added
    31): n = 10. D: D + min(D, 2) >= 4 -> 2; B = 2. Tail 31..32 (row 29..32).
    c_L = 2, c_v = 2, C = 4: eng-v 4*2/4 = 2.0; the leader 6 - 2 = 4 (2 done
    before 31, 2 on the tail). PDD-B 33..35."""

    p = _project(
        "p",
        step_progress=(
            progress(
                "PDD-A", "In Progress", percent_complete=50, actual_start_week=29,
                remaining_weeks_override=4,
            ),
        ),
        step_helpers=(_helper("PDD-A", "eng-v", 10),),
    )  # fmt: skip
    si = _si(p)
    o = _greedy(si)["p"]
    a = _rows(o)["PDD-A"]
    assert (a.start_week, a.end_week) == (29, 32)
    assert a.helpers == (StepHelperBooking("eng-v", 1.0, 31, 2, 2.0),)
    assert _span(o, "PDD-B") == (33, 35)
    weekly = {29: Fraction(1), 30: Fraction(1), 31: Fraction(2), 32: Fraction(2)}
    shares = row_engineer_weeks(a, weekly=weekly)
    lead = {w: x for e, w, x in shares if e == "eng-a"}
    assert lead == {29: 1, 30: 1, 31: 1, 32: 1}
    # The tail placed during the walk (its predecessor unknown at pre-booking)
    # takes the same path: CP-SAT walks the helper project with greedy.
    c, info = run_cp_sat(si, deterministic_time=5.0, earliness_deterministic_time=2.0)
    assert "p" in info.pre_model_project_ids
    assert c.project_outcomes == run_greedy_sgs(si).project_outcomes


def test_effective_help_days_on_a_tail() -> None:
    h = _helper("PDD-A", "x", 20, added=33)
    assert (
        effective_help_days(h, status="Not Started", actual_start_week=None, current_week=40) == 20
    )
    assert effective_help_days(h, status="In Progress", actual_start_week=29, current_week=35) == 10
    assert effective_help_days(h, status="Blocked", actual_start_week=36, current_week=35) == 20
    assert (
        effective_help_days(h, status="In Progress", actual_start_week=None, current_week=40) == 0
    )


# --- Golden 4: multi-resource against VIP, queued P3 and frozen ----------------------------


def test_golden_4_multi_resource_against_vip_queued_p3_and_frozen() -> None:
    """Keys 1 and 1a come first; inside them key 2 is `schedules_first`.
    - `f`  frozen P3                         -> first (key 1)
    - `vip` P2 VIP, `mr` P3 with a helper     -> the schedules-first group, by band
    - `plain` P1, no VIP, no helper           -> after the group
    - `q3` In Queue P3 with a helper          -> queue tier last (key 1a), although
                                                 multi-resource (R42-5 / R68-8)."""

    def leader(pid: str, eid: str, **kw: object) -> ProjectInput:
        return _project(pid, leader_engineer_id=eid, **kw)

    projects = (
        leader("plain", "eng-a", priority="P1"),
        leader("vip", "eng-c", priority="P2", is_vip=True),
        leader("mr", "eng-d", priority="P3", step_helpers=(_helper("PDD-A", "eng-h", 5),)),
        leader("q3", "eng-u", priority="P3", status="In Queue",
               step_helpers=(_helper("PDD-B", "eng-v", 5),)),
        leader("f", "eng-w", priority="P3", frozen=True, actual_start_week=31),
    )  # fmt: skip
    si = _si(*projects)
    by = _greedy(si)
    assert run_greedy_sgs(si).scheduling_order == ("f", "vip", "mr", "plain", "q3")
    flags = {pid: o.multi_resource for pid, o in by.items()}
    assert flags == {"plain": False, "vip": False, "mr": True, "q3": True, "f": False}
    assert multi_resource_by_project(si) == flags
    # CP-SAT's objective gives the key-2 tier the VIP bonus (F6).
    weights = objective_weights(projects, {"vip": True, "mr": True})
    assert weights["mr"] > weights["plain"] and weights["vip"] > weights["plain"]
    assert objective_weights(projects) == objective_weights(projects, {"vip": True})


def test_order_check_reads_schedules_first() -> None:
    """I73(f) / I30 / I37a read key 2 as `schedules_first`: putting the
    multi-resource P3 behind the plain P1 is a violation."""

    si = _si(
        _project("plain", priority="P1"),
        _project("mr", leader_engineer_id="eng-d", priority="P3",
                 step_helpers=(_helper("PDD-A", "eng-h", 5),)),
    )  # fmt: skip
    out = run_greedy_sgs(si)
    assert out.scheduling_order == ("mr", "plain")
    bad = replace(out, scheduling_order=("plain", "mr"))
    assert {"I73", "I37a"} <= _invariants(si, bad)
    wrong_flag = replace(
        out,
        project_outcomes=tuple(replace(o, multi_resource=False) for o in out.project_outcomes),
    )
    assert "I73" in _invariants(si, wrong_flag)


# --- Golden 9: a What-if no-op with a team project ------------------------------------------


def test_golden_9_whatif_noop_with_a_team_project_keeps_the_live_order() -> None:
    """Live: the P2 team (a, c, d) is multi-resource and walks first:
    ("team", "hi", "lo"). The What-if strips the team (single-leader speed,
    R66-9) but sets `keep_first` from the unstripped input (R68-10 as
    ruled), so its baseline order equals the live order; a no-op scenario
    changes nothing."""

    live = _si(
        _project("hi", leader_engineer_id="eng-c", priority="P1"),
        _project("team", "eng-a", "eng-c", "eng-d", priority="P2"),
        _project("lo", leader_engineer_id="eng-d", priority="P3"),
    )
    live_out = run_greedy_sgs(live)
    assert live_out.scheduling_order == ("team", "hi", "lo")
    baseline = WhatIfBaseline(schedule=live)
    team = next(p for p in baseline.schedule.projects if p.project_id == "team")
    assert team.leader_team == () and team.keep_first and team.step_helpers == ()
    assert not any(p.keep_first for p in baseline.schedule.projects if p.project_id != "team")
    base_out = run_greedy_sgs(baseline.schedule)
    assert validate_invariants(baseline.schedule, base_out) == ()
    assert base_out.scheduling_order == live_out.scheduling_order
    # The stripped team runs at single-leader speed (A 6 weeks, B 3 weeks).
    t = {o.project_id: o for o in base_out.project_outcomes}["team"]
    assert (_span(t, "PDD-A"), _span(t, "PDD-B")) == ((31, 36), (37, 39))
    assert not t.multi_resource  # the stripped input has no team: R68-8 says False
    result = simulate(baseline, Scenario())
    assert result.diff.moved == () and result.diff.newly_slipping == ()
    # Idempotent: building a baseline from a baseline keeps keep_first.
    again = WhatIfBaseline(schedule=baseline.schedule)
    assert again.schedule == baseline.schedule


def test_strip_keeps_an_input_without_teams_or_helpers_as_is() -> None:
    si = _si(_project("p"))
    assert strip_teams_and_helpers(si) is si
    helped = _si(_project("p", step_helpers=(_helper("PDD-A", "eng-h", 5),)))
    stripped = strip_teams_and_helpers(helped)
    assert stripped.projects[0].keep_first and stripped.projects[0].step_helpers == ()


# --- Searched steps wait for their helpers (R68-6) -----------------------------------------


def test_searched_step_waits_for_a_busy_helper() -> None:
    """`hi` (P1, VIP so it walks first) books eng-h 31..36 (A) and 37..39 (B).
    `p` (P2) has eng-h (5 days) on PDD-A: D: D + min(D, 1) >= 6 -> 5, B = 1.
    The step waits until eng-h is free: start 40, A 40..44, B 45..47
    (c_L = 5, c_h = 1, C = 6: eng-h 6*1/6 = 1.0)."""

    si = _si(
        _project("hi", leader_engineer_id="eng-h", is_vip=True),
        _project("p", priority="P2", step_helpers=(_helper("PDD-A", "eng-h", 5),)),
    )
    by = _greedy(si)
    assert run_greedy_sgs(si).scheduling_order == ("hi", "p")
    assert (_span(by["p"], "PDD-A"), _span(by["p"], "PDD-B")) == ((40, 44), (45, 47))
    assert _rows(by["p"])["PDD-A"].helpers == (StepHelperBooking("eng-h", 1.0, 40, 1, 1.0),)


def test_helper_must_supply_in_its_booked_weeks() -> None:
    """eng-h does not supply 31..32 (R38-1, a closed range): the step waits
    to 33 (D = 5, B = 1)."""

    h_off = replace(ENG_H, inactive_weeks=((31, 32),))
    si = _si(
        _project("p", step_helpers=(_helper("PDD-A", "eng-h", 5),)),
        engineers=(ENG_A, h_off),
    )
    o = _greedy(si)["p"]
    assert _span(o, "PDD-A") == (33, 37)


def test_open_ended_inactive_helper_is_unusable() -> None:
    """eng-h's open-ended inactive range starts at 31 <= the earliest start:
    unusable (warning); the step runs at ceil(6/1) = 6 weeks."""

    gone = replace(ENG_H, inactive_weeks=((31, None),))
    si = _si(_project("p", step_helpers=(_helper("PDD-A", "eng-h", 5),)), engineers=(ENG_A, gone))
    o = _greedy(si)["p"]
    a = _rows(o)["PDD-A"]
    assert (a.start_week, a.end_week) == (31, 36) and a.helpers is None
    assert a.helper_warnings == (StepHelperWarning("eng-h", HELPER_UNUSABLE),)
    assert not o.multi_resource


def test_open_ended_inactive_after_the_plan_start_is_rechecked_in_the_walk() -> None:
    """eng-h leaves from 40 (open-ended). PDD-B's plan-time earliest start
    is 31 (usable), but in the walk its earliest start is 37 (after A): still
    usable at 37 (40 > 37), so B (d = 3) with eng-h (5 days): D: D + min(D,1)
    >= 3 -> 2; 37..38. A second project whose B can only start at 41 finds
    eng-h unusable there."""

    leaving = replace(ENG_H, inactive_weeks=((40, None),))
    si = _si(
        _project("p", step_helpers=(_helper("PDD-B", "eng-h", 5),)),
        engineers=(ENG_A, leaving, ENG_C),
    )
    o = _greedy(si)["p"]
    assert _span(o, "PDD-B") == (37, 38)
    late = _project(
        "p",
        step_helpers=(_helper("PDD-B", "eng-h", 5),),
        step_timing=(),
        leader_engineer_id="eng-c",
    )
    blocker = _project("hi", leader_engineer_id="eng-c", is_vip=True, priority="P1")
    by = _greedy(_si(blocker, replace(late, priority="P2"), engineers=(ENG_A, leaving, ENG_C)))
    b = _rows(by["p"])["PDD-B"]
    # hi books eng-c 31..39; p's A 40..45, B earliest 46 >= 40: unusable.
    assert (b.start_week, b.end_week) == (46, 48) and b.helpers is None
    assert b.helper_warnings == (StepHelperWarning("eng-h", HELPER_UNUSABLE),)


# --- Warnings and ignored helpers (R68-4 / R68-7) -----------------------------------------


def test_unusable_and_leader_helpers_are_warned_not_booked() -> None:
    p = _project(
        "p",
        "eng-a",
        "eng-c",
        step_helpers=(
            _helper("PDD-A", "eng-c", 5),  # a booked leader member
            _helper("PDD-A", "ghost", 5),  # not in the input
            _helper("PDD-A", "eng-z", 5),  # FTE 0
        ),
    )
    zero = _eng("eng-z", 0.0)
    o = _greedy(_si(p, engineers=(*ENGINEERS, zero)))["p"]
    a = _rows(o)["PDD-A"]
    assert a.helpers is None and (a.start_week, a.end_week) == (31, 33)
    assert a.helper_warnings == (
        StepHelperWarning("eng-c", HELPER_IS_LEADER),
        StepHelperWarning("eng-z", HELPER_UNUSABLE),
        StepHelperWarning("ghost", HELPER_UNUSABLE),
    )
    assert o.multi_resource  # (a): the team books 2 members


def test_frozen_and_pinned_steps_ignore_helpers() -> None:
    frozen = _project(
        "f", frozen=True, actual_start_week=31, step_helpers=(_helper("PDD-A", "eng-h", 5),)
    )
    o = _greedy(_si(frozen))["f"]
    a = _rows(o)["PDD-A"]
    assert (a.start_week, a.end_week) == (31, 36) and a.helpers is None
    assert a.helper_warnings == (StepHelperWarning("eng-h", HELPER_IGNORED_FIXED),)
    assert not o.multi_resource

    pinned = _project(
        "p",
        step_pins=(StepPinInput("PDD-A", 31, 34),),
        step_helpers=(_helper("PDD-A", "eng-h", 5),),
    )
    op = _greedy(_si(pinned))["p"]
    pa = _rows(op)["PDD-A"]
    assert pa.pinned and pa.helpers is None
    assert pa.helper_warnings == (StepHelperWarning("eng-h", HELPER_IGNORED_FIXED),)
    assert not op.multi_resource


def test_done_and_held_steps_carry_no_helpers() -> None:
    done = _project(
        "d",
        step_progress=(
            progress(
                "PDD-A", "Done", percent_complete=100, actual_start_week=20, actual_end_week=25
            ),
        ),
        step_helpers=(_helper("PDD-A", "eng-h", 5),),
    )
    held = _project(
        "h",
        leader_engineer_id="eng-c",
        step_progress=(progress("PDD-A", "Blocked", percent_complete=10, actual_start_week=29),),
        step_helpers=(_helper("PDD-B", "eng-u", 5),),
    )
    by = _greedy(_si(done, held))
    assert all(r.helpers is None and r.helper_warnings is None for r in by["d"].steps)
    assert all(r.helpers is None and r.helper_warnings is None for r in by["h"].steps)
    assert not by["d"].multi_resource and not by["h"].multi_resource


def test_no_leader_and_data_error_never_use_helpers() -> None:
    ghost = _project("g", leader_engineer_id="ghost", step_helpers=(_helper("PDD-A", "eng-h", 5),))
    zero = _project("z", leader_engineer_id="eng-z", step_helpers=(_helper("PDD-A", "eng-h", 5),))
    by = _greedy(_si(ghost, zero, engineers=(*ENGINEERS, _eng("eng-z", 0.0))))
    assert by["g"].no_leader and by["g"].left_out and not by["g"].multi_resource
    assert by["z"].data_error is not None and not by["z"].multi_resource


# --- Validation (R68-1 / R68-2) ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("helpers", "match"),
    [
        ((_helper("PDD-X", "eng-h", 5),), "not a step"),
        ((_helper("PDD-A", "", 5),), "engineer id"),
        ((_helper("PDD-A", "eng-h", 0),), "help_days"),
        ((_helper("PDD-A", "eng-h", 521),), "help_days"),
        ((_helper("PDD-A", "eng-h", 5, added=0),), "added_week"),
        ((_helper("PDD-A", "eng-h", 5), _helper("PDD-A", "eng-h", 6)), "more than once"),
        (tuple(_helper("PDD-A", f"e{i}", 5) for i in range(9)), "more than 8"),
    ],
)
def test_malformed_helpers_are_rejected(helpers: tuple[StepHelperInput, ...], match: str) -> None:
    with pytest.raises(ValueError, match=match):
        run_greedy_sgs(_si(_project("p", step_helpers=helpers)))


def test_helper_on_a_non_design_step_is_rejected() -> None:
    template = (
        *TEMPLATE,
        WorkflowStepTemplate("PDD", "PDD-C", "C", "Wait", "elapsed", 3, ("PDD-B",)),
    )
    leads = (*_leads(), *(LeadTime("PDD", c, "PDD-C", 1) for c in CATS))
    si = replace(
        _si(_project("p", step_helpers=(_helper("PDD-C", "eng-h", 5),))),
        workflow_steps=template,
        lead_times=leads,
    )
    with pytest.raises(ValueError, match="design step"):
        run_greedy_sgs(si)


# --- I73 negative ----------------------------------------------------------------------------


def _tamper_a(out: ScheduleOutput, **changes: object) -> ScheduleOutput:
    o = out.project_outcomes[0]
    a = replace(o.steps[0], **changes)  # type: ignore[arg-type]
    return replace(out, project_outcomes=(replace(o, steps=(a, *o.steps[1:])),))


def test_i73_flags_tampered_helper_rows() -> None:
    si = _si(
        _project("p", step_helpers=(_helper("PDD-A", "eng-h", 3), _helper("PDD-A", "eng-w", 10)))
    )
    out = run_greedy_sgs(si)
    assert _invariants(si, out) == set()
    a = out.project_outcomes[0].steps[0]
    assert a.helpers is not None
    h0, h1 = a.helpers
    cases = {
        "weeks": (replace(h0, weeks_booked=2), h1),
        "from": (replace(h0, from_week=32), h1),
        "fte": (replace(h0, fte=0.5), h1),
        "effort": (replace(h0, effort=5.0), h1),
        "stranger": (replace(h0, engineer_id="eng-u"), h1),
        "twice": (h0, h0),
    }
    for name, helpers in cases.items():
        assert "I73" in _invariants(si, _tamper_a(out, helpers=helpers)), name
    assert "I73" in _invariants(si, _tamper_a(out, helpers=()))
    assert "I73" in _invariants(si, _tamper_a(out, end_week=36))
    assert "I73" in _invariants(
        si, _tamper_a(out, helper_warnings=(StepHelperWarning("eng-h", "nope"),))
    )
    assert "I73" in _invariants(si, _tamper_a(out, helper_warnings=()))
    assert "I73" in _invariants(
        si, _tamper_a(out, helper_warnings=(StepHelperWarning("eng-x", HELPER_BUSY),))
    )


def test_i73_flags_helpers_on_a_row_that_may_not_have_them() -> None:
    si = _si(_project("p", step_helpers=(_helper("PDD-A", "eng-h", 5),)))
    out = run_greedy_sgs(si)
    o = out.project_outcomes[0]
    b = replace(o.steps[1], helpers=(StepHelperBooking("eng-h", 1.0, 37, 1, 0.5),))
    bad = replace(out, project_outcomes=(replace(o, steps=(o.steps[0], b)),))
    assert "I73" in _invariants(si, bad)


def test_i1_reads_helper_weeks() -> None:
    """Moving a P2 single eng-h project onto the helper's week 31 double books
    eng-h, who is no leader of the helped project."""

    si = _si(
        _project("p", is_vip=True, step_helpers=(_helper("PDD-A", "eng-h", 5),)),
        _project("q", leader_engineer_id="eng-h", priority="P2"),
    )
    out = run_greedy_sgs(si)
    assert validate_invariants(si, out, check_determinism=False) == ()
    by = {o.project_id: o for o in out.project_outcomes}
    q = by["q"]
    a = replace(q.steps[0], start_week=31, end_week=36)
    bad = replace(out, project_outcomes=(by["p"], replace(q, steps=(a, *q.steps[1:]))))
    assert "I1" in _invariants(si, bad)


# --- row_engineer_weeks on stored rows (the backend's shape) --------------------------------


def test_row_engineer_weeks_reads_stored_mappings() -> None:
    row = {
        "kind": "design",
        "skipped": False,
        "duration_weeks": 6,
        "start_week": 31,
        "end_week": 35,
        "assigned_engineer_id": "a",
        "leader_team": [{"engineer_id": "a", "fte": 1.0}, {"engineer_id": "c", "fte": 0.5}],
        "helpers": [
            {"engineer_id": "h", "fte": 1.0, "from_week": 31, "weeks_booked": 1, "effort": 0.5},
            {"engineer_id": "bad"},  # malformed: skipped
        ],
    }
    shares = row_engineer_weeks(row)
    assert sum(x for _e, _w, x in shares) == 6
    assert {(e, w) for e, w, _x in shares if e == "h"} == {("h", 31)}
    a = sum(x for e, _w, x in shares if e == "a")
    c = sum(x for e, _w, x in shares if e == "c")
    assert a == 2 * c and a + c == Fraction(11, 2)
    fixed = row_engineer_weeks(row, fixed=True)
    assert sum(x for e, _w, x in fixed if e == "a") == sum(x for e, _w, x in fixed if e == "c")
    assert row_engineer_weeks({**row, "kind": "lab"}) == ()
    assert row_engineer_weeks({**row, "skipped": True}) == ()
    assert row_engineer_weeks({**row, "duration_weeks": 0}) == ()
    single = {**row, "leader_team": None, "helpers": None}
    assert {e for e, _w, _x in row_engineer_weeks(single)} == {"a"}
    assert row_engineer_weeks({**single, "assigned_engineer_id": None}) == ()


# --- Monte Carlo, delivery tails, CP-SAT -------------------------------------------------------


def test_monte_carlo_keeps_helpers_and_their_order() -> None:
    si = _si(
        _project("plain", priority="P1"),
        _project("mr", leader_engineer_id="eng-d", priority="P3",
                 step_helpers=(_helper("PDD-A", "eng-h", 3), _helper("PDD-A", "eng-w", 10))),
    )  # fmt: skip
    f = forecast_delivery(si, iterations=2, delay_perturbation=False, duration_perturbation=False)
    by = {pf.project_id: pf for pf in f.project_forecasts}
    assert by["mr"].completion_weeks == (38, 38)  # golden 1's finish, the helpers used
    f2 = forecast_delivery(si, iterations=3, seed=7)
    assert len(f2.project_forecasts) == 2


def test_tail_flags_count_helper_bookings() -> None:
    si = _si(
        _project("p", step_helpers=(_helper("PDD-A", "eng-h", 5),)),
        _project("q", leader_engineer_id="eng-h", priority="P2"),
    )
    _far, tails = tail_flags(si, run_greedy_sgs(si))
    assert {(t.engineer_id, t.leader_tail_week) for t in tails} >= {("eng-a", 38)}


def test_cp_sat_walks_helper_projects_with_greedy() -> None:
    si = _si(
        _project("p", step_helpers=(_helper("PDD-A", "eng-h", 3),)),
        _project("q", leader_engineer_id="eng-c", priority="P2"),
    )
    out, info = run_cp_sat(si, deterministic_time=5.0, earliness_deterministic_time=2.0)
    assert "p" in info.pre_model_project_ids and "q" in info.model_project_ids
    assert validate_invariants(si, out, check_determinism=False) == ()
    assert {o.project_id: o.multi_resource for o in out.project_outcomes} == {"p": True, "q": False}


def test_multi_resource_function_on_plans() -> None:
    p = _project("p", step_helpers=(_helper("PDD-A", "eng-h", 3),))
    assert not multi_resource(p, None, {e.engineer_id: e for e in ENGINEERS})
    excluded = _project("x", status="Cancelled", step_helpers=(_helper("PDD-A", "eng-h", 3),))
    unknown_cat = _project("u", category="Z")
    assert multi_resource_by_project(_si(excluded, unknown_cat)) == {"u": False, "x": False}
