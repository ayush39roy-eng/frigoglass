"""P66-T02 golden files — a project's leaders work together as a team (ADR
0075; DOMAIN_RULES "Leader team", R66-4 ... R66-9, I71). Supersedes the P65
(ADR 0074) week-range goldens.

Every expected week is hand-derived from R66-5: a design step with effort `d`
and a team of booked members with FTE `f1..fk` lasts `D = ceil(d / Σ fi)`
weeks (exact decimals) and starts at the first week where every member is
free and supplying for all `D` weeks; every member is booked for every week.
Frozen projects are never stretched (I10), so a frozen team row spans `d`.

The fixture workflow is a two-step design chain (`PDD-A` 6 weeks, `PDD-B` 3
weeks) so each week can be checked by hand. Current week 31.

Every run is checked by `validate_invariants` (I1 per member, I21, I71) and
greedy == CP-SAT (CP-SAT walks a team project with the shared greedy code
before the model: the documented `_needs_greedy` path).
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
    StepPinInput,
    StepSchedule,
    WorkflowStepTemplate,
    canonical_schedule_input_asdict,
    canonical_schedule_output_asdict,
    compute_remaining_design_demand_by_engineer,
    member_effort_shares,
    run_cp_sat,
    run_greedy_sgs,
    validate_invariants,
)
from scheduling.delivery import tail_flags
from scheduling.demand import LiveProjectRow, LiveStepRow
from scheduling.invariants import check_i60_cp_sat_tail
from scheduling.monte_carlo import forecast_delivery
from scheduling.whatif import WhatIfBaseline
from tests.scheduling._fixtures import progress

CW = 31
CATS = ("A+", "A", "B", "C")

ENG_A = EngineerInput("eng-a", "A", "R&D-Greece", CATS)
ENG_B = EngineerInput("eng-b", "B", "R&D-Greece", CATS, fte=0.5)
ENG_C = EngineerInput("eng-c", "C", "R&D-Greece", CATS)
ENG_D = EngineerInput("eng-d", "D", "R&D-Greece", CATS)
ENG_ZERO = EngineerInput("eng-0", "Zero", "R&D-Greece", CATS, fte=0.0)
ENGINEERS = (ENG_A, ENG_B, ENG_C, ENG_D, ENG_ZERO)

TEMPLATE = (
    WorkflowStepTemplate("PDD", "PDD-A", "A", "Design A", "design", 1, ()),
    WorkflowStepTemplate("PDD", "PDD-B", "B", "Design B", "design", 2, ("PDD-A",)),
)
LEADS = tuple(LeadTime("PDD", c, sid, w) for c in CATS for sid, w in (("PDD-A", 6), ("PDD-B", 3)))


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


def _si(*projects: ProjectInput, engineers: tuple[EngineerInput, ...] = ENGINEERS) -> ScheduleInput:
    return ScheduleInput(
        projects=projects,
        engineers=engineers,
        chambers=(),
        current_week=CW,
        workflow_steps=TEMPLATE,
        lead_times=LEADS,
    )


def _both(si: ScheduleInput) -> dict[str, ProjectScheduleOutcome]:
    """Greedy and CP-SAT outcomes are identical; both pass every invariant."""

    g = run_greedy_sgs(si)
    assert validate_invariants(si, g) == ()
    c, info = run_cp_sat(si, deterministic_time=5.0, earliness_deterministic_time=2.0)
    assert validate_invariants(si, c, check_determinism=False) == ()
    assert check_i60_cp_sat_tail(si, c, info) == ()
    assert g.project_outcomes == c.project_outcomes
    return {o.project_id: o for o in g.project_outcomes}


def _greedy(si: ScheduleInput) -> dict[str, ProjectScheduleOutcome]:
    """Greedy only (the contract); every invariant holds."""

    g = run_greedy_sgs(si)
    assert validate_invariants(si, g) == ()
    return {o.project_id: o for o in g.project_outcomes}


def _rows(o: ProjectScheduleOutcome) -> dict[str, StepSchedule]:
    return {s.step_id: s for s in o.steps}


def _cells(o: ProjectScheduleOutcome) -> dict[str, tuple[object, ...]]:
    return {
        s.step_id: (s.start_week, s.end_week, s.assigned_engineer_id, s.leader_team)
        for s in o.steps
    }


TEAM_ACD = (("eng-a", 1.0), ("eng-c", 1.0), ("eng-d", 1.0))
TEAM_AC = (("eng-a", 1.0), ("eng-c", 1.0))


# --- R66-4: a team of 0 or 1 is today ------------------------------------------------


def test_no_team_is_the_single_leader_run_and_canonical_forms_omit_it() -> None:
    o = _both(_si(_project("p", leader_engineer_id="eng-b")))["p"]
    # ADR 0032 at FTE 0.5: A ceil(6 / 0.5) = 12 weeks, B 6.
    assert _cells(o) == {"PDD-A": (31, 42, "eng-b", None), "PDD-B": (43, 48, "eng-b", None)}
    si = _si(_project("p"))
    data = canonical_schedule_input_asdict(si)
    assert "leader_team" not in data["projects"][0]
    out = canonical_schedule_output_asdict(run_greedy_sgs(si))
    for step in out["project_outcomes"][0]["steps"]:
        assert "leader_team" not in step and "no_leader" not in step


def test_team_with_one_present_member_equals_that_single_leader() -> None:
    """eng-x is not in the input (inactive, I43): the team of (eng-b, eng-x)
    is booked exactly as eng-b alone; the rows carry no `leader_team`."""

    team = _both(_si(_project("p", "eng-b", "eng-x")))["p"]
    single = _both(_si(_project("p", leader_engineer_id="eng-b")))["p"]
    assert team == single


def test_canonical_input_keeps_a_set_team() -> None:
    data = canonical_schedule_input_asdict(_si(_project("p", "eng-a", "eng-c")))
    assert data["projects"][0]["leader_team"] == ("eng-a", "eng-c")


# --- Goldens (R66-5) ------------------------------------------------------------------


def test_golden_team_of_three_at_full_time_is_three_times_faster() -> None:
    """d = 6 at F = 3.0 -> 2 weeks (31..32); B: d = 3 -> 1 week (33)."""

    o = _both(_si(_project("p", "eng-a", "eng-c", "eng-d")))["p"]
    assert _cells(o) == {
        "PDD-A": (31, 32, "eng-a", TEAM_ACD),
        "PDD-B": (33, 33, "eng-a", TEAM_ACD),
    }
    assert [r.duration_weeks for r in o.steps] == [6, 3]  # effort, never the span
    assert o.end_week == 33 and not o.left_out


def test_golden_team_waits_for_a_member_held_by_a_higher_priority_project() -> None:
    """RE-BASELINED 2026-12-18 for ADR 0077 (R68-8 as ruled at P68-T02:
    scheduling key 2 is `schedules_first = is_vip OR multi_resource OR
    keep_first`). The P2 team (a, c, d) books 3 members, so it is
    multi-resource and now schedules first, ahead of the non-VIP P1 `hi`.

    Order diff (`scheduling_order`):
      before (P66): ("hi", "team", "lo")
      after (P68):  ("team", "hi", "lo")

    Cells diff:
      team: A 40..41, B 42  ->  A 31..32, B 33   (F = 3: ceil(6/3) = 2, ceil(3/3) = 1)
      hi:   A 31..36, B 37..39  ->  A 34..39, B 40..42   (waits for eng-c)
      lo:   A 31..36, B 37..39  ->  A 34..39, B 40..42   (waits for eng-d)

    Greedy now gives the same rows as CP-SAT's documented `_needs_greedy` walk
    (`test_cp_sat_fallback_lets_a_team_go_before_a_higher_priority_project`):
    the P65 limitation no longer differs from the live solver for this fixture."""

    si = _waiting_si()
    by = _greedy(si)
    assert run_greedy_sgs(si).scheduling_order == ("team", "hi", "lo")
    assert by["team"].multi_resource and not by["hi"].multi_resource
    assert _cells(by["team"]) == {
        "PDD-A": (31, 32, "eng-a", TEAM_ACD),
        "PDD-B": (33, 33, "eng-a", TEAM_ACD),
    }
    assert _cells(by["hi"]) == {"PDD-A": (34, 39, "eng-c", None), "PDD-B": (40, 42, "eng-c", None)}
    assert _cells(by["lo"]) == {"PDD-A": (34, 39, "eng-d", None), "PDD-B": (40, 42, "eng-d", None)}


def _waiting_si() -> ScheduleInput:
    return _si(
        _project("hi", leader_engineer_id="eng-c", priority="P1"),
        _project("team", "eng-a", "eng-c", "eng-d", priority="P2"),
        _project("lo", leader_engineer_id="eng-d", priority="P3"),
    )


def test_golden_team_placed_first_holds_its_members() -> None:
    """The P1 team (a, c) at F = 2: A 31..33, B 34..35. The P2 single eng-c
    project waits for the team: A 36..41, B 42..44."""

    by = _both(
        _si(
            _project("team", "eng-a", "eng-c", priority="P1"),
            _project("lo", leader_engineer_id="eng-c", priority="P2"),
        )
    )
    assert _cells(by["team"]) == {
        "PDD-A": (31, 33, "eng-a", TEAM_AC),
        "PDD-B": (34, 35, "eng-a", TEAM_AC),
    }
    assert _cells(by["lo"]) == {"PDD-A": (36, 41, "eng-c", None), "PDD-B": (42, 44, "eng-c", None)}


def test_golden_half_plus_full_time_team() -> None:
    """Main leader eng-b (0.5) + eng-a (1.0), F = 1.5 (exact): A ceil(6 /
    1.5) = 4 weeks (31..34), B ceil(3 / 1.5) = 2 weeks (35..36)."""

    o = _both(_si(_project("p", "eng-b", "eng-a")))["p"]
    team = (("eng-b", 0.5), ("eng-a", 1.0))
    assert _cells(o) == {"PDD-A": (31, 34, "eng-b", team), "PDD-B": (35, 36, "eng-b", team)}


def test_golden_frozen_team_row() -> None:
    """A frozen team project is not stretched (I10): from its locked start
    29, A 29..34 and B 35..37 book eng-a and eng-c every week. The
    non-frozen P1 single eng-c project waits for eng-c: A 38..43, B 44..46."""

    by = _both(
        _si(
            _project("f", "eng-a", "eng-c", frozen=True, actual_start_week=29, priority="P2"),
            _project("m", leader_engineer_id="eng-c", priority="P1"),
        )
    )
    assert _cells(by["f"]) == {
        "PDD-A": (29, 34, "eng-a", TEAM_AC),
        "PDD-B": (35, 37, "eng-a", TEAM_AC),
    }
    assert not by["f"].eng_conflict
    assert _cells(by["m"]) == {"PDD-A": (38, 43, "eng-c", None), "PDD-B": (44, 46, "eng-c", None)}


# --- Fixed placements (R66-7) -----------------------------------------------------------


def test_two_frozen_projects_sharing_a_member_flag_eng_conflict() -> None:
    by = _both(
        _si(
            _project("f1", "eng-a", "eng-c", frozen=True, actual_start_week=29),
            _project("f2", leader_engineer_id="eng-c", frozen=True, actual_start_week=30),
        )
    )
    assert by["f1"].eng_conflict and by["f2"].eng_conflict


def test_in_progress_tail_runs_at_the_team_rate() -> None:
    """A In Progress since 29 with 3 weeks left: the tail is ceil(3 / 2) = 2
    weeks (31..32), shown from 29; B ceil(3 / 2) = 2 weeks (33..34)."""

    p = _project(
        "p",
        "eng-a",
        "eng-c",
        step_progress=(
            progress(
                "PDD-A", "In Progress", percent_complete=50, actual_start_week=29,
                remaining_weeks_override=3,
            ),
        ),
    )  # fmt: skip
    o = _both(_si(p))["p"]
    assert _cells(o) == {"PDD-A": (29, 32, "eng-a", TEAM_AC), "PDD-B": (33, 34, "eng-a", TEAM_AC)}


def test_done_step_and_pin_book_every_member() -> None:
    """A Done 20..30 (history); B pinned to 40..41: both rows list the team,
    and the pin keeps eng-c busy so a P2 single eng-c project routes around
    it (A 31..36, B 37..39 fits before 40)."""

    p = _project(
        "p",
        "eng-a",
        "eng-c",
        step_progress=(
            progress(
                "PDD-A", "Done", percent_complete=100, actual_start_week=20, actual_end_week=30
            ),
        ),
        step_pins=(StepPinInput("PDD-B", 40, 41),),
    )
    by = _both(_si(p, _project("q", leader_engineer_id="eng-c", priority="P2")))
    assert _cells(by["p"]) == {
        "PDD-A": (20, 30, "eng-a", TEAM_AC),
        "PDD-B": (40, 41, "eng-a", TEAM_AC),
    }
    assert _rows(by["p"])["PDD-B"].pinned
    assert _cells(by["q"]) == {"PDD-A": (31, 36, "eng-c", None), "PDD-B": (37, 39, "eng-c", None)}


# --- Supply and member selection (R66-5 / R66-6) -----------------------------------------


def test_a_member_who_does_not_supply_delays_the_team() -> None:
    """eng-c does not supply in 31..32 (R38-1): the team starts at 33."""

    c_off = replace(ENG_C, inactive_weeks=((31, 32),))
    o = _both(_si(_project("p", "eng-a", "eng-c"), engineers=(ENG_A, c_off)))["p"]
    assert _cells(o) == {"PDD-A": (33, 35, "eng-a", TEAM_AC), "PDD-B": (36, 37, "eng-a", TEAM_AC)}


def test_member_at_fte_zero_is_left_out_of_the_rate_and_not_booked() -> None:
    o = _both(_si(_project("p", "eng-a", "eng-0")))["p"]
    assert _cells(o) == {"PDD-A": (31, 36, "eng-a", None), "PDD-B": (37, 39, "eng-a", None)}


def test_absent_main_leader_hands_the_row_to_the_next_member() -> None:
    o = _both(_si(_project("p", "eng-x", "eng-c", "eng-d")))["p"]
    team = (("eng-c", 1.0), ("eng-d", 1.0))
    assert _cells(o) == {"PDD-A": (31, 33, "eng-c", team), "PDD-B": (34, 35, "eng-c", team)}


def test_every_member_at_fte_zero_is_a_data_error() -> None:
    zero2 = replace(ENG_ZERO, engineer_id="eng-00")
    o = _both(_si(_project("p", "eng-0", "eng-00"), engineers=(*ENGINEERS, zero2)))["p"]
    assert o.data_error is not None and "every member of the leader team" in o.data_error


def test_no_present_member_is_left_out_no_leader() -> None:
    o = _both(_si(_project("p", "ghost-1", "ghost-2")))["p"]
    assert o.left_out and o.no_leader and o.steps == ()


@pytest.mark.parametrize(
    ("leader", "team"),
    [
        ("eng-a", ("eng-a",)),
        ("eng-a", ("eng-a", "eng-a")),
        ("eng-a", ("eng-c", "eng-a")),
        ("eng-a", ("eng-a", "")),
        ("e0", tuple(f"e{i}" for i in range(9))),
    ],
)
def test_malformed_team_is_rejected(leader: str, team: tuple[str, ...]) -> None:
    with pytest.raises(ValueError, match="leader_team"):
        run_greedy_sgs(_si(_project("p", leader_engineer_id=leader, leader_team=team)))


# --- I71 negative -------------------------------------------------------------------


def _tamper(out: ScheduleOutput, **changes: object) -> ScheduleOutput:
    o = out.project_outcomes[0]
    a = replace(o.steps[0], **changes)  # type: ignore[arg-type]
    return replace(out, project_outcomes=(replace(o, steps=(a, *o.steps[1:])),))


def _invariants(si: ScheduleInput, out: ScheduleOutput) -> set[str]:
    return {v.invariant for v in validate_invariants(si, out, check_determinism=False)}


def test_i71_flags_a_wrong_or_missing_team() -> None:
    si = _si(_project("p", "eng-a", "eng-c"))
    out = run_greedy_sgs(si)
    assert "I71" in _invariants(si, _tamper(out, leader_team=None))
    assert "I71" in _invariants(si, _tamper(out, leader_team=(("eng-a", 1.0), ("eng-d", 1.0))))
    assert "I71" in _invariants(si, _tamper(out, assigned_engineer_id="eng-c"))
    assert "I71" in _invariants(si, _tamper(out, no_leader=True))


def test_i71_flags_a_span_that_is_not_ceil_d_over_f() -> None:
    si = _si(_project("p", "eng-a", "eng-c"))
    out = run_greedy_sgs(si)
    assert "I71" in _invariants(si, _tamper(out, end_week=34))


def test_i71_flags_a_team_on_a_single_leader_project() -> None:
    si = _si(_project("p"))
    out = run_greedy_sgs(si)
    assert "I71" in _invariants(si, _tamper(out, leader_team=TEAM_AC))


def test_i1_reads_every_team_member() -> None:
    """Moving the P2 single eng-c project onto the team's weeks double books
    eng-c, a member that is not the team row's `assigned_engineer_id`."""

    si = _si(
        _project("p1", "eng-a", "eng-c"),
        _project("p2", leader_engineer_id="eng-c", priority="P2"),
    )
    out = run_greedy_sgs(si)
    assert validate_invariants(si, out, check_determinism=False) == ()
    p1, p2 = out.project_outcomes
    a2 = replace(p2.steps[0], start_week=31, end_week=36)
    bad = replace(out, project_outcomes=(p1, replace(p2, steps=(a2, *p2.steps[1:]))))
    assert "I1" in _invariants(si, bad)


