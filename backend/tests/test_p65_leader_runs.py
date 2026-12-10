"""P65-T03 part 2 (ADR 0074 R65-4 / R65-5 / R65-8, I70): leader schedules in
real runs.

- the run input carries `ProjectInput.leader_schedule` / `EngineerInput.
  inactive_weeks` (deactivated engineers stay out, I43);
- an end-to-end greedy run with a handover mid design step: the run row
  stores `leader_segments`, the Gantt serves them with names, and the
  engineer utilisation, utilisation matrix and planning resource load split
  the row per segment (never the start leader for the whole span);
- a project without a schedule gives byte-identical run rows;
- a leader deactivated mid-row: their weeks book nobody.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from api.db import get_db
from api.main import app
from models.engineer import Engineer, EngineerInactivePeriod
from models.enums import (
    EngineerAllowedCategory,
    HubName,
    LabRegion,
    ProjectCategory,
    ProjectPriority,
    RoleName,
    SolverType,
    WorkflowStepKind,
)
from models.project_leader import ProjectLeader
from models.schedule import ScheduleRun, ScheduleRunProjectStep
from models.workflow import WorkflowStepTemplate
from scheduling.greedy import run_greedy_sgs
from scheduling.types import LeaderSpan
from services.project_leaders import engineer_inactive_weeks
from services.project_steps import sync_project_steps
from services.schedule_apply import persist_solved_run
from services.schedule_persistence import build_schedule_input_from_db
from tests._plan_week import TEST_WEEK
from tests.auth_helpers import (
    clear_current_principal_override,
    make_principal,
    override_current_principal,
)
from tests.factories import make_engineer, make_hub, make_project, make_user


@pytest.fixture(autouse=True)
def _cleanup():
    yield
    clear_current_principal_override()
    app.dependency_overrides.pop(get_db, None)


def _client(db_session) -> AsyncClient:
    async def _override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _act_as_super_admin(db_session) -> None:
    user = await make_user(db_session, RoleName.SUPER_ADMIN, hub_scope_all=True)
    override_current_principal(
        make_principal(RoleName.SUPER_ADMIN, user_id=user.id, email=user.email)
    )


class _W:
    pass


async def _world(db_session) -> Any:
    w: Any = _W()
    w.hub = await make_hub(db_session, name=HubName.RD_GREECE, lab_region=LabRegion.GREECE)
    cats = [EngineerAllowedCategory.C]
    w.elena = await make_engineer(db_session, w.hub, name="Elena", allowed_categories=cats)
    w.nikos = await make_engineer(db_session, w.hub, name="Nikos", allowed_categories=cats)
    w.maria = await make_engineer(db_session, w.hub, name="Maria", allowed_categories=cats)
    w.project = await make_project(
        db_session, w.hub, leader=w.elena, name="Handover", category=ProjectCategory.C,
        priority=ProjectPriority.P1,
    )
    w.other = await make_project(
        db_session, w.hub, leader=w.maria, name="Untouched", category=ProjectCategory.C,
        priority=ProjectPriority.P2,
    )
    for p in (w.project, w.other):
        await sync_project_steps(db_session, p, False)
    await db_session.flush()
    return w


async def _run(db_session) -> ScheduleRun:
    schedule_input = await build_schedule_input_from_db(db_session, current_week=TEST_WEEK)
    run = await persist_solved_run(
        db_session, schedule_input, run_greedy_sgs(schedule_input),
        solver=SolverType.GREEDY, trigger_reason="manual", actor_user_id=None, activate=True,
    )
    await db_session.flush()
    return run


async def _rows(
    db_session, run: ScheduleRun, project_id: uuid.UUID
) -> list[ScheduleRunProjectStep]:
    return list(
        (
            await db_session.execute(
                select(ScheduleRunProjectStep)
                .where(
                    ScheduleRunProjectStep.schedule_run_id == run.id,
                    ScheduleRunProjectStep.project_id == project_id,
                )
                .order_by(ScheduleRunProjectStep.sequence_order)
            )
        ).scalars()
    )


_COMPARED = (
    "step_template_id", "sequence_order", "duration_weeks", "start_week", "end_week",
    "assigned_engineer_id", "assigned_chamber_id", "eng_conflict", "chamber_overlap",
    "span_fte", "skipped", "pinned", "manual_overlap", "lab_hold_weeks", "passed",
    "leader_segments", "no_leader",
)


def _shape(rows: list[ScheduleRunProjectStep]) -> list[tuple[Any, ...]]:
    return [tuple(getattr(r, c) for c in _COMPARED) for r in rows]


async def _design_ids(db_session) -> set[str]:
    return set(
        (
            await db_session.execute(
                select(WorkflowStepTemplate.id).where(
                    WorkflowStepTemplate.kind == WorkflowStepKind.DESIGN
                )
            )
        ).scalars()
    )


async def _crossing_week(db_session, w) -> tuple[int, ScheduleRunProjectStep]:
    """A week `h` at which a design row of the project's baseline run (no
    schedule) starts and that row spans at least two weeks."""

    run = await _run(db_session)
    design = await _design_ids(db_session)
    for row in await _rows(db_session, run, w.project.id):
        if row.step_template_id in design and row.end_week > row.start_week and (
            row.assigned_engineer_id == w.elena.id
        ):
            return row.start_week, row
    pytest.skip("no multi-week design row in the baseline plan")


async def _deactivate(db_session, engineer: Engineer, week: int) -> None:
    engineer.active = False
    engineer.deactivated_at = datetime.now(UTC)
    engineer.deactivated_week = week
    engineer.deactivated_plan_year = 2026
    engineer.deactivation_reason = "other"
    db_session.add(
        EngineerInactivePeriod(engineer_id=engineer.id, from_plan_year=2026, from_week=week)
    )
    await db_session.flush()


# --- the run input --------------------------------------------------------------------


async def test_input_carries_schedule_and_inactive_weeks(db_session) -> None:
    w = await _world(db_session)
    db_session.add_all(
        [
            ProjectLeader(project_id=w.project.id, engineer_id=w.nikos.id, from_week=50,
                          to_week=None),
            ProjectLeader(project_id=w.project.id, engineer_id=w.elena.id, from_week=1,
                          to_week=49, time_pct=40),
        ]
    )
    # Elena was away weeks 11..15 of 2026 (deactivated in 10, back in 15).
    db_session.add(
        EngineerInactivePeriod(engineer_id=w.elena.id, from_plan_year=2026, from_week=10,
                               to_plan_year=2026, to_week=15, closed_at=datetime.now(UTC))
    )
    await db_session.flush()
    si = await build_schedule_input_from_db(db_session, current_week=TEST_WEEK)
    by_id = {p.project_id: p for p in si.projects}
    assert by_id[str(w.project.id)].leader_schedule == (
        LeaderSpan(engineer_id=str(w.elena.id), from_week=1, to_week=49),
        LeaderSpan(engineer_id=str(w.nikos.id), from_week=50, to_week=None),
    )
    assert by_id[str(w.other.id)].leader_schedule == ()
    engineers = {e.engineer_id: e for e in si.engineers}
    assert engineers[str(w.elena.id)].inactive_weeks == ((11, 15),)
    assert engineers[str(w.nikos.id)].inactive_weeks == ()
    # Maria is in no schedule: never read, kept empty (hash unchanged).
    assert engineers[str(w.maria.id)].inactive_weeks == ()


async def test_engineer_inactive_weeks_open_and_closed(db_session) -> None:
    w = await _world(db_session)
    db_session.add_all(
        [
            EngineerInactivePeriod(engineer_id=w.nikos.id, from_plan_year=2026, from_week=40,
                                   to_plan_year=2027, to_week=2, closed_at=datetime.now(UTC)),
            EngineerInactivePeriod(engineer_id=w.nikos.id, from_plan_year=2027, from_week=10),
            # Reactivated in the deactivation week: no inactive week.
            EngineerInactivePeriod(engineer_id=w.maria.id, from_plan_year=2026, from_week=5,
                                   to_plan_year=2026, to_week=5, closed_at=datetime.now(UTC)),
        ]
    )
    await db_session.flush()
    out = await engineer_inactive_weeks(db_session, [w.nikos.id, w.maria.id, w.elena.id])
    assert out == {w.nikos.id: ((41, 54), (63, None))}
    assert await engineer_inactive_weeks(db_session, []) == {}


# --- end to end -----------------------------------------------------------------------


async def test_handover_run_persists_segments_and_splits_load(db_session) -> None:
    w = await _world(db_session)
    h, baseline_row = await _crossing_week(db_session, w)
    db_session.add_all(
        [
            ProjectLeader(project_id=w.project.id, engineer_id=w.elena.id, from_week=1,
                          to_week=h),
            ProjectLeader(project_id=w.project.id, engineer_id=w.nikos.id, from_week=h + 1,
                          to_week=None),
        ]
    )
    await db_session.flush()
    run = await _run(db_session)
    rows = await _rows(db_session, run, w.project.id)
    [crossing] = [r for r in rows if r.step_template_id == baseline_row.step_template_id]
    assert crossing.start_week == h
    assert crossing.assigned_engineer_id == w.elena.id  # leader(start)
    # P65-R01: each segment stores its leader's FTE at run time (internal).
    assert crossing.leader_segments == [
        {"engineer_id": str(w.elena.id), "from_week": h, "to_week": h, "fte": 1.0},
        {"engineer_id": str(w.nikos.id), "from_week": h + 1, "to_week": crossing.end_week,
         "fte": 1.0},
    ]
    assert crossing.span_fte is None  # one FTE per segment
    assert crossing.no_leader is False
    # I70: no other row of the run carries segments.
    others = [
        r for r in (
            await db_session.execute(
                select(ScheduleRunProjectStep).where(
                    ScheduleRunProjectStep.schedule_run_id == run.id,
                    ScheduleRunProjectStep.project_id != w.project.id,
                )
            )
        ).scalars()
    ]
    assert all(r.leader_segments is None for r in others)

    await _act_as_super_admin(db_session)
    async with _client(db_session) as client:
        gantt = (await client.get("/gantt", params={"project_id": str(w.project.id)})).json()
        util = (await client.get("/capacity/engineer-utilization")).json()
        matrix = (await client.get("/capacity/utilization-matrix")).json()
        load = (await client.get("/planning/resource-load")).json()

    [g_row] = [r for r in gantt["rows"] if r["project_id"] == str(w.project.id)]
    [g_step] = [s for s in g_row["steps"] if s["step_id"] == crossing.step_template_id]
    assert g_step["assigned_engineer_name"] == "Elena"
    segments = g_step["leader_segments"]
    assert [(s["engineer_name"], s["from_week"], s["to_week"]) for s in segments] == [
        ("Elena", h, h), ("Nikos", h + 1, crossing.end_week)
    ]
    assert g_step["no_leader"] is False

    by_name = {e["name"]: e for e in util["engineers"]}
    elena_weeks = {c["week"]: c["booked"] for c in by_name["Elena"]["weeks"]}
    nikos_weeks = {c["week"]: c["booked"] for c in by_name["Nikos"]["weeks"]}
    assert elena_weeks[h] > 0 and nikos_weeks[h + 1] > 0
    for week in range(h + 1, min(crossing.end_week, 52) + 1):
        assert elena_weeks.get(week, 0) == 0, week  # never the start leader there
    design = await _design_ids(db_session)
    project_effort = sum(r.duration_weeks for r in rows if r.step_template_id in design
                         and not r.skipped)
    assert by_name["Elena"]["total_booked"] + by_name["Nikos"]["total_booked"] == pytest.approx(
        project_effort
    )

    busy = {e["engineer_id"]: set(e["busy_weeks"]) for e in matrix["engineers"]}
    assert h + 1 in busy[str(w.nikos.id)]
    assert h + 1 not in busy.get(str(w.elena.id), set())
    assert h in busy[str(w.elena.id)]

    loads = {e["name"]: e["load_weeks"] for e in load["engineers"]}
    assert loads["Nikos"] > 0
    assert loads["Elena"] + loads["Nikos"] == pytest.approx(project_effort, abs=0.02)


async def test_project_without_schedule_rows_are_byte_identical(db_session) -> None:
    w = await _world(db_session)
    before = _shape(await _rows(db_session, await _run(db_session), w.other.id))
    # A schedule on the OTHER project (its own leader for every week).
    db_session.add(
        ProjectLeader(project_id=w.project.id, engineer_id=w.elena.id, from_week=1, to_week=None)
    )
    await db_session.flush()
    run = await _run(db_session)
    assert _shape(await _rows(db_session, run, w.other.id)) == before
    assert all(r.leader_segments is None and r.no_leader is False
               for r in await _rows(db_session, run, w.other.id))


async def test_deactivated_leader_mid_row_books_nobody(db_session) -> None:
    w = await _world(db_session)
    h, _ = await _crossing_week(db_session, w)
    db_session.add_all(
        [
            ProjectLeader(project_id=w.project.id, engineer_id=w.elena.id, from_week=1,
                          to_week=h),
            ProjectLeader(project_id=w.project.id, engineer_id=w.nikos.id, from_week=h + 1,
                          to_week=None),
        ]
    )
    await db_session.flush()
    await _deactivate(db_session, w.nikos, TEST_WEEK)
    si = await build_schedule_input_from_db(db_session, current_week=TEST_WEEK)
    assert str(w.nikos.id) not in {e.engineer_id for e in si.engineers}  # I43
    run = await _run(db_session)
    rows = await _rows(db_session, run, w.project.id)
    for r in rows:
        assert r.assigned_engineer_id != w.nikos.id
        for seg in r.leader_segments or ():
            assert seg["engineer_id"] != str(w.nikos.id)
        if r.assigned_engineer_id == w.elena.id:
            assert r.end_week <= h  # Elena's range only


# --- P65-R01: per-week leader FTE on a handover row -----------------------------------


def test_spread_by_fte_never_above_the_week_fte() -> None:
    from services.run_step_effort import spread_by_fte

    fte = {42: 0.5, 43: 0.5, **{w: 0.75 for w in range(44, 48)}}
    assert spread_by_fte(42, 47, 4, fte) == {
        42: 0.5, 43: 0.5, 44: 0.75, 45: 0.75, 46: 0.75, 47: 0.75
    }
    # Exact decimals case (engine: 0.7 then 0.1, d = 1 -> 31..34).
    out = spread_by_fte(31, 34, 1, {31: 0.7, 32: 0.1, 33: 0.1, 34: 0.1})
    assert sum(out.values()) == pytest.approx(1)
    for cases in ((3, {31: 1.0, 32: 1.0, 33: 1.0}), (5, {w: 0.5 for w in range(1, 11)})):
        d, weights = cases
        got = spread_by_fte(min(weights), max(weights), d, weights)
        assert sum(got.values()) == pytest.approx(d)
        assert all(v <= weights[w] + 1e-9 for w, v in got.items())
    # A gap week books nothing.
    assert spread_by_fte(1, 3, 1, {1: 0.5, 3: 0.5}) == {1: 0.5, 2: 0.0, 3: 0.5}


async def _atul_nikhil(db_session) -> Any:
    """The gate's hand case: PDD design step, effort 4, Atul (0.5) leads
    42-43, Nikhil (0.75) 44-47, on a persisted active run."""

    w = await _world(db_session)
    w.atul = await make_engineer(
        db_session, w.hub, name="Atul", fte=0.5, allowed_categories=[EngineerAllowedCategory.C]
    )
    w.nikhil = await make_engineer(
        db_session, w.hub, name="Nikhil", fte=0.75,
        allowed_categories=[EngineerAllowedCategory.C],
    )
    w.run = await _run(db_session)
    design = await _design_ids(db_session)
    w.rows = await _rows(db_session, w.run, w.project.id)
    w.row = next(r for r in w.rows if r.step_template_id in design and not r.skipped)
    w.row.start_week, w.row.end_week, w.row.duration_weeks = 42, 47, 4
    w.row.assigned_engineer_id = w.atul.id
    w.row.span_fte = None
    w.row.leader_segments = [
        {"engineer_id": str(w.atul.id), "from_week": 42, "to_week": 43, "fte": 0.5},
        {"engineer_id": str(w.nikhil.id), "from_week": 44, "to_week": 47, "fte": 0.75},
    ]
    await db_session.flush()
    return w


async def test_atul_nikhil_capacity_and_planning(db_session) -> None:
    w = await _atul_nikhil(db_session)
    await _act_as_super_admin(db_session)
    async with _client(db_session) as client:
        util = (await client.get("/capacity/engineer-utilization")).json()
        load = (await client.get("/planning/resource-load")).json()
        gantt = (await client.get("/gantt", params={"project_id": str(w.project.id)})).json()
    by_name = {e["name"]: e for e in util["engineers"]}
    atul = {c["week"]: c["booked"] for c in by_name["Atul"]["weeks"] if c["booked"]}
    nikhil = {c["week"]: c["booked"] for c in by_name["Nikhil"]["weeks"] if c["booked"]}
    assert atul == {42: 0.5, 43: 0.5}
    assert nikhil == {44: 0.75, 45: 0.75, 46: 0.75, 47: 0.75}
    assert by_name["Atul"]["total_booked"] == pytest.approx(1.0)
    assert by_name["Nikhil"]["total_booked"] == pytest.approx(3.0)
    # No week above that week's leader FTE: Atul is at 100 %, never 157 %.
    assert all(c["utilization_pct"] <= 100.0 for c in by_name["Atul"]["weeks"])
    loads = {e["name"]: e["load_weeks"] for e in load["engineers"]}
    assert loads["Atul"] == pytest.approx(1.0)
    assert loads["Nikhil"] == pytest.approx(3.0)
    # The served Gantt segment shape is unchanged (no `fte`).
    [g_row] = [r for r in gantt["rows"] if r["project_id"] == str(w.project.id)]
    [g_step] = [s for s in g_row["steps"] if s["step_id"] == w.row.step_template_id]
    assert [set(s) for s in g_step["leader_segments"]] == [
        {"engineer_id", "engineer_name", "from_week", "to_week"}
    ] * 2


async def test_rows_without_segments_unchanged_and_frozen_handover_even(db_session) -> None:
    from services.run_step_effort import spread_effort, weekly_effort_for_rows

    w = await _atul_nikhil(db_session)
    plain = [r for r in w.rows if r.id != w.row.id and not r.skipped and r.duration_weeks > 0]
    effort = await weekly_effort_for_rows(db_session, w.run, plain)
    for r in plain:  # every row here is Not Started: the even spread, as before
        assert effort[r.id] == spread_effort(r.start_week, r.end_week, r.duration_weeks)

    w.project.frozen = True
    await db_session.flush()
    frozen = await weekly_effort_for_rows(db_session, w.run, [w.row])
    assert frozen[w.row.id] == {wk: 4 / 6 for wk in range(42, 48)}  # I10: even


async def test_run_persists_segment_fte(db_session) -> None:
    w = await _world(db_session)
    h, baseline_row = await _crossing_week(db_session, w)
    w.nikos.fte = 0.5
    db_session.add_all(
        [
            ProjectLeader(project_id=w.project.id, engineer_id=w.elena.id, from_week=1,
                          to_week=h),
            ProjectLeader(project_id=w.project.id, engineer_id=w.nikos.id, from_week=h + 1,
                          to_week=None),
        ]
    )
    await db_session.flush()
    run = await _run(db_session)
    [crossing] = [
        r for r in await _rows(db_session, run, w.project.id)
        if r.step_template_id == baseline_row.step_template_id
    ]
    assert [s["fte"] for s in crossing.leader_segments] == [1.0, 0.5]
    from services.run_step_effort import weekly_effort_for_rows

    weekly = (await weekly_effort_for_rows(db_session, run, [crossing]))[crossing.id]
    assert sum(weekly.values()) == pytest.approx(crossing.duration_weeks)
    for week, value in weekly.items():
        assert value <= (1.0 if week <= h else 0.5) + 1e-9, week
