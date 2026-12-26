"""P69-T02 goldens: project-only steps (ADR 0078 as ruled at P68-T02;
DOMAIN_RULES "Project-only steps", R69-2 ... R69-10, I74).

Fixture workflow, current week 31, category A:

    PDD-A design 6  ->  PDD-B design 3  ->  PDD-L lab 4

`ch-1` (Greece, 1 platform) allows PDD-L. `ch-2` (Greece, 1 platform) allows
nothing. With no project-only step, the single-leader project runs
A 31..36, B 37..39, L 40..43 (ch-1).

These are goldens 5-8 of the ruling's list. Goldens 1-4 and 9 are in
`test_p68_step_helpers.py`. Every expected week below is worked out by hand
from R69-6 (the project's DAG, Kahn's order with ties broken by (row order,
step_id)) and R69-7 (scheduled by kind). Every run passes
`validate_invariants`.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

import domain_constants
from scheduling import (
    ChamberInput,
    EngineerInput,
    LeadTime,
    ProjectInput,
    ProjectScheduleOutcome,
    ProjectStepInput,
    ScheduleInput,
    StepHelperBooking,
    StepHelperInput,
    StepPinInput,
    StepSchedule,
    StepTimingInput,
    WorkflowStepTemplate,
    canonical_schedule_input_asdict,
    chambers_with_project_steps,
    is_project_step_id,
    run_cp_sat,
    run_greedy_sgs,
    validate_invariants,
)
from scheduling.demand import LiveProjectRow, LiveStepRow, check_i33_step_exclusion
from scheduling.monte_carlo import forecast_delivery
from scheduling.project_steps import project_workflow, table_lead_weeks
from scheduling.whatif import WhatIfBaseline
from scheduling.workflow import build_workflows
from tests.scheduling._fixtures import progress

CW = 31
CATS = ("A+", "A", "B", "C")
ENGINEERS = tuple(EngineerInput(e, e, "R&D-Greece", CATS, 1.0) for e in ("eng-a", "eng-c", "eng-h"))
CHAMBERS = (
    ChamberInput("ch-1", "CH1", "Greece", 1, ("PDD-L",)),
    ChamberInput("ch-2", "CH2", "Greece", 1, ()),
)
TEMPLATE = (
    WorkflowStepTemplate("PDD", "PDD-A", "A", "Design A", "design", 1, ()),
    WorkflowStepTemplate("PDD", "PDD-B", "B", "Design B", "design", 2, ("PDD-A",)),
    WorkflowStepTemplate("PDD", "PDD-L", "L", "Lab", "lab", 3, ("PDD-B",)),
)
LEADS = tuple(
    LeadTime("PDD", c, sid, w)
    for c in CATS
    for sid, w in (("PDD-A", 6), ("PDD-B", 3), ("PDD-L", 4))
)


def _ps(
    sid: str,
    kind: str,
    preds: tuple[str, ...],
    succs: tuple[str, ...] = (),
    chambers: tuple[str, ...] = (),
) -> ProjectStepInput:
    return ProjectStepInput(sid, sid.replace("-", ""), kind, preds, succs, chambers)


def _weeks(sid: str, weeks: int, **kw: object) -> StepTimingInput:
    base: dict[str, object] = dict(
        step_id=sid, duration_override_weeks=None, start_not_before_week=None, lead_weeks=weeks
    )
    base.update(kw)
    return StepTimingInput(**base)  # type: ignore[arg-type]


def _project(pid: str = "p", **kw: object) -> ProjectInput:
    base: dict[str, object] = dict(
        project_id=pid,
        name=pid,
        hub="R&D-Greece",
        status="In Development",
        category="A",
        priority="P1",
        frozen=False,
        leader_engineer_id="eng-a",
    )
    base.update(kw)
    return ProjectInput(**base)  # type: ignore[arg-type]


def _with_ps(
    pid: str,
    steps: tuple[ProjectStepInput, ...],
    order: tuple[str, ...],
    timing: tuple[StepTimingInput, ...],
    **kw: object,
) -> ProjectInput:
    return _project(pid, extra_steps=steps, step_order=order, step_timing=timing, **kw)


def _si(*projects: ProjectInput, **kw: object) -> ScheduleInput:
    base: dict[str, object] = dict(
        projects=projects,
        engineers=ENGINEERS,
        chambers=CHAMBERS,
        current_week=CW,
        workflow_steps=TEMPLATE,
        lead_times=LEADS,
    )
    base.update(kw)
    return ScheduleInput(**base)  # type: ignore[arg-type]


def _greedy(si: ScheduleInput) -> dict[str, ProjectScheduleOutcome]:
    out = run_greedy_sgs(si)
    assert validate_invariants(si, out) == ()
    return {o.project_id: o for o in out.project_outcomes}


def _rows(o: ProjectScheduleOutcome) -> dict[str, StepSchedule]:
    return {s.step_id: s for s in o.steps}


def _cells(o: ProjectScheduleOutcome) -> dict[str, tuple[int, int, int, str | None, bool]]:
    return {
        s.step_id: (
            s.sequence_order,
            s.start_week,
            s.end_week,
            s.assigned_engineer_id or s.assigned_chamber_id,
            s.skipped,
        )
        for s in o.steps
    }


BASE = {
    "PDD-A": (1, 31, 36, "eng-a", False),
    "PDD-B": (2, 37, 39, "eng-a", False),
    "PDD-L": (3, 40, 43, "ch-1", False),
}


def test_the_fixture_without_project_steps() -> None:
    assert _cells(_greedy(_si(_project()))["p"]) == BASE


# --- I74(e): no change without the feature ---------------------------------------------------


def test_a_project_without_project_steps_takes_the_workflow_as_is() -> None:
    wf = build_workflows(TEMPLATE)["PDD"]
    assert project_workflow(_project(), wf) == (wf, None)
    assert chambers_with_project_steps(CHAMBERS, (_project(),)) == CHAMBERS
    data = canonical_schedule_input_asdict(_si(_project()))["projects"][0]
    assert "extra_steps" not in data and "step_order" not in data


def test_domain_constants_keeps_project_steps_out_of_the_effort_split() -> None:
    """R69-5 / I74(b): `is_added_step_id` is true for a PS id, so every
    backend caller that keeps added steps out of the R2 split keeps PS steps
    out too."""

    for sid in ("PS-1", "PS-42", "PS-9999999"):
        assert domain_constants.is_added_step_id(sid) and is_project_step_id(sid)
        assert domain_constants.is_project_step_id(sid)
    for sid in ("PS-0", "PS-01", "PS-12345678", "PS-", "ps-1", "PS-1a", "PDD-A"):
        assert not domain_constants.is_project_step_id(sid) and not is_project_step_id(sid)
    assert domain_constants.is_added_step_id("PDD-O")
    assert not domain_constants.is_added_step_id("PDD-A")


# --- Golden 5: a 0-week PS step changes nothing (I74(a)) --------------------------------------


def test_golden_5_zero_week_project_step_changes_nothing() -> None:
    """PS-1 (design, 0 weeks) after PDD-A, before PDD-B (the default
    precedence), in row 2. Each existing step keeps its weeks, engineer and
    chamber. B and L move one row down (sequence_order +1). PS-1 is a
    skipped row at max(predecessor end) = 36. The other project is
    byte-identical."""

    other = _project("o", leader_engineer_id="eng-c", priority="P2")
    before = _greedy(_si(_project(), other))
    p = _with_ps(
        "p",
        (_ps("PS-1", "design", ("PDD-A",), ("PDD-B",)),),
        ("PDD-A", "PS-1", "PDD-B", "PDD-L"),
        (_weeks("PS-1", 0),),
    )
    after = _greedy(_si(p, other))
    assert _cells(after["p"]) == {
        "PDD-A": (1, 31, 36, "eng-a", False),
        "PS-1": (2, 36, 36, None, True),
        "PDD-B": (3, 37, 39, "eng-a", False),
        "PDD-L": (4, 40, 43, "ch-1", False),
    }
    assert _rows(after["p"])["PS-1"].duration_weeks == 0
    assert after["o"] == before["o"]
    assert after["p"].end_week == before["p"].end_week
    assert after["p"].within_year == before["p"].within_year


# --- Golden 6: a PS design step with weeks > 0 --------------------------------------------------


def _design_ps(weeks: int = 2, **timing: object) -> ProjectInput:
    return _with_ps(
        "p",
        (_ps("PS-1", "design", ("PDD-A",), ("PDD-B",)),),
        ("PDD-A", "PS-1", "PDD-B", "PDD-L"),
        (_weeks("PS-1", weeks, **timing),),
    )


def test_golden_6_project_design_step_books_the_leader() -> None:
    """PS-1 (design, 2 weeks) between A and B: A 31..36, PS-1 37..38 (eng-a),
    B 39..41, L 42..45 (ch-1). Its length comes from `lead_weeks`. The table
    is never read for it (I74(c))."""

    o = _greedy(_si(_design_ps()))["p"]
    assert _cells(o) == {
        "PDD-A": (1, 31, 36, "eng-a", False),
        "PS-1": (2, 37, 38, "eng-a", False),
        "PDD-B": (3, 39, 41, "eng-a", False),
        "PDD-L": (4, 42, 45, "ch-1", False),
    }
    assert o.end_week == 45
    assert table_lead_weeks(_design_ps(), "PS-1", {("PDD", "A", "PS-1"): 9}) is None


def test_project_design_step_takes_timing_pins_and_helpers() -> None:
    # Earliest start 40: PS-1 40..41, B 42..44, L 45..48.
    floored = _greedy(_si(_design_ps(start_not_before_week=40)))["p"]
    assert (_rows(floored)["PS-1"].start_week, _rows(floored)["PDD-B"].start_week) == (40, 42)
    # A pin on PS-1 (R40): 44..45, B 46..48.
    pinned = replace(_design_ps(), step_pins=(StepPinInput("PS-1", 44, 45),))
    pr = _rows(_greedy(_si(pinned))["p"])
    assert (pr["PS-1"].start_week, pr["PS-1"].end_week, pr["PS-1"].pinned) == (44, 45, True)
    assert pr["PDD-B"].start_week == 46
    # A helper on the PS design step (R69-7: design may take helpers). PS-1 is
    # 4 weeks with eng-h for 5 days. D + min(D, 1) >= 4 gives D = 3, so PS-1 is
    # 37..39 and eng-h is booked for 1 week. Effort 4*1/4 = 1.0.
    helped = replace(
        _design_ps(weeks=4),
        step_helpers=(StepHelperInput("PS-1", "eng-h", 5, CW),),
    )
    by = _greedy(_si(helped))
    hr = _rows(by["p"])["PS-1"]
    assert (hr.start_week, hr.end_week) == (37, 39)
    assert hr.helpers == (StepHelperBooking("eng-h", 1.0, 37, 1, 1.0),)
    assert by["p"].multi_resource


def test_progress_on_a_project_step_is_honoured() -> None:
    """A was done 20..25 and PS-1 was done 26..27. B starts at the current
    week: 31..33, then L 34..37."""

    p = replace(
        _design_ps(),
        actual_start_week=20,
        step_progress=(
            progress(
                "PDD-A", "Done", percent_complete=100, actual_start_week=20, actual_end_week=25
            ),
            progress(
                "PS-1", "Done", percent_complete=100, actual_start_week=26, actual_end_week=27
            ),
        ),
    )
    c = _cells(_greedy(_si(p))["p"])
    assert c["PS-1"][1:3] == (26, 27)
    assert c["PDD-B"][1:3] == (31, 33) and c["PDD-L"][1:3] == (34, 37)


def test_blocked_project_step_holds_its_successors() -> None:
    """The Blocked hold works on the project DAG. PS-1 has been Blocked since
    26, so its row is held 26..30 (cw - 1) and books nothing. Its successors B
    and L are held at 30 with nothing booked. This is the same form as a
    Blocked workflow step (A Blocked: A 26..30, B and L at 30)."""

    p = replace(
        _design_ps(),
        actual_start_week=20,
        step_progress=(
            progress(
                "PDD-A", "Done", percent_complete=100, actual_start_week=20, actual_end_week=25
            ),
            progress("PS-1", "Blocked", percent_complete=10, actual_start_week=26),
        ),
    )
    o = _greedy(_si(p))["p"]
    assert _cells(o) == {
        "PDD-A": (1, 20, 25, "eng-a", False),
        "PS-1": (2, 26, 30, None, False),
        "PDD-B": (3, 30, 30, None, False),
        "PDD-L": (4, 30, 30, None, False),
    }
    plain = replace(
        _project(),
        actual_start_week=20,
        step_progress=(progress("PDD-A", "Blocked", percent_complete=10, actual_start_week=26),),
    )
    assert _cells(_greedy(_si(plain))["p"]) == {
        "PDD-A": (1, 26, 30, None, False),
        "PDD-B": (2, 30, 30, None, False),
        "PDD-L": (3, 30, 30, None, False),
    }


# --- Golden 7: a PS lab step with chamber_ids ---------------------------------------------------


def _lab_ps(chambers: tuple[str, ...] = ("ch-2",), **kw: object) -> ProjectInput:
    return _with_ps(
        "p",
        (_ps("PS-1", "lab", ("PDD-B",), ("PDD-L",), chambers),),
        ("PDD-A", "PDD-B", "PS-1", "PDD-L"),
        (_weeks("PS-1", 2),),
        **kw,
    )


def test_golden_7_project_lab_step_uses_its_chamber_ids() -> None:
    """PS-1 (lab, 2 weeks) after B and before L, with `chamber_ids = (ch-2,)`.
    ch-2 allows nothing in the stored row. Only the run input's
    `allowed_stages` gain PS-1 (R69-7), so the run gives A 31..36, B 37..39,
    PS-1 40..41 (ch-2), L 42..45 (ch-1). The chamber rows in the input are
    unchanged."""

    si = _si(_lab_ps())
    o = _greedy(si)["p"]
    assert _cells(o) == {
        "PDD-A": (1, 31, 36, "eng-a", False),
        "PDD-B": (2, 37, 39, "eng-a", False),
        "PS-1": (3, 40, 41, "ch-2", False),
        "PDD-L": (4, 42, 45, "ch-1", False),
    }
    assert si.chambers == CHAMBERS and si.chambers[1].allowed_stages == ()
    widened = chambers_with_project_steps(si.chambers, si.projects)
    assert widened[1].allowed_stages == ("PS-1",) and widened[0] == CHAMBERS[0]
    # An unknown chamber id is ignored.
    assert chambers_with_project_steps(CHAMBERS, (_lab_ps(("ch-x",)),)) == CHAMBERS


def test_project_lab_step_is_skipped_with_certification_off() -> None:
    """R62-2 / R69-7: with certification off, a full-room PS lab step is
    skipped, and so is the workflow's own lab step."""

    o = _greedy(_si(_lab_ps(certification_testing_required=False)))["p"]
    c = _cells(o)
    assert c["PS-1"][4] and c["PDD-L"][4]
    assert c["PDD-B"][1:3] == (37, 39)