# --- R66-8 / R66-9: effort split, demand, What-if, Monte Carlo, tails --------------------


def test_member_effort_shares() -> None:
    team = (("eng-b", 0.5), ("eng-a", 1.0), ("eng-0", 0.0))
    shares = dict(member_effort_shares(team, 6))
    assert shares == {"eng-b": Fraction(2), "eng-a": Fraction(4), "eng-0": Fraction(0)}
    assert dict(member_effort_shares(team, 6, equal=True)) == {
        "eng-b": Fraction(2),
        "eng-a": Fraction(2),
        "eng-0": Fraction(2),
    }
    assert member_effort_shares((("eng-0", 0.0),), 6) == ()
    assert sum(s for _e, s in member_effort_shares((("x", 0.7), ("y", 0.3)), 5)) == 5


def test_remaining_design_demand_is_split_by_fte() -> None:
    steps = (
        LiveStepRow("PDD-A", 1, "design", 6, None, None),
        LiveStepRow("PDD-B", 2, "design", 3, None, None),
    )

    def row(pid: str, **kw: object) -> LiveProjectRow:
        base: dict[str, object] = dict(
            project_id=pid,
            hub="R&D-Greece",
            capacity_hub="R&D-Greece",
            status="In Development",
            frozen=False,
            certification_testing_required=True,
            design_effort_weeks=None,
            lab_effort_weeks=None,
            steps=steps,
            priority="P1",
        )
        base.update(kw)
        return LiveProjectRow(**base)  # type: ignore[arg-type]

    demand = compute_remaining_design_demand_by_engineer(
        [
            row("t", leader_engineer_id="eng-b", leader_team=(("eng-b", 0.5), ("eng-a", 1.0))),
            row("s", leader_engineer_id="eng-c"),
            row("z", leader_engineer_id="eng-0", leader_team=(("eng-0", 0.0), ("eng-00", 0.0))),
            row("n", leader_engineer_id=None),
            row("q", leader_engineer_id="eng-d", priority="P4"),  # never scheduled (R42-6)
        ]
    )
    assert demand == {
        "eng-0": Fraction(9),  # no member > 0: the main leader takes it
        "eng-a": Fraction(6),  # 9 x 1.0 / 1.5
        "eng-b": Fraction(3),  # 9 x 0.5 / 1.5
        "eng-c": Fraction(9),
    }


