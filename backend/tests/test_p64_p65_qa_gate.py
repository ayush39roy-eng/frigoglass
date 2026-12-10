"""P64-T05 / P65-T05 joint gate, qa-inspector leg: gaps found in the builders'
tests (ADR 0073 R64-1 / R64-8 / R64-11; ADR 0074 R65-1).

- R64-1: Portfolio Manager and Engineer get 403 on `POST /workflow-settings/
  steps/{id}` and nothing is written (the builder's test covers Admin and
  Hub Planner only; security-auditor Info note).
- R64-8 end to end: a project registered through `POST /projects` AFTER the
  add gets its own copy of the added step with the category weeks (and the
  lab room weeks), in `sequence_order`, Not Started; a greedy run schedules
  it by its kind.
- R64-11 readers: the added step appears in `sequence_order` on the Gantt
  (`GET /gantt`), the register popup (`GET /projects/{id}/register-steps`)
  and the Matrix's category timelines (`GET /workflow-settings/
  category-timelines`).
- R65-1: the PUT leaders write is Super Admin only for every non-SA role
  that can reach it, and a read-only role can still GET the schedule.
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import select

from api.db import get_db
from api.main import app
from models.audit import AuditLogEntry
from models.chamber import Chamber
from models.enums import (
    EngineerAllowedCategory,
    HubName,
    LabRegion,
    ProjectCategory,
    RoleName,
    SolverType,
    WorkflowStepStatus,
)
from models.project import Project
from models.project_leader import ProjectLeader
from models.workflow import ProjectWorkflowStep, WorkflowLeadTime, WorkflowStepTemplate
from scheduling.greedy import run_greedy_sgs
from services.schedule_apply import persist_solved_run
from services.schedule_persistence import build_schedule_input_from_db
from tests._plan_week import TEST_WEEK
from tests.auth_helpers import clear_current_principal_override
from tests.factories import make_engineer, make_hub, registration_body
from tests.p12_helpers import act_as, client_for, stepped_project

URL = "/workflow-settings/steps/PDD"


@pytest.fixture(autouse=True)
def _cleanup():
    yield
    clear_current_principal_override()
    app.dependency_overrides.pop(get_db, None)


async def _world(db) -> Any:
    greece = await make_hub(db, name=HubName.RD_GREECE, lab_region=LabRegion.GREECE)
    cats = [EngineerAllowedCategory(c) for c in ("A+", "A", "B", "C")]
    lead = await make_engineer(db, greece, name="Lead QA", allowed_categories=cats)
    db.add(
        Chamber(
            code="GR-CH-QA",
            lab_region=LabRegion.GREECE,
            max_concurrent=2,
            platforms=2,
            efficiency=1.0,
            maintenance_weeks=0,
            breakdown_weeks=0,
            calibration_weeks=0,
            allowed_stages=["PDD-F", "PDD-H"],
        )
    )
    await db.flush()
    return greece, lead


async def _rows(db, project_id) -> dict[str, ProjectWorkflowStep]:
    rows = (
        await db.execute(
            select(ProjectWorkflowStep)
            .where(ProjectWorkflowStep.project_id == project_id)
            .execution_options(populate_existing=True)
        )
    ).scalars()
    return {r.step_template_id: r for r in rows}


# --- R64-1: every non-Super-Admin role gets 403 ------------------------------------------


@pytest.mark.parametrize(
    "role",
    [RoleName.PORTFOLIO_MANAGER, RoleName.ENGINEER, RoleName.EXECUTIVE_VIEWER, RoleName.AUDITOR],
)
async def test_add_step_403_for_pm_engineer_and_viewers(db_session, role) -> None:
    greece, lead = await _world(db_session)
    p = await stepped_project(db_session, greece, name="Untouched", leader=lead,
                              category=ProjectCategory.B)  # fmt: skip
    before = {k: r.sequence_order for k, r in (await _rows(db_session, p.id)).items()}
    await act_as(db_session, role)
    async with client_for(db_session) as client:
        resp = await client.post(
            URL, json={"name": "Sneaky", "kind": "design", "insert_after_step_id": "PDD-E"}
        )
    assert resp.status_code == 403, resp.text
    tpl = set((await db_session.execute(select(WorkflowStepTemplate.id))).scalars())
    assert "PDD-O" not in tpl
    lts = (
        (
            await db_session.execute(
                select(WorkflowLeadTime).where(WorkflowLeadTime.step_id == "PDD-O")
            )
        )
        .scalars()
        .all()
    )
    assert lts == []
    assert {k: r.sequence_order for k, r in (await _rows(db_session, p.id)).items()} == before
    audits = (
        (
            await db_session.execute(
                select(AuditLogEntry).where(AuditLogEntry.action == "workflow_step.add")
            )
        )
        .scalars()
        .all()
    )
    assert audits == []


# --- R64-8 / R64-11: a project registered after the add; readers ---------------------------


async def test_project_registered_after_the_add_gets_category_weeks_and_readers_show_it(
    db_session,
) -> None:
    greece, lead = await _world(db_session)
    existing = await stepped_project(db_session, greece, name="Existing", leader=lead,
                                     category=ProjectCategory.B)  # fmt: skip

    await act_as(db_session, RoleName.SUPER_ADMIN)
    async with client_for(db_session) as client:
        added = await client.post(
            URL,
            json={"name": "Tooling review", "kind": "design", "insert_after_step_id": "PDD-E",
                  "weeks_by_category": {"A": 4, "B": 3}},
        )  # fmt: skip
        assert added.status_code == 201, added.text
        assert added.json()["step_id"] == "PDD-O"
        lab = await client.post(
            URL,
            json={"name": "Soak room", "kind": "lab", "insert_after_step_id": "PDD-N",
                  "weeks_by_category": {"A": 2}, "lab_hold_weeks_by_category": {"A": 1}},
        )  # fmt: skip
        assert lab.status_code == 201, lab.text
        assert lab.json()["step_id"] == "PDD-P"

        reg = await client.post(
            "/projects",
            json=registration_body(greece, lead, name="Registered after add", category="A"),
        )
        assert reg.status_code == 201, reg.text
        new_id = reg.json()["id"]

    new_rows = await _rows(db_session, new_id)
    # R64-8: a new copy takes the category weeks (A), not 0.
    o, p_ = new_rows["PDD-O"], new_rows["PDD-P"]
    assert (o.sequence_order, o.status, o.plan_weeks, o.excluded, o.actual_start_week) == (
        6,
        WorkflowStepStatus.NOT_STARTED,
        4,
        False,
        None,
    )
    assert (p_.sequence_order, p_.plan_weeks, p_.plan_lab_hold_weeks) == (16, 2, 1)
    assert sorted(r.sequence_order for r in new_rows.values()) == list(range(1, 17))
    assert new_rows["PDD-F"].sequence_order == 7
    # The existing project keeps the 0-week copy (R64-7).
    old_rows = await _rows(db_session, existing.id)
    assert (old_rows["PDD-O"].plan_weeks, old_rows["PDD-P"].plan_weeks) == (0, 0)

    # R64-9: no chamber ticks the new lab step P (2 weeks for A), so the new
    # project is LEFT_OUT `no_chamber` on PDD-P, exactly as for any lab step.
    si = await build_schedule_input_from_db(db_session, current_week=TEST_WEEK)
    left = next(x for x in run_greedy_sgs(si).project_outcomes if x.project_id == str(new_id))
    assert left.left_out and left.no_chamber_step_id == "PDD-P"
    # A Super Admin ticks PDD-P on the chamber: it then schedules.
    chamber = (
        await db_session.execute(select(Chamber).where(Chamber.code == "GR-CH-QA"))
    ).scalar_one()
    chamber.allowed_stages = [*chamber.allowed_stages, "PDD-P"]
    await db_session.flush()

    # A greedy run schedules the new project's O as a design step (R64-9):
    # the leader, 4 weeks at FTE 1.0, after E; P books the chamber.
    si = await build_schedule_input_from_db(db_session, current_week=TEST_WEEK)
    out = run_greedy_sgs(si)
    outcome = next(x for x in out.project_outcomes if x.project_id == str(new_id))
    steps = {s.step_id: s for s in outcome.steps}
    so = steps["PDD-O"]
    assert not so.skipped and so.duration_weeks == 4
    assert so.assigned_engineer_id == str(lead.id)
    assert so.start_week > steps["PDD-E"].end_week
    assert not outcome.left_out
    sp = steps["PDD-P"]
    assert (sp.skipped, sp.duration_weeks, sp.assigned_engineer_id) == (False, 2, None)
    assert sp.assigned_chamber_id is not None and sp.lab_hold_weeks == 1
    assert sp.start_week > steps["PDD-N"].end_week
    old_outcome = next(x for x in out.project_outcomes if x.project_id == str(existing.id))
    assert {s.step_id: s for s in old_outcome.steps}["PDD-O"].skipped
    await persist_solved_run(
        db_session, si, out, solver=SolverType.GREEDY, trigger_reason="manual",
        actor_user_id=None, activate=True,
    )  # fmt: skip
    await db_session.flush()

    await act_as(db_session, RoleName.ADMIN)
    async with client_for(db_session) as client:
        gantt = (await client.get("/gantt", params={"project_id": new_id})).json()
        popup = await client.get(f"/projects/{new_id}/register-steps")
        timelines = await client.get("/workflow-settings/category-timelines")
    # Gantt: 16 step rows in sequence_order, O sixth, P last.
    [row] = [r for r in gantt["rows"] if r["project_id"] == new_id]
    served = [s["step_id"] for s in sorted(row["steps"], key=lambda s: s["sequence_order"])]
    assert len(served) == 16
    assert served[5] == "PDD-O" and served[-1] == "PDD-P"
    [g_o] = [s for s in row["steps"] if s["step_id"] == "PDD-O"]
    assert (g_o["step_name"], g_o["kind"], g_o["skipped"], g_o["duration_weeks"]) == (
        "Tooling review",
        "design",
        False,
        4,
    )
    # Register popup: the step chips list the added steps in workflow order.
    assert popup.status_code == 200, popup.text
    codes = [s["step_code"] for s in popup.json()["steps"]]
    assert codes[5] == "PDD-O" and codes[-1] == "PDD-P" and len(codes) == 16
    chip = popup.json()["steps"][5]
    assert (chip["step_name"], chip["status"], chip["step_excluded"]) == (
        "Tooling review",
        "Not Started",
        False,
    )
    # Matrix category timelines: A carries O at 4 weeks, B at 3, in order.
    assert timelines.status_code == 200, timelines.text
    by_cat = {t["category"]: t for t in timelines.json() if t["workflow_id"] == "PDD"}
    for cat, weeks in (("A", 4), ("B", 3), ("C", 0)):
        steps_t = by_cat[cat]["steps"]
        assert [s["code"] for s in steps_t][5] == "PDD-O"
        assert steps_t[5]["duration_weeks"] == weeks
        assert steps_t[-1]["code"] == "PDD-P"


# --- R65-1: PUT leaders is Super Admin only; readers may GET --------------------------------


@pytest.mark.parametrize(
    "role", [RoleName.PORTFOLIO_MANAGER, RoleName.HUB_PLANNER, RoleName.EXECUTIVE_VIEWER]
)
async def test_put_leaders_refused_for_non_super_admin_writes_nothing(db_session, role) -> None:
    greece, lead = await _world(db_session)
    p = await stepped_project(db_session, greece, name="Lead sched", leader=lead,
                              category=ProjectCategory.B)  # fmt: skip
    await act_as(db_session, role)
    async with client_for(db_session) as client:
        resp = await client.put(
            f"/projects/{p.id}/leaders",
            json={"base_version": None,
                  "rows": [{"engineer_id": str(lead.id), "from_week": 1, "to_week": None}]},
        )  # fmt: skip
        got = await client.get(f"/projects/{p.id}/leaders")
    assert resp.status_code == 403, resp.text
    stored = (
        (await db_session.execute(select(ProjectLeader).where(ProjectLeader.project_id == p.id)))
        .scalars()
        .all()
    )
    assert stored == []
    await db_session.refresh(p)
    assert isinstance(p, Project) and p.has_leader_schedule is False
    # Reading stays open to the roles that can see the Workspace.
    if got.status_code == 200:
        assert got.json()["rows"] == []
    else:
        assert got.status_code in (403, 404)


# --- P65-R01 (R65-8 as amended): an In Progress handover tail; stored-segment fallbacks ---


def test_in_progress_handover_tail_is_fte_weighted_and_never_above_the_week_fte() -> None:
    """Hand case (the auditor's seeded row): PDD-E d = 4 on 42..47, Atul 0.5 on
    42..43, Nikhil 0.75 on 44..47. In Progress with the tail from 44 and 3
    weeks left: the 1 done week spreads evenly before the tail (0.5 / 0.5),
    the 3 left go at Nikhil's FTE (0.75 x 4). Sum = 4; no week above its FTE."""

    from types import SimpleNamespace

    from services.run_step_effort import _tail_by_fte, segment_fte_by_week

    segs = [
        {"engineer_id": "atul", "from_week": 42, "to_week": 43, "fte": 0.5},
        {"engineer_id": "nikhil", "from_week": 44, "to_week": 47, "fte": 0.75},
    ]
    fte = segment_fte_by_week(segs)
    assert fte == {42: 0.5, 43: 0.5, 44: 0.75, 45: 0.75, 46: 0.75, 47: 0.75}
    row = SimpleNamespace(start_week=42, end_week=47, duration_weeks=4)
    tail = _tail_by_fte(row, 44, 3, fte)  # type: ignore[arg-type]
    assert tail == {42: 0.5, 43: 0.5, 44: 0.75, 45: 0.75, 46: 0.75, 47: 0.75}
    assert sum(tail.values()) == pytest.approx(4)
    assert all(tail[w] <= fte[w] + 1e-9 for w in tail)
    # Tail at the row start (nothing done yet): the whole row FTE-weighted,
    # remainder on the last led week.
    whole = _tail_by_fte(row, 42, 4, fte)  # type: ignore[arg-type]
    assert whole == {42: 0.5, 43: 0.5, 44: 0.75, 45: 0.75, 46: 0.75, 47: 0.75}
    # Nothing left: no split, the whole row FTE-weighted.
    assert sum(_tail_by_fte(row, 44, 0, fte).values()) == pytest.approx(4)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "segments",
    [
        None,
        [],
        [{"engineer_id": "a", "from_week": 1, "to_week": 2}],  # pre-R01 row: no fte
        [{"engineer_id": "a", "from_week": 1, "to_week": 2, "fte": 0}],
        [{"engineer_id": "a", "from_week": "x", "to_week": 2, "fte": 1}],
        [{"engineer_id": "a", "from_week": 1, "to_week": 2, "fte": None}],
    ],
)
def test_segment_fte_falls_back_to_the_even_spread(segments) -> None:
    from services.run_step_effort import segment_fte_by_week

    assert segment_fte_by_week(segments) is None
