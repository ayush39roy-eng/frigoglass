"""P63-T02 — passed steps in the engine (ADR 0072; DOMAIN_RULES "Passed steps",
R63-1 ... R63-8, I68).

Fixtures are the P33 base project (PDD / B, CURRENT_WEEK 31 unless stated):

    step:  A B C D E F G H I J K L M N
    lead:  1 0 0 1 4 0 0 6 0 1 2 1 1 1
    kind:  d d e d d l e l d d d e d e

Own unconstrained offsets (week 0, R63-1) with every gap 0:
A 0, D 1, E 2, H 6, J 12, K 13, L 15, M 16, N 17.

Every week below is hand-derived; every run is checked with
`validate_invariants` (I68 included) and, where stated, CP-SAT gives the
same rows (I58 parity).
"""

from __future__ import annotations

import dataclasses
import json

import pytest

from scheduling import (
    LiveProjectRow,
    LiveStepRow,
    PassedStepRow,
    ProjectInput,
    ProjectScheduleOutcome,
    ScheduleInput,
    ScheduleOutput,
    StepPinInput,
    StepSchedule,
    canonical_schedule_output_asdict,
    compute_demand_load,
    forecast_delivery,
    live_passed_step_ids,
    passed_step_ids,
    passing_step_ids,
    project_passed_step_ids,
    run_cp_sat,
    run_greedy_sgs,
    step_pass_on_ends,
    step_start_offsets,
    unconstrained_end_week,
    validate_invariants,
)
from scheduling.whatif import Scenario, WhatIfBaseline, simulate
from scheduling.workflow import analyse_project, build_lead_time_table, build_workflows
from tests.scheduling._fixtures import progress
from tests.scheduling.test_p33_gaps import _broken, _ids, _project, _si, _t

_PDD = build_workflows(_si(_project()).workflow_steps)["PDD"]
_TABLE = build_lead_time_table(_si(_project()).lead_times)


def _done(step_id: str, start: int, end: int) -> object:
    return progress(
        step_id, "Done", percent_complete=100, actual_start_week=start, actual_end_week=end
    )


def _run(si: ScheduleInput) -> tuple[ScheduleOutput, dict[str, ProjectScheduleOutcome]]:
    out = run_greedy_sgs(si)
    assert validate_invariants(si, out) == ()
    return out, {o.project_id: o for o in out.project_outcomes}


def _cp_rows(si: ScheduleInput) -> dict[str, tuple[StepSchedule, ...]]:
    out, _info = run_cp_sat(si, deterministic_time=5.0, earliness_deterministic_time=2.0)
    assert validate_invariants(si, out, check_determinism=False) == ()
    return {o.project_id: o.steps for o in out.project_outcomes}


def _rows(o: ProjectScheduleOutcome) -> dict[str, StepSchedule]:
    return {s.step_id: s for s in o.steps}


def _passed(o: ProjectScheduleOutcome) -> dict[str, int]:
    return {s.step_id: s.start_week for s in o.steps if s.passed}


def _row(
    sid: str,
    seq: int,
    status: str = "Not Started",
    *,
    eff: int = 1,
    gap: int = 0,
    preds: tuple[str, ...] | None = None,
    kind: str = "design",
    skipped: bool = False,
) -> PassedStepRow:
    return PassedStepRow(
        step_id=sid,
        sequence_order=seq,
        skipped=skipped,
        status=status,
        eff_weeks=eff,
        gap_weeks=gap,
        predecessor_ids=preds if preds is not None else (() if seq == 1 else (f"S{seq - 1}",)),
        kind=kind,
    )


# =====================================================================================
# The pure predicate (R63-1), usable from stored rows
# =====================================================================================


def test_strict_chain_later_started_step_passes_every_not_started_one_before_it() -> None:
    rows = [
        _row("S1", 1, "Done"),
        _row("S2", 2),
        _row("S3", 3),
        _row("S4", 4, "In Progress"),
        _row("S5", 5),
    ]
    assert step_start_offsets(rows) == {"S1": 0, "S2": 1, "S3": 2, "S4": 3, "S5": 4}
    assert passed_step_ids(rows, frozen=False, project_status="In Development") == {"S2", "S3"}
    assert passing_step_ids(rows, frozen=False, project_status="In Development") == {
        "S2": ("S4",),
        "S3": ("S4",),
    }