def test_whatif_baseline_uses_the_main_leader_and_monte_carlo_keeps_the_team() -> None:
    si = _si(_project("p", "eng-a", "eng-c", "eng-d"))
    assert WhatIfBaseline(schedule=si).schedule.projects[0].leader_team == ()
    f = forecast_delivery(si, iterations=1, delay_perturbation=False, duration_perturbation=False)
    # The team's finish (33), not the single leader's (39).
    assert f.project_forecasts[0].completion_weeks == (33,)


def test_tail_flags_count_every_member() -> None:
    si = _si(_project("p", "eng-a", "eng-c"))
    _far, tails = tail_flags(si, run_greedy_sgs(si))
    assert {(t.engineer_id, t.leader_tail_week) for t in tails} == {("eng-a", 35), ("eng-c", 35)}


# --- CP-SAT documented path -------------------------------------------------------------


def test_cp_sat_walks_team_projects_before_the_model() -> None:
    si = _si(
        _project("t", "eng-a", "eng-c", priority="P1"),
        _project("m", leader_engineer_id="eng-c", priority="P2"),
    )
    out, info = run_cp_sat(si, deterministic_time=5.0, earliness_deterministic_time=2.0)
    assert "t" in info.pre_model_project_ids and "t" not in info.model_project_ids
    assert "m" in info.model_project_ids
    assert validate_invariants(si, out, check_determinism=False) == ()
    c = {o.project_id: o for o in out.project_outcomes}
    assert _cells(c["t"]) == {
        "PDD-A": (31, 33, "eng-a", TEAM_AC),
        "PDD-B": (34, 35, "eng-a", TEAM_AC),
    }
    assert _cells(c["m"]) == {"PDD-A": (36, 41, "eng-c", None), "PDD-B": (42, 44, "eng-c", None)}


def test_cp_sat_fallback_lets_a_team_go_before_a_higher_priority_project() -> None:
    """Known, documented CP-SAT limitation (P65 gate condition, carried
    forward by ADR 0075: fix before any CP-SAT run is activated, OQ #10). A
    team project is walked with the greedy code before the model, so in
    CP-SAT the P2 team books its members first (31..33) and the modelled P1
    `hi` / P3 `lo` start after it (34..42). Since ADR 0077 (R68-8, key 2) the
    team is multi-resource and greedy schedules it first too, so for this
    fixture the two solvers agree. Both outputs satisfy every invariant."""

    si = _waiting_si()
    out, _info = run_cp_sat(si, deterministic_time=5.0, earliness_deterministic_time=2.0)
    assert validate_invariants(si, out, check_determinism=False) == ()
    c = {o.project_id: o for o in out.project_outcomes}
    assert _cells(c["team"]) == {
        "PDD-A": (31, 32, "eng-a", TEAM_ACD),
        "PDD-B": (33, 33, "eng-a", TEAM_ACD),
    }
    assert _cells(c["hi"]) == {"PDD-A": (34, 39, "eng-c", None), "PDD-B": (40, 42, "eng-c", None)}
