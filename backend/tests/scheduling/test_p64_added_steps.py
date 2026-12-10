"""P64-T02 — steps a Super Admin adds to a workflow (ADR 0073; DOMAIN_RULES
"Added workflow steps", R64-2 / R64-4 / R64-5 / R64-9 / R64-10, I69).

The engine has no 14-step or `[A-N]` assumption: an added step `PDD-O` …
`PDD-Z` / `OEM-O` … `OEM-Z` is scheduled by its `kind` like any other step.

- (a) I69: a 0-week step inserted with the default precedence (preds = the
  "after" step; the "after" step's successors also wait for it) leaves every
  pre-existing step's start, end, engineer and chamber, and every project's
  completion week, byte-identical — greedy and CP-SAT. The added step is
  skipped at `max(predecessor end)` and is never passed (R64-10).
- (b) A design O with weeks > 0 books the leader, is stretched by FTE and
  passes the invariants.
- (c) An elapsed O books nothing; a lab O books a chamber whose
  `allowed_stages` include it and is LEFT_OUT `no_chamber` without one.
- The I26 split-weight field: an added step (weight 0) never takes a share.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from scheduling import (
    ChamberInput,
    EngineerInput,
    LeadTime,
    ProjectInput,
    ProjectScheduleOutcome,
    ScheduleInput,
    ScheduleOutput,
    StepTimingInput,
    WorkflowStepTemplate,
    default_lead_times,
    default_workflow_templates,
    run_cp_sat,
    run_greedy_sgs,
    validate_invariants,
)
from scheduling._selftest_common import SELFTEST_WEEK
from scheduling.demand import LiveProjectRow, LiveStepRow, check_i26_effort_split
from tests.scheduling._fixtures import progress

ENG_A = EngineerInput("eng-a", "A", "R&D-Greece", ("A+", "A", "B", "C"))
ENG_B = EngineerInput("eng-b", "B", "R&D-Greece", ("A+", "A", "B", "C"))
ENG_HALF = EngineerInput("eng-h", "Half", "R&D-Greece", ("A+", "A", "B", "C"), fte=0.5)
ENG_OEM = EngineerInput("eng-oem", "OEM lead", "OEM-HCK", ("A-OEM", "B-OEM"))
CH_GR = ChamberInput(
    "ch-gr", "GR", "Greece", max_concurrent=1, allowed_stages=("OEM-E", "OEM-H", "PDD-F", "PDD-H")
)
CH_IN = ChamberInput("ch-in", "IN", "India", max_concurrent=1, allowed_stages=("PDD-F", "PDD-H"))


# --- Helpers ----------------------------------------------------------------------


def add_step(
    templates: tuple[WorkflowStepTemplate, ...],
    lead_times: tuple[LeadTime, ...],
    *,
    workflow_id: str,
    letter: str,
    kind: str,
    after: str,
    weeks: dict[str, int] | None = None,
    predecessor_ids: tuple[str, ...] | None = None,
    successor_ids: tuple[str, ...] | None = None,
) -> tuple[tuple[WorkflowStepTemplate, ...], tuple[LeadTime, ...]]:
    """R64-2 … R64-6 as the backend applies them to the run input: the new
    step takes `after.sequence_order + 1`, every later step of the workflow
    shifts +1; preds default to `(after,)`, successors default to every step
    whose preds include `after`, and each successor keeps its own preds and
    gains the new step. One lead-time row per category of the workflow
    (default 0 weeks)."""

    step_id = f"{workflow_id}-{letter}"
    wf = [t for t in templates if t.workflow_id == workflow_id]
    after_t = next(t for t in wf if t.step_id == after)
    preds = (after,) if predecessor_ids is None else predecessor_ids
    succs = (
        tuple(t.step_id for t in wf if after in t.predecessor_ids)
        if successor_ids is None
        else successor_ids
    )
    seq = after_t.sequence_order + 1
    out: list[WorkflowStepTemplate] = []
    for t in templates:
        if t.workflow_id == workflow_id:
            if t.sequence_order >= seq:
                t = replace(t, sequence_order=t.sequence_order + 1)
            if t.step_id in succs:
                t = replace(t, predecessor_ids=(*t.predecessor_ids, step_id))
        out.append(t)
    out.append(
        WorkflowStepTemplate(
            workflow_id=workflow_id,
            step_id=step_id,
            code=f"ADDED_{letter}",
            name=f"Added {letter}",
            kind=kind,
            sequence_order=seq,
            predecessor_ids=preds,
        )
    )
    categories = sorted({lt.category for lt in lead_times if lt.workflow_id == workflow_id})
    added = tuple(LeadTime(workflow_id, c, step_id, (weeks or {}).get(c, 0)) for c in categories)
    return tuple(out), (*lead_times, *added)


def _project(pid: str, **kw: object) -> ProjectInput:
    base: dict[str, object] = dict(
        project_id=pid,
        name=pid,
        hub="R&D-Greece",
        status="In Development",
        category="B",
        priority="P1",
        frozen=False,
        leader_engineer_id="eng-a",
    )
    base.update(kw)
    return ProjectInput(**base)  # type: ignore[arg-type]


def _oem(pid: str, category: str, priority: str) -> ProjectInput:
    return _project(
        pid,
        category=category,
        hub="OEM-HCK",
        workflow_id="OEM",
        priority=priority,
        leader_engineer_id="eng-oem",
    )


def _si(*projects: ProjectInput, **kw: object) -> ScheduleInput:
    base: dict[str, object] = dict(
        projects=projects,
        engineers=(ENG_A, ENG_B, ENG_HALF, ENG_OEM),
        chambers=(CH_GR, CH_IN),
        current_week=SELFTEST_WEEK,
    )
    base.update(kw)
    return ScheduleInput(**base)  # type: ignore[arg-type]


def _greedy(si: ScheduleInput) -> ScheduleOutput:
    out = run_greedy_sgs(si)
    assert validate_invariants(si, out) == ()
    return out


def _cp(si: ScheduleInput) -> ScheduleOutput:
    out, _info = run_cp_sat(si, deterministic_time=5.0, earliness_deterministic_time=2.0)
    assert validate_invariants(si, out, check_determinism=False) == ()
    return out


def _by(out: ScheduleOutput) -> dict[str, ProjectScheduleOutcome]:
    return {o.project_id: o for o in out.project_outcomes}


def _without(out: ScheduleOutput, added: frozenset[str]) -> dict[str, ProjectScheduleOutcome]:
    """Each outcome with the added rows dropped and `sequence_order`
    renumbered back to the pre-add order (R64-4 shifts it; the schedule
    itself must not move)."""

    res: dict[str, ProjectScheduleOutcome] = {}
    for o in out.project_outcomes:
        kept = [s for s in o.steps if s.step_id not in added]
        res[o.project_id] = replace(
            o,
            steps=tuple(
                replace(s, sequence_order=s.sequence_order - _shift(o, s.sequence_order, added))
                for s in kept
            ),
        )
    return res


def _shift(o: ProjectScheduleOutcome, seq: int, added: frozenset[str]) -> int:
    return sum(1 for s in o.steps if s.step_id in added and s.sequence_order < seq)


# --- (a) I69 golden -----------------------------------------------------------------


def _i69_projects() -> tuple[ProjectInput, ...]:
    """A contended mixed fixture: two A+ projects on one leader and one
    chamber, a B and a C project, an In Progress project, a project with an
    overlap on F and a wait on H, a project whose later step started first
    (P63 passed step), a 0.5 FTE leader, an OEM project and a frozen one."""

    return (
        _project("p1", category="A+", priority="P1"),
        _project("p2", category="A+", priority="P1", leader_engineer_id="eng-a"),
        _project("p3", category="A", priority="P2", leader_engineer_id="eng-b"),
        _project("p4", category="B", priority="P2"),
        _project(
            "p5",
            category="C",
            priority="P1",
            leader_engineer_id="eng-b",
            step_progress=(
                progress(
                    "PDD-A",
                    "Done",
                    actual_start_week=SELFTEST_WEEK - 4,
                    actual_end_week=SELFTEST_WEEK - 4,
                ),
                progress(
                    "PDD-D",
                    "Done",
                    actual_start_week=SELFTEST_WEEK - 3,
                    actual_end_week=SELFTEST_WEEK - 3,
                ),
                progress(
                    "PDD-E", "In Progress", percent_complete=50, actual_start_week=SELFTEST_WEEK - 2
                ),
            ),
        ),
        _project(
            "p6",
            category="A",
            priority="P2",
            leader_engineer_id="eng-h",
            step_timing=(
                StepTimingInput("PDD-F", None, None, overlap_weeks=2),
                StepTimingInput("PDD-H", None, None, wait_weeks=3),
            ),
        ),
        _project(
            "p7",
            category="A+",
            priority="P3",
            hub="R&D-India",
            leader_engineer_id="eng-b",
            step_progress=(
                progress(
                    "PDD-A",
                    "Done",
                    actual_start_week=SELFTEST_WEEK - 20,
                    actual_end_week=SELFTEST_WEEK - 20,
                ),
                progress("PDD-G", "In Progress", actual_start_week=SELFTEST_WEEK - 1),
            ),
        ),
        _oem("p8", "B-OEM", "P1"),
        _oem("p9", "A-OEM", "P2"),
        _project(
            "p10",
            category="B",
            priority="P1",
            frozen=True,
            actual_start_week=SELFTEST_WEEK - 6,
            leader_engineer_id="eng-b",
        ),
    )


def _i69_inputs() -> tuple[ScheduleInput, ScheduleInput, frozenset[str]]:
    base = _si(*_i69_projects())
    templates, lead_times = add_step(
        default_workflow_templates(),
        default_lead_times(),
        workflow_id="PDD",
        letter="O",
        kind="design",
        after="PDD-E",
    )
    templates, lead_times = add_step(
        templates, lead_times, workflow_id="OEM", letter="O", kind="lab", after="OEM-D"
    )
    added = replace(base, workflow_steps=templates, lead_times=lead_times)
    return base, added, frozenset({"PDD-O", "OEM-O"})


def test_add_step_helper_applies_default_precedence() -> None:
    _base, added, _ids = _i69_inputs()
    by = {t.step_id: t for t in added.workflow_steps}
    assert by["PDD-O"].sequence_order == 6 and by["PDD-O"].predecessor_ids == ("PDD-E",)
    assert by["PDD-F"].predecessor_ids == ("PDD-E", "PDD-O")
    assert [by[f"PDD-{c}"].sequence_order for c in "FGHIJKLMN"] == list(range(7, 16))
    assert by["OEM-E"].predecessor_ids == ("OEM-D", "OEM-O")
    assert len([t for t in added.workflow_steps if t.workflow_id == "PDD"]) == 15


def _assert_i69(base_out: ScheduleOutput, added_out: ScheduleOutput, ids: frozenset[str]) -> None:
    base_by = _by(base_out)
    stripped = _without(added_out, ids)
    assert stripped == base_by  # every pre-existing row and outcome field, byte for byte
    assert added_out.scheduling_order == base_out.scheduling_order
    for o in added_out.project_outcomes:
        rows = {s.step_id: s for s in o.steps}
        assert o.end_week == base_by[o.project_id].end_week  # completion week
        for sid in sorted(ids & rows.keys()):
            r = rows[sid]
            pred = "PDD-E" if sid == "PDD-O" else "OEM-D"
            assert r.skipped and not r.passed, (o.project_id, sid)
            assert (r.duration_weeks, r.assigned_engineer_id, r.assigned_chamber_id) == (
                0,
                None,
                None,
            )
            assert r.start_week == r.end_week == rows[pred].end_week, (o.project_id, sid)


def test_i69_zero_week_insert_is_byte_identical_greedy() -> None:
    base, added, ids = _i69_inputs()
    base_out, added_out = _greedy(base), _greedy(added)
    by = _by(added_out)
    # The fixture has real content: contention, progress, a passed step, OEM.
    assert any(s.passed for s in by["p7"].steps)
    assert any(s.assigned_chamber_id == "ch-gr" for s in by["p9"].steps)
    assert sum(1 for o in added_out.project_outcomes if o.steps) >= 9
    _assert_i69(base_out, added_out, ids)
    assert run_greedy_sgs(added) == added_out  # I8


def test_i69_zero_week_insert_is_byte_identical_cp_sat() -> None:
    base, added, ids = _i69_inputs()
    _assert_i69(_cp(base), _cp(added), ids)


def test_i69_greedy_and_cp_sat_agree_on_the_added_step() -> None:
    """On an uncontended project both solvers give the same full schedule,
    the skipped added step included."""

    _base, added, ids = _i69_inputs()
    single = replace(added, projects=(_project("solo", category="A+"),))
    g, c = _by(_greedy(single))["solo"], _by(_cp(single))["solo"]
    assert g.steps == c.steps and g.end_week == c.end_week
    assert {s.step_id for s in g.steps} >= {"PDD-O"} and not ids - {"PDD-O", "OEM-O"}


# --- (b) a design O with weeks > 0 ---------------------------------------------------


def _with_o(kind: str, weeks: int, after: str = "PDD-E") -> ScheduleInput:
    templates, lead_times = add_step(
        default_workflow_templates(),
        default_lead_times(),
        workflow_id="PDD",
        letter="O",
        kind=kind,
        after=after,
        weeks={c: weeks for c in ("A+", "A", "B", "C")},
    )
    return replace(_si(), workflow_steps=templates, lead_times=lead_times)


@pytest.mark.parametrize(("leader", "span"), [("eng-a", 3), ("eng-h", 6)])
def test_design_o_books_the_leader_and_is_stretched_by_fte(leader: str, span: int) -> None:
    si = replace(_with_o("design", 3), projects=(_project("p", leader_engineer_id=leader),))
    o = _by(_greedy(si))["p"]
    rows = {s.step_id: s for s in o.steps}
    r = rows["PDD-O"]
    assert not o.left_out and not r.skipped
    assert r.duration_weeks == 3 and r.assigned_engineer_id == leader
    assert r.end_week - r.start_week + 1 == span
    assert r.start_week == rows["PDD-E"].end_week + 1
    assert rows["PDD-F"].start_week >= r.end_week + 1 or rows["PDD-F"].skipped
    # B: F is skipped (0 weeks) and transparent; H waits for O through it.
    assert rows["PDD-H"].start_week == r.end_week + 1
    assert _by(_cp(si))["p"].steps == o.steps


def test_design_o_at_the_end_of_the_workflow() -> None:
    """Placed after N (no successors), O becomes the project's last step."""

    si = replace(_with_o("design", 2, after="PDD-N"), projects=(_project("p"),))
    o = _by(_greedy(si))["p"]
    rows = {s.step_id: s for s in o.steps}
    assert rows["PDD-O"].sequence_order == 15
    assert rows["PDD-O"].start_week == rows["PDD-N"].end_week + 1
    assert o.end_week == rows["PDD-O"].end_week