@pytest.mark.parametrize("status", ["In Progress", "Blocked", "Done"])
def test_every_started_stage_passes(status: str) -> None:
    rows = [_row("S1", 1), _row("S2", 2, status)]
    assert passed_step_ids(rows, frozen=False, project_status="In Queue") == {"S1"}


def test_nothing_is_passed_in_the_normal_prefix_case() -> None:
    rows = [_row("S1", 1, "Done"), _row("S2", 2, "In Progress"), _row("S3", 3), _row("S4", 4)]
    assert passed_step_ids(rows, frozen=False, project_status="In Development") == frozenset()


@pytest.mark.parametrize(
    ("frozen", "status"),
    [(True, "In Development"), (False, "Cancelled"), (False, "Commercialized")],
)
def test_frozen_cancelled_and_commercialized_projects_have_no_passed_step(
    frozen: bool, status: str
) -> None:
    rows = [_row("S1", 1), _row("S2", 2, "Done")]
    assert passed_step_ids(rows, frozen=frozen, project_status=status) == frozenset()


def test_skipped_steps_neither_pass_nor_are_passed() -> None:
    rows = [
        _row("S1", 1, skipped=True, eff=0),
        _row("S2", 2),
        _row("S3", 3, "Done", skipped=True, eff=0),
    ]
    assert passed_step_ids(rows, frozen=False, project_status="In Development") == frozenset()
    rows[2] = _row("S3", 3, "Done")
    assert passed_step_ids(rows, frozen=False, project_status="In Development") == {"S2"}


def test_steps_overlapping_through_a_negative_gap_never_pass_each_other() -> None:
    """R63-1 (amended): S passes X only if `off(S) >= end(X)`. S2 overlapping a
    2-week S1 by 2 (same start) or by 1 (starts inside S1) passes nothing; with
    no overlap it starts at S1's end and passes it."""

    rows = [_row("S1", 1, eff=2, kind="lab"), _row("S2", 2, "In Progress", gap=-2)]
    assert step_start_offsets(rows) == {"S1": 0, "S2": 0}
    assert step_pass_on_ends(rows) == {"S1": 2, "S2": 2}
    assert passed_step_ids(rows, frozen=False, project_status="In Development") == frozenset()
    rows[1] = _row("S2", 2, "In Progress", gap=-1)
    assert step_start_offsets(rows)["S2"] == 1
    assert passed_step_ids(rows, frozen=False, project_status="In Development") == frozenset()
    rows[1] = _row("S2", 2, "In Progress")
    assert passed_step_ids(rows, frozen=False, project_status="In Development") == {"S1"}


def test_the_pass_on_end_carries_upstream_work() -> None:
    """S2 overlaps S1 entirely, so it passes S1's end on (G(S2) = 3). S3 with
    gap -1 starts at 2, before that end, and passes neither; with gap 0 it
    starts at 3 and passes both."""

    rows = [
        _row("S1", 1, eff=3, kind="lab"),
        _row("S2", 2, gap=-3, kind="elapsed"),
        _row("S3", 3, "Done", gap=-1),
    ]
    # S1 0..3, S2 starts 0 (release 3 - 3), S3: release G(S2) = max(1, 3) = 3 -> 2.
    assert step_start_offsets(rows) == {"S1": 0, "S2": 0, "S3": 2}
    assert step_pass_on_ends(rows) == {"S1": 3, "S2": 3, "S3": 3}
    assert passed_step_ids(rows, frozen=False, project_status="In Development") == frozenset()
    rows[2] = _row("S3", 3, "Done")
    assert passed_step_ids(rows, frozen=False, project_status="In Development") == {"S1", "S2"}