# --- Golden 8: removing a PS step with a PS successor (bridging) --------------------------------


def _two_ps() -> ProjectInput:
    return _with_ps(
        "p",
        (
            _ps("PS-1", "design", ("PDD-A",), ("PDD-B",)),
            _ps("PS-2", "design", ("PS-1",), ("PDD-B",)),
        ),
        ("PDD-A", "PS-1", "PS-2", "PDD-B", "PDD-L"),
        (_weeks("PS-1", 2), _weeks("PS-2", 1)),
    )


def test_golden_8_removing_a_project_step_bridges_its_project_successor() -> None:
    """Before: A 31..36, PS-1 37..38, PS-2 39, B 40..42, L 43..46.
    Removing PS-1 (R69-9 as ruled) gives PS-2 PS-1's predecessors (PDD-A).
    After: A 31..36, PS-2 37, B 38..40, L 41..44. Without the bridge, PS-2
    has no predecessor. That makes the one project a data_error and never
    fails the run (F14)."""

    before = _greedy(_si(_two_ps()))["p"]
    assert _cells(before) == {
        "PDD-A": (1, 31, 36, "eng-a", False),
        "PS-1": (2, 37, 38, "eng-a", False),
        "PS-2": (3, 39, 39, "eng-a", False),
        "PDD-B": (4, 40, 42, "eng-a", False),
        "PDD-L": (5, 43, 46, "ch-1", False),
    }
    bridged = _with_ps(
        "p",
        (_ps("PS-2", "design", ("PDD-A",), ("PDD-B",)),),
        ("PDD-A", "PS-2", "PDD-B", "PDD-L"),
        (_weeks("PS-2", 1),),
    )
    assert _cells(_greedy(_si(bridged))["p"]) == {
        "PDD-A": (1, 31, 36, "eng-a", False),
        "PS-2": (2, 37, 37, "eng-a", False),
        "PDD-B": (3, 38, 40, "eng-a", False),
        "PDD-L": (4, 41, 44, "ch-1", False),
    }
    unbridged = replace(bridged, extra_steps=(_ps("PS-2", "design", (), ("PDD-B",)),))
    other = _project("o", leader_engineer_id="eng-c", priority="P2")
    by = _greedy(_si(unbridged, other))
    assert by["p"].data_error is not None and "PS-2" in by["p"].data_error
    # `p` books nothing, so `o` (eng-c) runs the fixture's weeks.
    assert by["o"].data_error is None and _cells(by["o"]) == {
        "PDD-A": (1, 31, 36, "eng-c", False),
        "PDD-B": (2, 37, 39, "eng-c", False),
        "PDD-L": (3, 40, 43, "ch-1", False),
    }


