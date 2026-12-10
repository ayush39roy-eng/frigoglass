"""P65-T02 golden files — several leaders by week range (ADR 0074; DOMAIN_RULES
"Several leaders by week range", R65-4 ... R65-10, I70).

Every expected week is hand-derived from R65-5: a design step placed at start
`s` occupies `s, s+1, ...` and is done at the first week where the summed FTE
of the covering leaders reaches its effort; every week must be covered by a
leader who is free, active and at FTE > 0, else the next start is tried.

The fixture workflow is a two-step design chain (`PDD-A` 4 weeks, `PDD-B` 2
weeks), so each week below can be checked by hand. Current week 31.

Every run is checked by `validate_invariants` (I1 per segment, I21 per-week
spans, I70), and greedy == CP-SAT (CP-SAT walks a project with a leader
schedule with the shared greedy code before the model: documented path).
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from scheduling import (
    EngineerInput,
    LeaderSpan,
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
    run_cp_sat,
    run_greedy_sgs,
    validate_invariants,
)
from scheduling.delivery import outcome_left_out_reason
from scheduling.invariants import check_i60_cp_sat_tail
from scheduling.monte_carlo import forecast_delivery
from scheduling.whatif import WhatIfBaseline
from tests.scheduling._fixtures import progress

CW = 31

ENG_A = EngineerInput("eng-a", "A", "R&D-Greece", ("A+", "A", "B", "C"))
ENG_B = EngineerInput("eng-b", "B", "R&D-Greece", ("A+", "A", "B", "C"), fte=0.5)
ENG_C = EngineerInput("eng-c", "C", "R&D-Greece", ("A+", "A", "B", "C"))
ENG_ZERO = EngineerInput("eng-0", "Zero", "R&D-Greece", ("A+", "A", "B", "C"), fte=0.0)

TEMPLATE = (
    WorkflowStepTemplate("PDD", "PDD-A", "A", "Design A", "design", 1, ()),
    WorkflowStepTemplate("PDD", "PDD-B", "B", "Design B", "design", 2, ("PDD-A",)),
)
LEADS = tuple(
    LeadTime("PDD", c, sid, w)
    for c in ("A+", "A", "B", "C")
    for sid, w in (("PDD-A", 4), ("PDD-B", 2))
)


def _span(eid: str, a: int, b: int | None = None) -> LeaderSpan:
    return LeaderSpan(eid, a, b)


def _project(pid: str = "p", *spans: LeaderSpan, **kw: object) -> ProjectInput:
    base: dict[str, object] = dict(
        project_id=pid,
        name=pid,
        hub="R&D-Greece",
        status="In Development",
        category="A",
        priority="P1",
        frozen=False,
        leader_engineer_id=spans[0].engineer_id if spans else "eng-a",
        leader_schedule=tuple(spans),
    )
    base.update(kw)
    return ProjectInput(**base)  # type: ignore[arg-type]


def _si(
    *projects: ProjectInput, engineers: tuple[EngineerInput, ...] | None = None
) -> ScheduleInput:
    return ScheduleInput(
        projects=projects,
        engineers=engineers or (ENG_A, ENG_B, ENG_C, ENG_ZERO),
        chambers=(),
        current_week=CW,
        workflow_steps=TEMPLATE,
        lead_times=LEADS,
    )


def _both(si: ScheduleInput) -> dict[str, ProjectScheduleOutcome]:
    """Greedy and CP-SAT outcomes are identical; both pass every invariant."""

    g = run_greedy_sgs(si)
    assert validate_invariants(si, g) == ()
    c, _info = run_cp_sat(si, deterministic_time=5.0, earliness_deterministic_time=2.0)
    assert validate_invariants(si, c, check_determinism=False) == ()
    assert g.project_outcomes == c.project_outcomes
    return {o.project_id: o for o in g.project_outcomes}


def _rows(o: ProjectScheduleOutcome) -> dict[str, StepSchedule]:
    return {s.step_id: s for s in o.steps}


def _cells(o: ProjectScheduleOutcome) -> dict[str, tuple[object, ...]]:
    return {
        s.step_id: (s.start_week, s.end_week, s.assigned_engineer_id, s.leader_segments)
        for s in o.steps
    }


# --- R65-4: no schedule = today ----------------------------------------------------


def test_one_leader_schedule_equals_the_single_leader_run() -> None:
    """A schedule whose one open row is the single leader gives the same rows
    as no schedule (ADR 0032 `ceil(d / fte)` at FTE 0.5: A 8 weeks, B 4)."""

    plain = _both(_si(_project("p", leader_engineer_id="eng-b", leader_schedule=())))["p"]
    sched = _both(_si(_project("p", _span("eng-b", 1))))["p"]
    assert sched == plain
    assert _cells(sched) == {"PDD-A": (31, 38, "eng-b", None), "PDD-B": (39, 42, "eng-b", None)}


def test_empty_schedule_is_omitted_from_the_canonical_forms() -> None:
    si = _si(_project("p", leader_schedule=()))
    data = canonical_schedule_input_asdict(si)
    assert "leader_schedule" not in data["projects"][0]
    assert all("inactive_weeks" not in e for e in data["engineers"])
    out = canonical_schedule_output_asdict(run_greedy_sgs(si))
    for step in out["project_outcomes"][0]["steps"]:
        assert "leader_segments" not in step and "no_leader" not in step


# --- Goldens -----------------------------------------------------------------------


def test_handover_mid_step_a_then_b_at_half_speed() -> None:
    """eng-a (1.0) leads 31-32, eng-b (0.5) from 33. A (4 weeks): 31 → 1,
    32 → 2, 33 → 2.5, 34 → 3, 35 → 3.5, 36 → 4: ends 36. B (2) by eng-b
    alone: 37..40."""

    o = _both(_si(_project("p", _span("eng-a", 1, 32), _span("eng-b", 33))))["p"]
    assert _cells(o) == {
        "PDD-A": (31, 36, "eng-a", (("eng-a", 31, 32), ("eng-b", 33, 36))),
        "PDD-B": (37, 40, "eng-b", None),
    }
    assert not o.left_out and not any(s.no_leader for s in o.steps)


def test_gap_between_rows_waits_for_the_next_row() -> None:
    """eng-a 31, nobody 32-35, eng-a again from 36. A cannot span the gap, so
    it starts when the next row starts: 36..39, B 40..41."""

    o = _both(_si(_project("p", _span("eng-a", 1, 31), _span("eng-a", 36))))["p"]
    assert _cells(o) == {
        "PDD-A": (36, 39, "eng-a", None),
        "PDD-B": (40, 41, "eng-a", None),
    }


def test_gap_after_a_closed_row_is_used_by_a_short_step() -> None:
    """eng-a 31-34, gap 35-36, eng-c from 37. A fits before the gap (31-34);
    B (2) would cross the gap at 35, so it waits for eng-c: 37..38."""

    o = _both(_si(_project("p", _span("eng-a", 1, 34), _span("eng-c", 37))))["p"]
    assert _cells(o) == {
        "PDD-A": (31, 34, "eng-a", None),
        "PDD-B": (37, 38, "eng-c", None),
    }


def test_open_last_row_and_a_closed_schedule_that_runs_out() -> None:
    """Open last row: eng-c takes over from 33 forever. A closed schedule
    (eng-a 31-35 only) leaves B (35-36) no covering leader: LEFT_OUT
    `no_leader`."""

    o = _both(_si(_project("p", _span("eng-a", 1, 32), _span("eng-c", 33))))["p"]
    assert _cells(o) == {
        "PDD-A": (31, 34, "eng-a", (("eng-a", 31, 32), ("eng-c", 33, 34))),
        "PDD-B": (35, 36, "eng-c", None),
    }
    short = _both(_si(_project("p", _span("eng-a", 1, 35))))["p"]
    assert short.left_out and short.no_leader
    assert outcome_left_out_reason(short) == "no_leader"
    assert _cells(short) == {"PDD-A": (31, 34, "eng-a", None)}


def test_two_projects_sharing_a_leader_are_serialised() -> None:
    """Both led by eng-a in the same weeks (I1): p1 (P1) takes 31-36, p2
    waits: A 37..40, B 41..42."""

    by = _both(
        _si(
            _project("p1", _span("eng-a", 1), priority="P1"),
            _project("p2", _span("eng-a", 1), priority="P2"),
        )
    )
    assert _cells(by["p1"]) == {"PDD-A": (31, 34, "eng-a", None), "PDD-B": (35, 36, "eng-a", None)}
    assert _cells(by["p2"]) == {"PDD-A": (37, 40, "eng-a", None), "PDD-B": (41, 42, "eng-a", None)}


def test_shared_leader_with_a_handover_to_a_free_engineer() -> None:
    """p2 hands over from eng-a (busy with p1 until 36) to eng-c at 33: A
    cannot start in 31-32 (eng-a busy), so it starts at 33 with eng-c."""

    by = _both(
        _si(
            _project("p1", _span("eng-a", 1), priority="P1"),
            _project("p2", _span("eng-a", 1, 32), _span("eng-c", 33), priority="P2"),
        )
    )
    assert _cells(by["p2"]) == {"PDD-A": (33, 36, "eng-c", None), "PDD-B": (37, 38, "eng-c", None)}


def test_leader_deactivated_during_their_row() -> None:
    """eng-a leads from 31 but is inactive 33-34 (reactivated 35). A needs 4
    clean weeks: 31-32 are too few, so it runs 35..38; B 39..40."""

    eng_a = replace(ENG_A, inactive_weeks=((33, 34),))
    o = _both(_si(_project("p", _span("eng-a", 1)), engineers=(eng_a, ENG_C)))["p"]
    assert _cells(o) == {
        "PDD-A": (35, 38, "eng-a", None),
        "PDD-B": (39, 40, "eng-a", None),
    }


def test_leader_deactivated_for_good_is_left_out_beyond_the_horizon() -> None:
    """Deactivated from 33 with an open row: the weeks are covered but never
    usable, so no start fits before the horizon (not `no_leader`)."""

    eng_a = replace(ENG_A, inactive_weeks=((33, None),))
    o = _both(_si(_project("p", _span("eng-a", 1)), engineers=(eng_a, ENG_C)))["p"]
    assert o.left_out and not o.no_leader
    assert outcome_left_out_reason(o) == "beyond_horizon"


def test_frozen_project_with_a_gap_week() -> None:
    """Frozen at 20 (not stretched): A 20..23, B 24..25. eng-a 1-21, nobody
    22, eng-c from 23: A books eng-a 20-21 and eng-c 23, week 22 books nobody
    and the row is flagged `no_leader`; B is all eng-c."""

    p = _project("p", _span("eng-a", 1, 21), _span("eng-c", 23), frozen=True, actual_start_week=20)
    o = _both(_si(p))["p"]
    rows = _rows(o)
    assert _cells(o) == {
        "PDD-A": (20, 23, "eng-a", (("eng-a", 20, 21), ("eng-c", 23, 23))),
        "PDD-B": (24, 25, "eng-c", None),
    }
    assert rows["PDD-A"].no_leader and not rows["PDD-B"].no_leader
    assert not o.left_out and not o.no_leader


def test_frozen_project_booking_conflicts_with_a_scheduled_leader() -> None:
    """The frozen project books eng-c 23-25; a P1 project led by eng-c from
    31 is unaffected, one led by eng-c from 24 waits until 26."""

    frozen = _project(
        "f", _span("eng-a", 1, 21), _span("eng-c", 23), frozen=True, actual_start_week=20
    )
    later = _project("q", _span("eng-c", 24), priority="P1", actual_start_week=24)
    by = _both(_si(frozen, later))
    assert _cells(by["q"])["PDD-A"][:2] == (31, 34)


# --- Fixed placements: tails, Done, pins --------------------------------------------


def test_in_progress_tail_crosses_a_handover() -> None:
    """A In Progress since 29, 50 % done: remaining 2. Tail from 31: eng-a
    (1.0) 31 → 1, eng-b (0.5) 32 → 1.5, 33 → 2: ends 33. Shown from 29."""

    p = _project(
        "p",
        _span("eng-a", 1, 31),
        _span("eng-b", 32),
        step_progress=(
            progress("PDD-A", "In Progress", percent_complete=50, actual_start_week=29),
        ),
    )
    o = _both(_si(p))["p"]
    assert _cells(o)["PDD-A"] == (29, 33, "eng-a", (("eng-a", 29, 31), ("eng-b", 32, 33)))
    assert _cells(o)["PDD-B"] == (34, 37, "eng-b", None)


def test_in_progress_tail_with_no_covering_leader_is_left_out_no_leader() -> None:
    p = _project(
        "p",
        _span("eng-a", 1, 30),
        step_progress=(
            progress("PDD-A", "In Progress", percent_complete=50, actual_start_week=29),
        ),
    )
    o = _both(_si(p))["p"]
    assert o.left_out and o.no_leader


def test_done_step_and_pin_book_the_leader_per_week() -> None:
    """A Done 20-30 (history before the schedule's eng-c row is not
    flagged); B pinned to 33-35 across a handover eng-a → eng-c at 34."""

    p = _project(
        "p",
        _span("eng-a", 25, 33),
        _span("eng-c", 34),
        step_progress=(
            progress(
                "PDD-A", "Done", percent_complete=100, actual_start_week=20, actual_end_week=30
            ),
        ),
        step_pins=(StepPinInput("PDD-B", 33, 35),),
    )
    o = _both(_si(p))["p"]
    rows = _rows(o)
    assert _cells(o)["PDD-A"] == (20, 30, None, (("eng-a", 25, 30),))
    assert not rows["PDD-A"].no_leader  # its uncovered weeks are history (< cw)
    assert _cells(o)["PDD-B"] == (33, 35, "eng-a", (("eng-a", 33, 33), ("eng-c", 34, 35)))
    assert rows["PDD-B"].pinned


# --- Errors -------------------------------------------------------------------------


def test_every_leader_at_fte_zero_is_a_data_error() -> None:
    o = _both(_si(_project("p", _span("eng-0", 1))))["p"]
    assert o.data_error is not None and "every leader" in o.data_error
    # One usable leader is enough: the FTE-0 row's weeks are just unusable.
    ok = _both(_si(_project("p", _span("eng-0", 1, 32), _span("eng-a", 33))))["p"]
    assert _cells(ok)["PDD-A"] == (33, 36, "eng-a", None)


def test_no_resolvable_leader_is_no_leader() -> None:
    o = _both(_si(_project("p", _span("ghost", 1))))["p"]
    assert o.left_out and o.no_leader and o.steps == ()


@pytest.mark.parametrize(
    "spans",
    [
        (LeaderSpan("eng-a", 10, 5),),
        (LeaderSpan("eng-a", 1, None), LeaderSpan("eng-c", 40, None)),
        (LeaderSpan("eng-a", 1, 20), LeaderSpan("eng-c", 20, None)),
        (LeaderSpan("eng-c", 30, None), LeaderSpan("eng-a", 1, 20)),
        (LeaderSpan("eng-a", 0, 5),),
    ],
)
def test_malformed_schedule_is_rejected(spans: tuple[LeaderSpan, ...]) -> None:
    with pytest.raises(ValueError, match="leader"):
        run_greedy_sgs(_si(_project("p", leader_schedule=spans)))


# --- I70 negative -------------------------------------------------------------------


def _tamper(out: ScheduleOutput, **changes: object) -> ScheduleOutput:
    o = out.project_outcomes[0]
    a = replace(o.steps[0], **changes)  # type: ignore[arg-type]
    return replace(out, project_outcomes=(replace(o, steps=(a, *o.steps[1:])),))


def test_i70_flags_a_wrong_leader_per_week() -> None:
    si = _si(_project("p", _span("eng-a", 1, 32), _span("eng-b", 33)))
    out = run_greedy_sgs(si)
    bad = _tamper(out, leader_segments=None)
    assert {v.invariant for v in validate_invariants(si, bad, check_determinism=False)} >= {"I70"}
    bad = _tamper(out, no_leader=True)
    assert "I70" in {v.invariant for v in validate_invariants(si, bad, check_determinism=False)}


def test_i70_flags_segments_on_a_project_without_a_schedule() -> None:
    si = _si(_project("p", leader_schedule=()))
    out = run_greedy_sgs(si)
    bad = _tamper(out, leader_segments=(("eng-a", 31, 34),))
    assert "I70" in {v.invariant for v in validate_invariants(si, bad, check_determinism=False)}


def test_i1_reads_segments() -> None:
    """Two projects booking eng-b in the same week through a segment is an
    I1 violation even though neither row's `assigned_engineer_id` is eng-b."""

    si = _si(
        _project("p1", _span("eng-a", 1, 32), _span("eng-b", 33)),
        _project("p2", _span("eng-c", 1, 32), _span("eng-b", 33), priority="P2"),
    )
    out = run_greedy_sgs(si)
    assert validate_invariants(si, out, check_determinism=False) == ()
    p1, p2 = out.project_outcomes
    a2 = replace(
        p2.steps[0],
        start_week=31,
        end_week=36,
        leader_segments=(("eng-c", 31, 32), ("eng-b", 33, 36)),
    )
    bad = replace(out, project_outcomes=(p1, replace(p2, steps=(a2, *p2.steps[1:]))))
    assert "I1" in {v.invariant for v in validate_invariants(si, bad, check_determinism=False)}