def test_hosted_b_gaps_started_pr_pr_passes_neither_certification_nor_tf1() -> None:
    """Hosted category B (ADR 0072 §Consequences, R63-1 as amended at P63-T02):
    4-week H, 1-week I with gap -4, 1-week J with gap -2, 1-week K with gap -1.
    Offsets H 0, I 0, J 2, K 3; H and I pass on end 4 (ADR 0043: G(I) =
    max(end I, G(H))), J and K too. A started J or K passes nothing; a step
    starting at 4 (L, gap 0) passes all four."""

    rows = [
        _row("H", 8, kind="lab", eff=4, preds=()),
        _row("I", 9, eff=1, gap=-4, preds=("H",)),
        _row("J", 10, "In Progress", kind="lab", eff=1, gap=-2, preds=("I",)),
        _row("K", 11, eff=1, gap=-1, preds=("J",)),
        _row("L", 12, kind="elapsed", eff=1, preds=("K",)),
    ]
    assert step_start_offsets(rows) == {"H": 0, "I": 0, "J": 2, "K": 3, "L": 4}
    assert step_pass_on_ends(rows) == {"H": 4, "I": 4, "J": 4, "K": 4, "L": 5}
    assert passed_step_ids(rows, frozen=False, project_status="In Development") == frozenset()
    rows[2] = _row("J", 10, kind="lab", eff=1, gap=-2, preds=("I",))
    rows[3] = _row("K", 11, "In Progress", eff=1, gap=-1, preds=("J",))
    assert passed_step_ids(rows, frozen=False, project_status="In Development") == frozenset()
    rows[3] = _row("K", 11, eff=1, gap=-1, preds=("J",))
    rows[4] = _row("L", 12, "In Progress", kind="elapsed", eff=1, preds=("K",))
    assert passed_step_ids(rows, frozen=False, project_status="In Development") == {
        "H",
        "I",
        "J",
        "K",
    }


def test_offsets_follow_the_one_leader_rule() -> None:
    """Two design steps overlapping by gap are serialised (R33-6), as in
    `unconstrained_end_week`; with elapsed kind they are not."""

    design = [_row("S1", 1, eff=2), _row("S2", 2, "Done", gap=-2)]
    assert step_start_offsets(design) == {"S1": 0, "S2": 2}
    assert passed_step_ids(design, frozen=False, project_status="In Development") == {"S1"}
    elapsed = [_row("S1", 1, eff=2, kind="elapsed"), _row("S2", 2, "Done", gap=-2)]
    assert step_start_offsets(elapsed) == {"S1": 0, "S2": 0}
    assert passed_step_ids(elapsed, frozen=False, project_status="In Development") == frozenset()


def test_unknown_status_neither_passes_nor_is_passed() -> None:
    rows = [_row("S1", 1, "Paused"), _row("S2", 2, "Done")]
    assert passed_step_ids(rows, frozen=False, project_status="In Development") == frozenset()


# =====================================================================================
# (a) SAF-like: Commercialization In Progress, Pr. Pr / TF-2 Not Started
# =====================================================================================

#: A, D, E, H, L, M Done; J (Pr. Pr) and K (TF-2) Not Started; N In Progress
#: since W42 at 50 % (remaining ceil(1 * 0.5) = 1). CURRENT_WEEK 48.
SAF = _project(
    "saf",
    step_progress=(
        _done("PDD-A", 20, 20),
        _done("PDD-D", 21, 21),
        _done("PDD-E", 22, 25),
        _done("PDD-H", 26, 31),
        _done("PDD-L", 40, 40),
        _done("PDD-M", 41, 41),
        progress("PDD-N", "In Progress", percent_complete=50, actual_start_week=42),
    ),
)