# --- (c) elapsed and lab O ------------------------------------------------------------


def test_elapsed_o_books_nothing_and_delays_successors() -> None:
    si = replace(_with_o("elapsed", 2), projects=(_project("p"),))
    o = _by(_greedy(si))["p"]
    rows = {s.step_id: s for s in o.steps}
    r = rows["PDD-O"]
    assert not r.skipped and r.duration_weeks == 2
    assert r.assigned_engineer_id is None and r.assigned_chamber_id is None
    assert (r.start_week, r.end_week) == (rows["PDD-E"].end_week + 1, rows["PDD-E"].end_week + 2)
    assert rows["PDD-H"].start_week == r.end_week + 1
    assert _by(_cp(si))["p"].steps == o.steps


def test_lab_o_books_a_chamber_that_allows_it() -> None:
    ch = ChamberInput(
        "ch-o", "GR-O", "Greece", max_concurrent=1, allowed_stages=("PDD-F", "PDD-H", "PDD-O")
    )
    si = replace(_with_o("lab", 2), projects=(_project("p"),), chambers=(ch, CH_IN))
    o = _by(_greedy(si))["p"]
    r = {s.step_id: s for s in o.steps}["PDD-O"]
    assert not o.left_out and o.no_chamber_step_id is None
    assert r.assigned_chamber_id == "ch-o" and r.duration_weeks == 2
    assert r.assigned_engineer_id is None
    assert _by(_cp(si))["p"].steps == o.steps


