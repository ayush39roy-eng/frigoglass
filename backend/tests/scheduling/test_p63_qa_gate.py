"""P63-T06 (qa-inspector gate) — extra engine coverage for the hosted category-B
parallel group (ADR 0072 R63-1 as amended, R63-2, R63-5, I68).

Hosted B timing: 4-week Certification (H); TF-1 (I) 1 week, gap -4; Pr. Pr (J)
1 week, gap -2; TF-2 (K) 1 week, gap -1. Own offsets H 0, I 0, J 2, K 3; every
pass-on end is 4 (ADR 0043), so L (gap 0) starts at 4.

- The "BEE star" shape seen on hosted (26-S0349 / 0351-0354): K In Progress,
  J Not Started. off(K) 3 < G(J) 4 -> J is NOT passed and is scheduled.
- A started L (off 4 >= 4) passes the whole parallel group H..K at once: each
  books nothing, start = end = L's actual start, and greedy == CP-SAT.

All runs are also checked by `validate_invariants`, which carries I68.
"""

from __future__ import annotations

from scheduling import ProjectInput, project_passed_step_ids
from scheduling.workflow import analyse_project
from tests.scheduling._fixtures import progress
from tests.scheduling.test_p33_gaps import _project, _t
from tests.scheduling.test_p63_passed_steps import (
    _PDD,
    _TABLE,
    _cp_rows,
    _done,
    _passed,
    _rows,
    _run,
    _si,
)

_HOSTED_B_TIMING = (
    _t("PDD-H", lead=4),
    _t("PDD-I", lead=1, overlap=4),
    _t("PDD-J", lead=1, overlap=2),
    _t("PDD-K", lead=1, overlap=1),
)
_DONE_PREFIX = (_done("PDD-A", 20, 20), _done("PDD-D", 21, 21), _done("PDD-E", 22, 25))


def _hosted_b(started: str, start: int = 30) -> ProjectInput:
    return _project(
        "hb",
        step_timing=_HOSTED_B_TIMING,
        step_progress=(*_DONE_PREFIX, progress(started, "In Progress", actual_start_week=start)),
    )


def test_bee_star_tf2_started_does_not_pass_pr_pr_and_pr_pr_is_scheduled() -> None:
    p = _hosted_b("PDD-K")
    assert project_passed_step_ids(p, _PDD, _TABLE) == frozenset()
    assert not any(sp.passed for sp in analyse_project(p, _PDD, _TABLE).steps.values())
    si = _si(p)
    _out, by = _run(si)
    o = by["hb"]
    rows = _rows(o)
    assert _passed(o) == {}
    for sid in ("PDD-H", "PDD-I", "PDD-J"):
        assert not rows[sid].passed
        assert rows[sid].duration_weeks > 0, sid
    # Certification still books its chamber; nothing in the group is dropped.
    assert rows["PDD-H"].assigned_chamber_id == "ch-gr"
    assert _cp_rows(si)["hb"] == o.steps


def test_started_l_passes_the_whole_parallel_group_with_cp_sat_parity() -> None:
    p = _hosted_b("PDD-L", start=33)
    assert project_passed_step_ids(p, _PDD, _TABLE) == frozenset(
        {"PDD-H", "PDD-I", "PDD-J", "PDD-K"}
    )
    si = _si(p)
    _out, by = _run(si)
    o = by["hb"]
    rows = _rows(o)
    # Marker = the smallest actual start among the passers = L's W33.
    assert _passed(o) == {"PDD-H": 33, "PDD-I": 33, "PDD-J": 33, "PDD-K": 33}
    for sid in ("PDD-H", "PDD-I", "PDD-J", "PDD-K"):
        r = rows[sid]
        assert (r.start_week, r.end_week, r.duration_weeks) == (33, 33, 0), sid
        assert r.assigned_engineer_id is None and r.assigned_chamber_id is None, sid
        assert r.lab_hold_weeks is None and not r.skipped, sid
    # Project start / end ignore passed rows: the end comes from live steps only.
    live_ends = [s.end_week for s in o.steps if not s.passed and not s.skipped]
    assert o.end_week == max(live_ends)
    assert _cp_rows(si)["hb"] == o.steps