def test_golden_saf_like_pr_pr_and_tf2_are_passed_and_the_project_ends_from_n() -> None:
    si = _si(SAF, current_week=48)
    _out, by = _run(si)
    o = by["saf"]
    rows = _rows(o)
    # Marker = min actual start of the passers (L 40, M 41, N 42) = 40.
    assert _passed(o) == {"PDD-J": 40, "PDD-K": 40}
    for sid in ("PDD-J", "PDD-K"):
        r = rows[sid]
        assert (r.start_week, r.end_week, r.duration_weeks) == (40, 40, 0)
        assert r.assigned_engineer_id is None and r.assigned_chamber_id is None
        assert r.lab_hold_weeks is None and not r.skipped
    # N: release G(M) = 41, tail from max(cw 48, 42) for 1 week.
    assert (rows["PDD-N"].start_week, rows["PDD-N"].end_week) == (42, 48)
    assert (o.start_week, o.end_week, o.unconstrained_end_week) == (20, 48, 48)
    assert o.within_year and not o.left_out
    # I12: J (1) and K (2) count as complete; N is 50 % of 1:
    # (1+1+4+6+1+2+1+1 + 0.5) / 18 = 17.5 / 18 -> 97.
    assert o.progress_pct == 97
    assert _cp_rows(si)["saf"] == o.steps


def test_passed_steps_book_no_engineer_week() -> None:
    """The leader is free in weeks 48-50, where J / K would otherwise go: a
    second project's design step takes week 48."""

    other = _project(
        "other",
        step_progress=(
            _done("PDD-A", 20, 20),
            _done("PDD-D", 21, 21),
            _done("PDD-E", 22, 25),
            _done("PDD-H", 26, 31),
        ),
    )
    _out, by = _run(_si(SAF, other, current_week=48))
    assert _rows(by["other"])["PDD-J"].start_week == 48
    assert all(s.assigned_engineer_id is None for s in by["saf"].steps if s.passed)


# =====================================================================================
# (b) category-B parallel steps
# =====================================================================================


def _parallel(started: str, j_overlap: int = 2) -> ProjectInput:
    return _project(
        "par",
        step_timing=(
            _t("PDD-H", lead=4),
            _t("PDD-I", lead=1, overlap=4),
            _t("PDD-J", lead=1, overlap=j_overlap),
        ),
        step_progress=(
            _done("PDD-A", 20, 20),
            _done("PDD-D", 21, 21),
            _done("PDD-E", 22, 25),
            progress(started, "In Progress", actual_start_week=30),
        ),
    )


def test_golden_parallel_started_tf1_does_not_pass_certification_it_starts_with() -> None:
    """Hosted B: TF-1 (I, gap -4 after a 4-week H) starts with Certification
    (offset 6 = 6). I In Progress does not pass H; H is scheduled normally."""

    p = _parallel("PDD-I")
    plan = analyse_project(p, _PDD, _TABLE)
    assert not any(sp.passed for sp in plan.steps.values())
    assert project_passed_step_ids(p, _PDD, _TABLE) == frozenset()
    si = _si(p)
    _out, by = _run(si)
    o = by["par"]
    rows = _rows(o)
    assert _passed(o) == {}
    # H: gate E end 25 + 1, floor cw 31, chamber free: 31-34, booked.
    assert (rows["PDD-H"].start_week, rows["PDD-H"].end_week) == (31, 34)
    assert rows["PDD-H"].assigned_chamber_id == "ch-gr"
    assert rows["PDD-H"].duration_weeks == 4 and not rows["PDD-H"].passed
    assert _cp_rows(si)["par"] == o.steps


def test_golden_hosted_b_gaps_started_pr_pr_does_not_pass_h_or_i() -> None:
    """J (gap -2, the hosted value) In Progress since W30: J starts at offset 2,
    before H / I's pass-on end 4, so neither is passed. H is scheduled from
    CURRENT_WEEK and books its chamber (31-34); I runs with it (gate max(26 -
    4, anchor H 31) = 31)."""

    si = _si(_parallel("PDD-J"))
    _out, by = _run(si)
    o = by["par"]
    rows = _rows(o)
    assert _passed(o) == {}
    assert (rows["PDD-H"].start_week, rows["PDD-H"].end_week) == (31, 34)
    assert rows["PDD-H"].assigned_chamber_id == "ch-gr"
    assert (rows["PDD-I"].start_week, rows["PDD-I"].end_week) == (31, 31)
    assert _cp_rows(si)["par"] == o.steps