# --- R65-10: What-if and Monte Carlo ignore schedules ---------------------------------


def test_whatif_baseline_and_monte_carlo_ignore_schedules() -> None:
    si = _si(_project("p", _span("eng-a", 1, 32), _span("eng-b", 33)))
    assert WhatIfBaseline(schedule=si).schedule.projects[0].leader_schedule == ()
    f = forecast_delivery(si, iterations=1, delay_perturbation=False, duration_perturbation=False)
    single = forecast_delivery(
        replace(si, projects=(replace(si.projects[0], leader_schedule=()),)),
        iterations=1,
        delay_perturbation=False,
        duration_perturbation=False,
    )
    assert f == single


# --- CP-SAT documented path -------------------------------------------------------------


def test_cp_sat_walks_scheduled_projects_before_the_model() -> None:
    """A project with a leader schedule is never a model variable: CP-SAT
    walks it with the shared greedy code before the model (`_needs_greedy`),
    so its rows equal greedy's when nothing walked earlier competes. A
    single-leader project sharing the same engineer is modelled and routes
    around it; every invariant and I60 hold."""

    si = _si(
        _project("s", _span("eng-a", 1, 32), _span("eng-c", 33), priority="P1"),
        _project("m", leader_engineer_id="eng-c", leader_schedule=(), priority="P2"),
    )
    out, info = run_cp_sat(si, deterministic_time=5.0, earliness_deterministic_time=2.0)
    assert "s" in info.pre_model_project_ids and "s" not in info.model_project_ids
    assert "m" in info.model_project_ids
    assert validate_invariants(si, out, check_determinism=False) == ()
    assert check_i60_cp_sat_tail(si, out, info) == ()
    g = {o.project_id: o for o in run_greedy_sgs(si).project_outcomes}
    c = {o.project_id: o for o in out.project_outcomes}
    assert c["s"] == g["s"]
    assert _cells(c["s"]) == {
        "PDD-A": (31, 34, "eng-a", (("eng-a", 31, 32), ("eng-c", 33, 34))),
        "PDD-B": (35, 36, "eng-c", None),
    }