def test_lab_o_without_an_allowing_chamber_is_left_out_no_chamber() -> None:
    si = replace(_with_o("lab", 2), projects=(_project("p"),))  # CH_GR does not tick PDD-O
    out = _greedy(si)
    o = _by(out)["p"]
    assert o.left_out and o.no_chamber_step_id == "PDD-O"
    cp = _by(_cp(si))["p"]
    assert cp.left_out and cp.no_chamber_step_id == "PDD-O"


def test_lab_o_at_zero_weeks_needs_no_chamber() -> None:
    """R64-9: no chamber accepts a new lab step, but at 0 weeks it is skipped."""

    si = replace(_with_o("lab", 0), projects=(_project("p", category="A+"),))
    o = _by(_greedy(si))["p"]
    r = {s.step_id: s for s in o.steps}["PDD-O"]
    assert not o.left_out and r.skipped and r.assigned_chamber_id is None


def test_workflow_with_26_steps_schedules() -> None:
    """The R64-2 ceiling: twelve added steps O..Z in a chain after N."""

    templates, lead_times = default_workflow_templates(), default_lead_times()
    prev = "PDD-N"
    for letter in "OPQRSTUVWXYZ":
        templates, lead_times = add_step(
            templates,
            lead_times,
            workflow_id="PDD",
            letter=letter,
            kind="elapsed",
            after=prev,
            weeks={"B": 1},
        )
        prev = f"PDD-{letter}"
    si = replace(_si(_project("p")), workflow_steps=templates, lead_times=lead_times)
    o = _by(_greedy(si))["p"]
    rows = {s.step_id: s for s in o.steps}
    assert len(rows) == 26 and max(s.sequence_order for s in o.steps) == 26
    assert o.end_week == rows["PDD-Z"].end_week == rows["PDD-N"].end_week + 12