# =====================================================================================
# (c) Design Detailing Done, Final Technical Brief Not Started
# =====================================================================================

TECH_BRIEF = _project("tb", step_progress=(_done("PDD-A", 20, 20), _done("PDD-E", 22, 25)))


def test_golden_done_e_passes_not_started_d() -> None:
    si = _si(TECH_BRIEF)
    _out, by = _run(si)
    o = by["tb"]
    rows = _rows(o)
    assert _passed(o) == {"PDD-D": 22}
    # H: gate E end 25 + 1, floor 31: 31-36; then J 37, K 38-39, L 40, M 41, N 42.
    assert {s: (r.start_week, r.end_week) for s, r in rows.items() if not r.skipped} == {
        "PDD-A": (20, 20),
        "PDD-D": (22, 22),
        "PDD-E": (22, 25),
        "PDD-H": (31, 36),
        "PDD-J": (37, 37),
        "PDD-K": (38, 39),
        "PDD-L": (40, 40),
        "PDD-M": (41, 41),
        "PDD-N": (42, 42),
    }
    # I12: (A 1 + D 1 + E 4) / 18 = 33.3 -> 33 (D counts as complete).
    assert o.progress_pct == 33
    assert _cp_rows(si)["tb"] == o.steps


# =====================================================================================
# (d) frozen project: nothing is passed
# =====================================================================================


def test_golden_frozen_project_has_no_passed_step() -> None:
    frozen = dataclasses.replace(TECH_BRIEF, frozen=True, actual_start_week=31)
    assert project_passed_step_ids(frozen, _PDD, _TABLE) == frozenset()
    _out, by = _run(_si(frozen))
    o = by["tb"]
    assert _passed(o) == {}
    # Frozen ignores progress: the locked chain from W31 (the P33 baseline).
    assert (_rows(o)["PDD-D"].start_week, _rows(o)["PDD-D"].duration_weeks) == (32, 1)


# =====================================================================================
# Interactions
# =====================================================================================


def test_pin_on_a_passed_step_is_not_placed() -> None:
    pinned = dataclasses.replace(
        TECH_BRIEF, step_pins=(StepPinInput(step_id="PDD-D", start_week=40, end_week=41),)
    )
    _o1, by1 = _run(_si(TECH_BRIEF))
    _o2, by2 = _run(_si(pinned))
    assert by2["tb"].steps == by1["tb"].steps
    assert not by2["tb"].pin_lapsed


def test_unconstrained_end_week_treats_a_passed_step_as_complete() -> None:
    plan = analyse_project(SAF, _PDD, _TABLE)
    sp = plan.steps["PDD-J"]
    assert sp.passed and sp.passed_marker_week == 40
    assert (sp.remaining, sp.span, sp.remaining_span, sp.row_duration_weeks) == (0, 0, 0, 0)
    assert sp.duration == 1  # eff kept for the I12 weight
    assert unconstrained_end_week(plan, 48) == 48


def test_project_wrapper_equals_the_row_predicate() -> None:
    assert project_passed_step_ids(SAF, _PDD, _TABLE) == {"PDD-J", "PDD-K"}
    assert project_passed_step_ids(_project("p"), _PDD, _TABLE) == frozenset()


def test_canonical_output_carries_passed_only_on_passed_rows_and_is_deterministic() -> None:
    si = _si(SAF, TECH_BRIEF, current_week=48)
    a = json.dumps(canonical_schedule_output_asdict(run_greedy_sgs(si)), sort_keys=True)
    b = json.dumps(canonical_schedule_output_asdict(run_greedy_sgs(si)), sort_keys=True)
    assert a == b
    data = json.loads(a)
    flagged = sorted(
        (o["project_id"], s["step_id"])
        for o in data["project_outcomes"]
        for s in o["steps"]
        if "passed" in s
    )
    assert flagged == [("saf", "PDD-J"), ("saf", "PDD-K"), ("tb", "PDD-D")]
    assert all(
        s["passed"] is True for o in data["project_outcomes"] for s in o["steps"] if "passed" in s
    )


