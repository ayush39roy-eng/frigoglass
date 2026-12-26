"""P67-69-R01 follow-ups fixed with the gate remediation (MEMORY 2026-12-19,
workflow-auditor and security-auditor P67–P69 gate entries):

- `run_step_effort`: an In Progress tail whose only later gate is an In
  Progress project-only predecessor (a PS successor edge, R69-6) starts
  after that predecessor's end; the row still sums to d.
- security L-1: a Gantt helper serves no FTE and no effort share.
- security L-2: the p76a downgrade refuses while helper rows exist.
- security I-2: `resolve_overall_rank` answers a coded 409, never an
  assertion, when the project is unranked by the time the band is read.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from api.errors import CodedHTTPException
from models.enums import RoleName, WorkflowStepStatus
from scheduling.workflow import derive_remaining
from schemas.gantt import GanttStepHelper
from services.priority_preview import OverallRankRequest, resolve_overall_rank
from services.project_step_helpers import served_step_helpers
from services.run_step_effort import (
    project_step_predecessors_for_run,
    step_predecessors_for_run,
    weekly_effort_for_rows,
)
from tests.conftest import run_alembic
from tests.factories import make_schedule_run
from tests.p12_helpers import CW, act_as, client_for, plan_step, set_progress
from tests.test_p67_p69_qa_gate import _q
from tests.test_p69_project_steps_api import _url, _world, dispatch  # noqa: F401

# --- weekly effort: the PS successor edge ------------------------------------------------------


def _free_version() -> int:
    """A run version the add's own recalculation never takes."""

    return 900_000 + uuid.uuid4().int % 99_999


async def test_tail_held_only_by_an_in_progress_ps_predecessor(db_session, dispatch) -> None:  # noqa: F811
    w = await _world(db_session)
    await act_as(db_session, RoleName.SUPER_ADMIN)
    async with client_for(db_session) as client:
        r = await client.post(
            _url(w),
            json={
                "name": "Own gate",
                "kind": "elapsed",
                "insert_after_step_id": "PDD-A",
                "predecessor_ids": ["PDD-A"],
                "successor_ids": ["PDD-E"],
                "weeks": 5,
            },
        )
    assert r.status_code == 201, r.text
    ps_id = r.json()["step"]["step_id"]

    run = await make_schedule_run(
        db_session, is_active=True, current_week=CW, version=_free_version()
    )
    # The PS predecessor is In Progress and ends at CW + 2.
    await plan_step(db_session, run, w.project, ps_id, CW - 2, CW + 2)
    await set_progress(
        db_session, w.project, ps_id, WorkflowStepStatus.IN_PROGRESS, percent=40, start=CW - 2
    )
    # PDD-E is In Progress too; no other predecessor row of it is in the run,
    # so only the PS edge holds its tail.
    d = 6
    row = await plan_step(db_session, run, w.project, "PDD-E", CW - 4, CW + 5, engineer=w.lead)
    row.duration_weeks = d
    await set_progress(
        db_session, w.project, "PDD-E", WorkflowStepStatus.IN_PROGRESS, percent=50, start=CW - 4
    )
    await db_session.flush()

    preds = await project_step_predecessors_for_run(db_session, run, [w.project.id])
    assert ps_id in preds[w.project.id]["PDD-E"]
    assert ps_id not in (await step_predecessors_for_run(db_session, run)).get("PDD-E", ())

    weekly = (await weekly_effort_for_rows(db_session, run, [row]))[row.id]
    tail_start = CW + 3  # max(cw, PS end + 1, start)
    tail_len = (CW + 5) - tail_start + 1
    remaining = min(derive_remaining(d, 50, None), d, tail_len)
    done = d - remaining
    assert sorted(weekly) == list(range(CW - 4, CW + 6))
    for wk in range(tail_start, CW + 6):
        assert weekly[wk] == pytest.approx(remaining / tail_len)
    for wk in range(CW - 4, tail_start):
        assert weekly[wk] == pytest.approx(done / (tail_start - (CW - 4)))
    assert sum(weekly.values()) == pytest.approx(d)


async def test_project_predecessors_leave_other_projects_alone(db_session, dispatch) -> None:  # noqa: F811
    w = await _world(db_session)
    await act_as(db_session, RoleName.SUPER_ADMIN)
    async with client_for(db_session) as client:
        r = await client.post(
            _url(w),
            json={
                "name": "Own gate",
                "kind": "elapsed",
                "insert_after_step_id": "PDD-A",
                "predecessor_ids": ["PDD-A"],
                "successor_ids": ["PDD-E"],
            },
        )
    assert r.status_code == 201, r.text
    ps_id = r.json()["step"]["step_id"]
    run = await make_schedule_run(
        db_session, is_active=True, current_week=CW, version=_free_version()
    )
    other = uuid.uuid4()
    preds = await project_step_predecessors_for_run(db_session, run, [w.project.id, other])
    assert ps_id in preds[w.project.id]["PDD-E"]
    assert ps_id not in preds[other].get("PDD-E", ())