def test_removal_restores_the_input_i74d() -> None:
    """I74(d): when PS-2 is removed (no PS step depends on it), the run input
    and run are the same as when only PS-1 was added."""

    only_one = _with_ps(
        "p",
        (_ps("PS-1", "design", ("PDD-A",), ("PDD-B",)),),
        ("PDD-A", "PS-1", "PDD-B", "PDD-L"),
        (_weeks("PS-1", 2),),
    )
    removed = replace(
        _two_ps(),
        extra_steps=_two_ps().extra_steps[:1],
        step_order=("PDD-A", "PS-1", "PDD-B", "PDD-L"),
        step_timing=(_weeks("PS-1", 2),),
    )
    assert canonical_schedule_input_asdict(_si(removed)) == canonical_schedule_input_asdict(
        _si(only_one)
    )
    assert run_greedy_sgs(_si(removed)) == run_greedy_sgs(_si(only_one))


# --- Invalid project DAGs are per-project data errors (F14 / F15 / F16) -------------------------


ORD1 = ("PDD-A", "PS-1", "PDD-B", "PDD-L")
ORD01 = ("PDD-A", "PS-01", "PDD-B", "PDD-L")


@pytest.mark.parametrize(
    ("steps", "order", "timing", "match"),
    [
        ((_ps("PS-01", "design", ("PDD-A",)),), ORD01, ("PS-01",), "PS-01"),
        ((_ps("PS-1", "design", ("PDD-X",)),), ORD1, ("PS-1",), "PDD-X"),
        ((_ps("PS-1", "design", ("PDD-B",), ("PDD-B",)),), ORD1, ("PS-1",), "PS-1"),
        ((_ps("PS-1", "design", ("PS-1",)),), ORD1, ("PS-1",), "PS-1"),
        ((_ps("PS-1", "weird", ("PDD-A",)),), ORD1, ("PS-1",), "kind"),
        ((_ps("PS-1", "design", ("PDD-A",)),), ("PDD-A", "PDD-B", "PDD-L"), ("PS-1",), "order"),
        ((_ps("PS-1", "design", ("PDD-A",)),), ORD1, (), "lead_weeks"),
        (
            (_ps("PS-1", "design", ("PS-2",), ("PDD-B",)), _ps("PS-2", "design", ("PS-1",))),
            ("PDD-A", "PS-1", "PS-2", "PDD-B", "PDD-L"),
            ("PS-1", "PS-2"),
            "cycle",
        ),
        (
            (_ps("PS-1", "design", ("PDD-A",)), _ps("PS-1", "design", ("PDD-A",))),
            ORD1,
            ("PS-1",),
            "PS-1",
        ),
        ((_ps("PDD-B", "design", ("PDD-A",)),), ("PDD-A", "PDD-B", "PDD-L"), ("PDD-B",), "PDD-B"),
        ((), ("PDD-B", "PDD-A", "PDD-L"), (), "no project-only steps"),
    ],
)
def test_an_invalid_project_dag_is_a_data_error_for_that_project_only(
    steps: tuple[ProjectStepInput, ...],
    order: tuple[str, ...],
    timing: tuple[str, ...],
    match: str,
) -> None:
    bad = _with_ps("p", steps, order, tuple(_weeks(s, 1) for s in timing))
    other = _project("o", leader_engineer_id="eng-c", priority="P2")
    si = _si(bad, other)
    out = run_greedy_sgs(si)
    by = {o.project_id: o for o in out.project_outcomes}
    assert by["p"].data_error is not None and match in by["p"].data_error
    assert by["o"].data_error is None and not by["o"].left_out
    assert validate_invariants(si, out) == ()