def test_monte_carlo_never_books_a_passed_step() -> None:
    """Lead-time factors rescale every length, but J / K stay passed in every
    iteration (a strict chain keeps its order), so N's one-week tail alone
    sets the finish: W48 in all 20 iterations (J / K booked would end >= 50)."""

    si = _si(SAF, current_week=48)
    fc = forecast_delivery(si, iterations=20, seed=7, delay_perturbation=False)
    by = {p.project_id: p for p in fc.project_forecasts}
    assert by["saf"].iterations_left_out == 0
    assert set(by["saf"].completion_weeks) == {48}


def test_what_if_baseline_keeps_passed_rows() -> None:
    res = simulate(WhatIfBaseline(schedule=_si(SAF, current_week=48)), Scenario())
    (proj,) = [p for p in res.projects if p.project_id == "saf"]
    assert proj.finish_week == 48


# =====================================================================================
# I68 negative tests
# =====================================================================================


def test_i68_flags_a_missing_passed_flag() -> None:
    si = _si(SAF, current_week=48)
    out = run_greedy_sgs(si)
    bad = _broken(out, "saf", "PDD-J", passed=False)
    assert "I68" in _ids(validate_invariants(si, bad, check_determinism=False))


def test_i68_flags_a_passed_flag_on_a_step_r63_1_does_not_pass() -> None:
    si = _si(SAF, current_week=48)
    out = run_greedy_sgs(si)
    bad = _broken(out, "saf", "PDD-N", passed=True)
    assert "I68" in _ids(validate_invariants(si, bad, check_determinism=False))


@pytest.mark.parametrize(
    "change",
    [
        {"start_week": 41, "end_week": 41},
        {"duration_weeks": 1},
        {"assigned_engineer_id": "eng-a"},
    ],
)
def test_i68_flags_a_misshapen_passed_row(change: dict[str, object]) -> None:
    si = _si(SAF, current_week=48)
    out = run_greedy_sgs(si)
    bad = _broken(out, "saf", "PDD-K", **change)
    assert "I68" in _ids(validate_invariants(si, bad, check_determinism=False))


def test_i12_counts_a_passed_step_as_complete() -> None:
    si = _si(TECH_BRIEF)
    out = run_greedy_sgs(si)
    outcomes = tuple(
        dataclasses.replace(o, progress_pct=28) if o.project_id == "tb" else o
        for o in out.project_outcomes
    )
    bad = dataclasses.replace(out, project_outcomes=outcomes)
    assert "I12" in _ids(validate_invariants(si, bad, check_determinism=False))


# =====================================================================================
# Demand (I25): a passed step's remaining is 0
# =====================================================================================


def _live(
    steps: dict[str, tuple[str, int]], *, with_preds: bool = True, frozen: bool = False
) -> LiveProjectRow:
    rows = []
    for s in _PDD.steps:
        status, lead = steps.get(s.step_id, ("Not Started", 0))
        rows.append(
            LiveStepRow(
                step_id=s.step_id,
                sequence_order=s.sequence_order,
                kind=s.kind,
                lead_weeks=lead,
                user_override_weeks=None,
                effort_weeks=None,
                status=status,
                percent_complete=100 if status == "Done" else 0,
                predecessor_ids=s.predecessor_ids if with_preds else None,
            )
        )
    return LiveProjectRow(
        project_id="p",
        hub="R&D-Greece",
        capacity_hub="R&D-Greece",
        status="In Development",
        frozen=frozen,
        certification_testing_required=True,
        design_effort_weeks=None,
        lab_effort_weeks=None,
        steps=tuple(rows),
        priority="P1",
    )