# --- security L-1: Gantt helper fields ---------------------------------------------------------


def test_gantt_helper_serves_no_fte_or_effort() -> None:
    assert set(GanttStepHelper.model_fields) == {
        "engineer_id",
        "name",
        "from_week",
        "weeks_booked",
    }
    eid = uuid.uuid4()
    stored = [
        {"engineer_id": str(eid), "fte": 0.5, "from_week": 40, "weeks_booked": 2, "effort": 1.0}
    ]
    out = served_step_helpers(stored, {eid: "Ravi"})
    assert out is not None
    dumped = out[0].model_dump()
    assert dumped == {"engineer_id": eid, "name": "Ravi", "from_week": 40, "weeks_booked": 2}


# --- security I-2: coded 409 instead of an assertion -------------------------------------------


@pytest.mark.parametrize(
    "req",
    [OverallRankRequest(to_overall_rank=1), OverallRankRequest(to_hub_overall_rank=1)],
)
async def test_resolve_overall_rank_on_an_unranked_project_is_409(
    db_session, monkeypatch, req
) -> None:
    """The project was ranked at `check_rankable` and is unranked by the time
    the band is read (a concurrent edit): the band read gives no numbers."""

    import services.priority_preview as pp
    from services.band_rank import no_overall_ranks

    class _Unranked:
        def overall(self, _pid: uuid.UUID) -> Any:
            return no_overall_ranks()

    async def _sizes(_db: Any) -> _Unranked:
        return _Unranked()

    w = await _world(db_session)
    monkeypatch.setattr(pp, "band_sizes", _sizes)
    with pytest.raises(CodedHTTPException) as exc:
        await resolve_overall_rank(db_session, w.project, "P2", req)
    assert exc.value.status_code == 409
    assert exc.value.code == "NOT_RANKABLE"


# --- security L-2: p76a downgrade guard on helper rows -----------------------------------------


def test_p76a_downgrade_refuses_while_helper_rows_exist() -> None:
    from testcontainers.postgres import PostgresContainer

    with PostgresContainer("postgres:17", driver="asyncpg") as pg:
        url = pg.get_connection_url()
        r = run_alembic(["upgrade", "p76a_helpers_project_steps"], url)
        assert r.returncode == 0, r.stderr
        hub, eng, proj = (uuid.uuid4() for _ in range(3))
        exec_: Any = {"fetch": "exec"}
        _q(
            url,
            "INSERT INTO hubs (id, name, lab_region, is_oem) "
            "VALUES ($1, 'R&D-Greece', 'Greece', false)",
            hub,
            **exec_,
        )
        _q(
            url,
            "INSERT INTO engineers (id, name, hub_id, fte, active, allowed_categories) "
            "VALUES ($1, 'h', $2, 1.0, true, '{}')",
            eng,
            hub,
            **exec_,
        )
        _q(
            url,
            "INSERT INTO projects (id, name, hub_id, leader_engineer_id, status, "
            "schedule_stale, frozen, delay_weeks, carry_over) "
            "VALUES ($1, 'Helped', $2, $3, 'In Queue', false, false, 0, false)",
            proj,
            hub,
            eng,
            **exec_,
        )
        step = _q(
            url,
            "SELECT id FROM workflow_step_templates WHERE project_id IS NULL "
            "AND kind = 'design' ORDER BY workflow_id, sequence_order LIMIT 1",
        )
        assert step is not None
        _q(
            url,
            "INSERT INTO project_step_helpers (id, project_id, step_id, engineer_id, "
            "help_days, unit, added_week) VALUES ($1, $2, $3, $4, 10, 'weeks', 31)",
            uuid.uuid4(),
            proj,
            step,
            eng,
            **exec_,
        )
        r = run_alembic(["downgrade", "p75a_leader_team"], url)
        assert r.returncode != 0
        assert "step helpers exist" in (r.stderr + r.stdout)
        assert _q(url, "SELECT version_num FROM alembic_version") == "p76a_helpers_project_steps"
        assert _q(url, "SELECT count(*) FROM project_step_helpers") == 1

        # Test-only cleanup of the row this test made: the downgrade then runs.
        _q(url, "DELETE FROM project_step_helpers", **exec_)
        r = run_alembic(["downgrade", "p75a_leader_team"], url)
        assert r.returncode == 0, r.stderr
        r = run_alembic(["upgrade", "head"], url)
        assert r.returncode == 0, r.stderr