# --- I74 negative -------------------------------------------------------------------------------


def test_i74_flags_a_tampered_row_order_and_a_missed_data_error() -> None:
    si = _si(_design_ps())
    out = run_greedy_sgs(si)
    o = out.project_outcomes[0]
    swapped = tuple(
        replace(s, sequence_order={2: 3, 3: 2}.get(s.sequence_order, s.sequence_order))
        for s in o.steps
    )
    bad = replace(out, project_outcomes=(replace(o, steps=swapped),))
    found = {v.invariant for v in validate_invariants(si, bad, check_determinism=False)}
    assert "I74" in found

    broken = _si(replace(_design_ps(), step_timing=()))  # no lead_weeks: must be a data_error
    good = run_greedy_sgs(broken)
    assert good.project_outcomes[0].data_error is not None
    cleared = replace(good, project_outcomes=(replace(good.project_outcomes[0], data_error=None),))
    found2 = {v.invariant for v in validate_invariants(broken, cleared, check_determinism=False)}
    assert "I74" in found2


def test_i74_flags_a_project_step_id_in_the_lead_time_table() -> None:
    si = _si(_design_ps(), lead_times=(*LEADS, LeadTime("PDD", "A", "PS-1", 5)))
    out = run_greedy_sgs(si)
    assert _cells(out.project_outcomes[0])["PS-1"][1:3] == (37, 38)  # the table is not read
    found = {v.invariant for v in validate_invariants(si, out, check_determinism=False)}
    assert "I74" in found


