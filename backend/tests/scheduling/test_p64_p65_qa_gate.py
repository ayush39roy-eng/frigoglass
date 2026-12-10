"""P64-T05 / P65-T05 joint gate (qa-inspector) — engine gaps in the builders'
tests.

- R64-10: an added step with weeks > 0 takes part in ADR 0072 like any step.
  A later step that has started passes it: no engineer, no chamber,
  duration 0, start = end = the marker week; greedy == CP-SAT; I68 holds.
  The builders' tests only covered the 0-week case ("never passed").
- P64 x P65: an added design step booked under a leader schedule. Hand-derived
  per R65-5 on a 3-step chain (A 4 wks, added O 3 wks, B 2 wks), current
  week 31. Schedule: eng-a (FTE 1.0) weeks 1..33, then eng-b (FTE 0.5) open.
    A: 31, 32, 33 at 1.0 (3.0), 34 at 0.5 (3.5), 35 at 0.5 (4.0) -> 31..35,
       segments eng-a 31..33 / eng-b 34..35.
    O (default precedence: after A, B gains O): 3 / 0.5 -> 6 weeks, 36..41,
       eng-b only, no segments.
    B: 2 / 0.5 -> 4 weeks, 42..45.
  Every run passes `validate_invariants` (I1 per segment, I21, I69 shape,
  I70) and greedy == CP-SAT.
"""

from __future__ import annotations

from dataclasses import replace

from scheduling import (
    LeaderSpan,
    LeadTime,
    WorkflowStepTemplate,
    build_lead_time_table,
    build_workflows,
    default_lead_times,
    default_workflow_templates,
    project_passed_step_ids,
)
from tests.scheduling._fixtures import progress
from tests.scheduling.test_p64_added_steps import _by, _cp, _greedy, add_step
from tests.scheduling.test_p64_added_steps import _project as _p64_project
from tests.scheduling.test_p64_added_steps import _si as _p64_si
from tests.scheduling.test_p65_leader_schedule import ENG_A, ENG_B, ENG_C, _both
from tests.scheduling.test_p65_leader_schedule import _project as _p65_project
from tests.scheduling.test_p65_leader_schedule import _si as _p65_si

# --- R64-10: a weeks > 0 added step can be passed ------------------------------------


def _with_design_o(weeks: int) -> tuple[tuple[WorkflowStepTemplate, ...], tuple[LeadTime, ...]]:
    return add_step(
        default_workflow_templates(),
        default_lead_times(),
        workflow_id="PDD",
        letter="O",
        kind="design",
        after="PDD-E",
        weeks={c: weeks for c in ("A+", "A", "B", "C")},
    )


def _done(step_id: str, a: int, b: int):  # noqa: ANN202
    return progress(step_id, "Done", percent_complete=100, actual_start_week=a, actual_end_week=b)


def _started_h_project(templates_leads: tuple) -> tuple:
    templates, leads = templates_leads
    p = _p64_project(
        "p",
        step_progress=(
            _done("PDD-A", 20, 20),
            _done("PDD-B", 21, 21),
            _done("PDD-C", 22, 22),
            _done("PDD-D", 23, 23),
            _done("PDD-E", 24, 25),
            progress("PDD-H", "In Progress", percent_complete=10, actual_start_week=29),
        ),
    )
    si = replace(_p64_si(p), workflow_steps=templates, lead_times=leads)
    return p, si


def test_added_step_with_weeks_is_passed_by_a_started_later_step() -> None:
    templates, leads = _with_design_o(3)
    p, si = _started_h_project((templates, leads))
    wf, table = build_workflows(templates)["PDD"], build_lead_time_table(leads)
    assert "PDD-O" in project_passed_step_ids(p, wf, table)
    out = _greedy(si)  # validate_invariants (I68) inside
    o = _by(out)["p"]
    rows = {s.step_id: s for s in o.steps}
    r = rows["PDD-O"]
    assert r.passed and not r.skipped
    assert (r.start_week, r.end_week, r.duration_weeks) == (29, 29, 0)
    assert r.assigned_engineer_id is None and r.assigned_chamber_id is None
    # Greedy == CP-SAT (R63-5).
    assert _by(_cp(si))["p"].steps == o.steps


