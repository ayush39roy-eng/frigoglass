"""P67-69-T05 qa-inspector gap tests: the per-engineer split of a design run
row with booked helpers (ADR 0077 R68-9 as ruled), as every per-engineer
load reader sees it through `services.run_row_leaders` (`split_weekly`,
`row_engineer_spans`, `row_weeks_by_engineer`).

The full backend suite never reached `_split_with_helpers` (run_row_leaders
74 % at the gate), so Capacity / Planning / engineer-status attribution of a
helper's share was untested outside the engine.

Hand case (workflow-auditor gate entry 2026-12-19, I73 PASS): single leader
F = 1, d = 4, helper H1 1.0 FTE x 10 days (n/5 = 2) and helper H2 1.0 x 3
days (n/5 = 0.6). R68-5: D = 2 (1*2 + 1*min(2, 2) + 1*min(2, 0.6) = 4.6 >= 4).
B = ceil(min(D, n/5)) = 2 and 1. C = 2 + 2 + 0.6 = 4.6, so e_H1 = 4 * 2 / 4.6
= 1.739130, e_H2 = 4 * 0.6 / 4.6 = 0.521739; the leader side takes the rest,
1.739131. Row weeks 31..32.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from services.run_row_leaders import (
    row_engineer_ids,
    row_engineer_spans,
    row_helpers,
    row_weeks_by_engineer,
    split_weekly,
)

LEAD, A, B, H1, H2 = (uuid.UUID(int=i) for i in range(1, 6))
E_H1, E_H2 = 1.739130, 0.521739


def _row(**over: Any) -> SimpleNamespace:
    base: dict[str, Any] = {
        "kind": "design",
        "skipped": False,
        "duration_weeks": 4,
        "start_week": 31,
        "end_week": 32,
        "assigned_engineer_id": LEAD,
        "leader_team": None,
        "leader_segments": None,
        "helpers": [
            {"engineer_id": str(H1), "from_week": 31, "weeks_booked": 2, "effort": E_H1},
            {"engineer_id": str(H2), "from_week": 31, "weeks_booked": 1, "effort": E_H2},
        ],
    }
    base.update(over)
    return SimpleNamespace(**base)


def _totals(split: dict[uuid.UUID, list[tuple[int, float]]]) -> dict[uuid.UUID, float]:
    return {eid: sum(v for _w, v in cells) for eid, cells in split.items()}


def test_single_leader_with_two_helpers_splits_exactly_and_sums_to_d() -> None:
    row = _row()
    split = split_weekly(row, [(31, 2.0), (32, 2.0)])
    assert set(split) == {LEAD, H1, H2}
    # Each helper: effort / weeks_booked on each of its own weeks only.
    assert split[H1] == [(31, pytest.approx(E_H1 / 2)), (32, pytest.approx(E_H1 / 2))]
    assert split[H2] == [(31, pytest.approx(E_H2))]
    totals = _totals(split)
    assert totals[LEAD] == pytest.approx(4 - E_H1 - E_H2, abs=1e-6)  # leader share >= 0
    assert totals[LEAD] >= 0
    assert sum(totals.values()) == pytest.approx(4.0, abs=1e-6)  # I73(d): row total d
    # No engineer above their FTE (1.0) in any week (R68-9 guarantee).
    for cells in split.values():
        assert all(v <= 1.0 + 1e-9 for _w, v in cells), cells


def test_team_plus_helper_splits_the_leader_side_by_fte_and_fixed_by_count() -> None:
    team = [{"engineer_id": str(A), "fte": 1.0}, {"engineer_id": str(B), "fte": 0.5}]
    helpers = [{"engineer_id": str(H1), "from_week": 31, "weeks_booked": 2, "effort": 1.0}]
    row = _row(assigned_engineer_id=A, leader_team=team, helpers=helpers, duration_weeks=4)
    pairs = [(31, 2.0), (32, 2.0)]
    totals = _totals(split_weekly(row, pairs))
    assert totals[H1] == pytest.approx(1.0)
    # Leader side 3.0 split by fte / F: A 2/3, B 1/3 (R66-8).
    assert totals[A] == pytest.approx(2.0, abs=1e-6)
    assert totals[B] == pytest.approx(1.0, abs=1e-6)
    fixed = _totals(split_weekly(row, pairs, fixed=True))
    assert fixed[A] == pytest.approx(1.5, abs=1e-6) and fixed[B] == pytest.approx(1.5, abs=1e-6)
    assert sum(fixed.values()) == pytest.approx(4.0, abs=1e-6)


def test_spans_and_weeks_include_each_helper_over_its_own_weeks() -> None:
    row = _row()
    assert row_engineer_spans(row) == [(LEAD, 31, 32), (H1, 31, 32), (H2, 31, 31)]
    assert row_engineer_ids(row) == {LEAD, H1, H2}
    assert row_weeks_by_engineer(row) == {LEAD: [31, 32], H1: [31, 32], H2: [31]}


def test_malformed_or_empty_helper_entries_are_skipped() -> None:
    row = _row(
        helpers=[
            {"engineer_id": "not-a-uuid", "from_week": 31, "weeks_booked": 1, "effort": 1.0},
            {"engineer_id": str(H1), "from_week": 31},  # no weeks_booked
            {"engineer_id": str(H2), "from_week": 31, "weeks_booked": 0, "effort": 0.0},
            "garbage",
        ]
    )
    assert row_helpers(row) == []
    # Without a usable helper the row falls back to the single-leader split.
    assert split_weekly(row, [(31, 2.0), (32, 2.0)]) == {LEAD: [(31, 2.0), (32, 2.0)]}


def test_a_pre_p68_row_without_the_helpers_attribute_is_unchanged() -> None:
    row = SimpleNamespace(
        start_week=31, end_week=32, assigned_engineer_id=LEAD, leader_team=None,
        leader_segments=None,
    )  # fmt: skip
    assert row_helpers(row) == []
    assert row_engineer_spans(row) == [(LEAD, 31, 32)]
    assert split_weekly(row, [(31, 1.0)]) == {LEAD: [(31, 1.0)]}