# --- Monte Carlo, demand, CP-SAT, What-if ------------------------------------------------------


def test_monte_carlo_schedules_project_steps() -> None:
    si = _si(_design_ps())
    f = forecast_delivery(si, iterations=2, delay_perturbation=False, duration_perturbation=False)
    assert f.project_forecasts[0].completion_weeks == (45, 45)
    perturbed = forecast_delivery(si, iterations=5, seed=11)
    assert all(w >= 43 for w in perturbed.project_forecasts[0].completion_weeks)


def test_demand_i33_reads_no_lead_table_for_a_project_step() -> None:
    """An excluded PS step: lead_weeks is 0 in the input. No KeyError for the
    PS id and no violation."""

    p = replace(_design_ps(), step_timing=(_weeks("PS-1", 0),))
    live = LiveProjectRow(
        project_id="p",
        hub="R&D-Greece",
        capacity_hub="R&D-Greece",
        status="In Development",
        frozen=False,
        certification_testing_required=True,
        design_effort_weeks=None,
        lab_effort_weeks=None,
        steps=(
            LiveStepRow("PDD-A", 1, "design", 6, None, None),
            LiveStepRow("PS-1", 2, "design", 2, None, None, excluded=True, effort_weight_weeks=0),
            LiveStepRow("PDD-B", 3, "design", 3, None, None),
            LiveStepRow("PDD-L", 4, "lab", 4, None, None),
        ),
    )
    si = _si(p)
    assert check_i33_step_exclusion((live,), si, run_greedy_sgs(si)) == ()


def test_cp_sat_walks_project_step_projects_with_greedy() -> None:
    si = _si(_design_ps(), _project("o", leader_engineer_id="eng-c", priority="P2"))
    out, info = run_cp_sat(si, deterministic_time=5.0, earliness_deterministic_time=2.0)
    assert "p" in info.pre_model_project_ids
    assert validate_invariants(si, out, check_determinism=False) == ()
    by = {o.project_id: o for o in out.project_outcomes}
    assert _cells(by["p"])["PS-1"][1:3] == (37, 38)


def test_whatif_keeps_project_steps() -> None:
    si = _si(_lab_ps())
    baseline = WhatIfBaseline(schedule=si)
    assert baseline.schedule.projects[0].extra_steps == si.projects[0].extra_steps
    assert run_greedy_sgs(baseline.schedule) == run_greedy_sgs(si)