def test_added_step_at_zero_weeks_is_never_passed_even_behind_a_started_step() -> None:
    templates, leads = _with_design_o(0)
    p, si = _started_h_project((templates, leads))
    wf, table = build_workflows(templates)["PDD"], build_lead_time_table(leads)
    assert "PDD-O" not in project_passed_step_ids(p, wf, table)
    o = _by(_greedy(si))["p"]
    r = {s.step_id: s for s in o.steps}["PDD-O"]
    assert r.skipped and not r.passed and r.duration_weeks == 0
    assert _by(_cp(si))["p"].steps == o.steps


# --- P64 x P65: an added design step under a leader handover ----------------------------


_CHAIN = (
    WorkflowStepTemplate("PDD", "PDD-A", "A", "Design A", "design", 1, ()),
    WorkflowStepTemplate("PDD", "PDD-B", "B", "Design B", "design", 2, ("PDD-A",)),
)
_CHAIN_LEADS = tuple(
    LeadTime("PDD", c, sid, w)
    for c in ("A+", "A", "B", "C")
    for sid, w in (("PDD-A", 4), ("PDD-B", 2))
)


def test_added_design_step_is_booked_per_week_leader_across_a_handover() -> None:
    templates, leads = add_step(
        _CHAIN, _CHAIN_LEADS, workflow_id="PDD", letter="O", kind="design", after="PDD-A",
        weeks={c: 3 for c in ("A+", "A", "B", "C")},
    )  # fmt: skip
    assert next(t for t in templates if t.step_id == "PDD-B").predecessor_ids == (
        "PDD-A",
        "PDD-O",
    )
    p = _p65_project("p", LeaderSpan("eng-a", 1, 33), LeaderSpan("eng-b", 34, None))
    si = replace(_p65_si(p), workflow_steps=templates, lead_times=leads)
    o = _both(si)["p"]  # greedy == CP-SAT, invariants (I70) clean
    cells = {
        s.step_id: (s.sequence_order, s.start_week, s.end_week, s.assigned_engineer_id,
                    s.leader_segments)
        for s in o.steps
    }  # fmt: skip
    assert cells == {
        "PDD-A": (1, 31, 35, "eng-a", (("eng-a", 31, 33), ("eng-b", 34, 35))),
        "PDD-O": (2, 36, 41, "eng-b", None),
        "PDD-B": (3, 42, 45, "eng-b", None),
    }
    assert o.end_week == 45 and not o.left_out


def test_added_design_step_waits_for_a_free_scheduled_leader() -> None:
    """Two projects share eng-c's rows; the second project's added O cannot
    overlap the first project's design weeks (I1), and its own leader
    schedule is honoured for every week of the span."""

    templates, leads = add_step(
        _CHAIN, _CHAIN_LEADS, workflow_id="PDD", letter="O", kind="design", after="PDD-A",
        weeks={c: 1 for c in ("A+", "A", "B", "C")},
    )  # fmt: skip
    first = _p65_project("p1", LeaderSpan("eng-c", 1, None))
    second = _p65_project("p2", LeaderSpan("eng-c", 1, None), priority="P2")
    si = replace(
        _p65_si(first, second, engineers=(ENG_A, ENG_B, ENG_C)),
        workflow_steps=templates,
        lead_times=leads,
    )
    by = _both(si)
    one = {s.step_id: (s.start_week, s.end_week) for s in by["p1"].steps}
    two = {s.step_id: (s.start_week, s.end_week) for s in by["p2"].steps}
    # p1: A 31..34, O 35, B 36..37 (FTE 1.0). p2 waits for eng-c: 38..41, 42, 43..44.
    assert one == {"PDD-A": (31, 34), "PDD-O": (35, 35), "PDD-B": (36, 37)}
    assert two == {"PDD-A": (38, 41), "PDD-O": (42, 42), "PDD-B": (43, 44)}