def test_demand_remaining_is_zero_for_a_passed_step() -> None:
    steps = {"PDD-A": ("Done", 1), "PDD-D": ("Not Started", 1), "PDD-E": ("Done", 4)}
    steps |= {"PDD-J": ("Not Started", 1)}
    live = _live(steps)
    assert live_passed_step_ids(live) == {"PDD-D"}
    d = compute_demand_load([live])
    assert d.design_full_year["R&D-Greece"] == 7  # full year keeps eff (A 1 + D 1 + E 4 + J 1)
    assert d.design_remaining["R&D-Greece"] == 1  # J only; D is passed
    # A pre-P63 caller (no predecessor ids) is unchanged: D still counts.
    assert compute_demand_load([_live(steps, with_preds=False)]).design_remaining == {
        "R&D-Greece": 2
    }
    assert compute_demand_load([_live(steps, frozen=True)]).design_remaining == {"R&D-Greece": 2}


def test_plan_import_serves_passed_steps_as_zero_length_and_not_editable() -> None:
    from scheduling.plan_import import PlanImportRequest, run_plan_import

    res = run_plan_import(
        WhatIfBaseline(schedule=_si(SAF, current_week=48)), PlanImportRequest(projects=())
    )
    (proj,) = [p for p in res.projects if p.project_id == "saf"]
    steps = {s.step_id: s for s in proj.steps}
    for sid in ("PDD-J", "PDD-K"):
        s = steps[sid]
        assert (s.start_week, s.end_week, s.duration_weeks, s.span_weeks) == (40, 40, 0, 0)
        assert s.editable == "none" and s.engineer_id is None
    assert proj.end_week == 48
    # The Greece design load in the import window counts no passed week.
    (gr,) = [h for h in res.capacity.hubs if h.hub == "R&D-Greece"]
    assert all(w.load_weeks == 0.0 for w in gr.windows)


# =====================================================================================
# P63-R01: a passed step passes its upstream release on (R63-2 as amended)
# =====================================================================================

#: B with J 2 weeks and M overlapping L by 1. Own offsets: J 12-13, K 14-15,
#: L 16, M 16 (release 17 - 1, anchor L 16). A started M (off 16) passes K
#: (end 16) but not L (end 17). J is In Progress since W47 at 0 %: its tail is
#: W48-49 at CURRENT_WEEK 48. M In Progress since W30 is the marker for K.
UPSTREAM_RUNNING = _project(
    "up",
    step_timing=(_t("PDD-J", lead=2), _t("PDD-M", overlap=1)),
    step_progress=(
        _done("PDD-A", 20, 20),
        _done("PDD-D", 21, 21),
        _done("PDD-E", 22, 25),
        _done("PDD-H", 26, 31),
        progress("PDD-J", "In Progress", actual_start_week=47),
        progress("PDD-M", "In Progress", actual_start_week=30),
    ),
)


def test_successor_of_a_passed_step_waits_for_still_running_upstream_work() -> None:
    """K is passed at W30, but its successor L (elapsed, so no leader hides
    it) gates on max(marker 30, release(K) = end of J 49) + 1 = W50, never W48
    while J still runs (the P63-T05 finding)."""

    si = _si(UPSTREAM_RUNNING, current_week=48)
    _out, by = _run(si)
    o = by["up"]
    rows = _rows(o)
    assert _passed(o) == {"PDD-K": 30}
    assert (rows["PDD-J"].start_week, rows["PDD-J"].end_week) == (47, 49)
    assert (rows["PDD-L"].start_week, rows["PDD-L"].end_week) == (50, 50)
    assert not rows["PDD-L"].passed
    plan = analyse_project(UPSTREAM_RUNNING, _PDD, _TABLE)
    assert unconstrained_end_week(plan, 48) == o.end_week
    assert _cp_rows(si)["up"] == o.steps


def test_i3_flags_a_successor_starting_before_a_passed_steps_upstream_ends() -> None:
    si = _si(UPSTREAM_RUNNING, current_week=48)
    out = run_greedy_sgs(si)
    bad = _broken(out, "up", "PDD-L", start_week=48, end_week=48)
    assert "I3" in _ids(validate_invariants(si, bad, check_determinism=False))