# --- I26 split weight (R64-6 / R64-8) -------------------------------------------------


def _live(step_o: LiveStepRow) -> LiveProjectRow:
    a = LiveStepRow("PDD-A", 1, "design", 1, None, 1)
    e = LiveStepRow("PDD-E", 5, "design", 4, None, 3)
    return LiveProjectRow(
        project_id="p",
        hub="R&D-Greece",
        capacity_hub="R&D-Greece",
        status="In Development",
        frozen=False,
        certification_testing_required=True,
        design_effort_weeks=4,
        lab_effort_weeks=None,
        steps=(a, e, step_o),
    )


def test_i26_added_step_with_weight_zero_takes_no_share() -> None:
    """The run input carries an added step's own length as `lead_weeks`
    (R64-8); `effort_weight_weeks = 0` keeps it out of the split, so a stored
    `effort_weeks = None` is consistent and its length is untouched."""

    o = LiveStepRow("PDD-O", 6, "design", 3, None, None, effort_weight_weeks=0)
    assert check_i26_effort_split((_live(o),)) == ()
    # Without the weight field the same row would be treated as weighted.
    unweighted = replace(o, effort_weight_weeks=None)
    assert check_i26_effort_split((_live(unweighted),)) != ()


def test_i69_comparison_detects_a_moved_plan() -> None:
    """Negative control: the same insert at 1 week moves later steps, so the
    I69 comparison is not vacuous."""

    base, added, ids = _i69_inputs()
    one_week = replace(
        added,
        lead_times=tuple(
            replace(lt, weeks=1) if lt.step_id == "PDD-O" else lt for lt in added.lead_times
        ),
    )
    assert _without(_greedy(one_week), ids) != _by(_greedy(base))
