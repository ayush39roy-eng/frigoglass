"""P69-T03: project-only steps, backend (ADR 0078, DOMAIN_RULES "Project-only
steps" R69-1 … R69-10 and I74, as ruled in MEMORY "P68-T02").

- `GET/POST /projects/{id}/steps`, `PATCH/DELETE /projects/{id}/steps/{sid}`:
  rows, ids, row-order shift, audit, stale, recalc dispatch, warnings, every
  422 code, RBAC and hub scope;
- I74: a 0-week add with the default precedence leaves the plan unchanged;
- removal bridges predecessors and shifts back;
- global readers exclude project-only rows (reference list, Workflow
  Settings, the chamber `allowed_stages` validator, the steps PUT set);
- R64-4 amended (a workflow-wide add on a project with project-only steps)
  and R69-6 (a global precedence edit that breaks a project's DAG -> 422
  `CYCLE` naming it); a hub change switching workflow -> 422
  `PROJECT_STEPS_PRESENT`;
- engine input (`extra_steps`, `step_order`), migration p76a up/down/up.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import func, select

import services.priority_move as priority_move
from api.db import get_db
from api.main import app
from models.audit import AuditLogEntry
from models.chamber import Chamber
from models.enums import (
    EngineerAllowedCategory,
    HubName,
    LabRegion,
    ProjectCategory,
    ProjectPriority,
    ProjectStatus,
    RoleName,
    WorkflowStepStatus,
)
from models.project import Project
from models.project_step_helper import ProjectStepHelper
from models.workflow import ProjectWorkflowStep, WorkflowStepTemplate
from scheduling import run_greedy_sgs
from services.project_steps import sync_project_steps
from services.schedule_persistence import build_schedule_input_from_db
from tests._plan_week import TEST_WEEK
from tests.auth_helpers import clear_current_principal_override
from tests.conftest import run_alembic
from tests.factories import make_engineer, make_hub, make_project
from tests.p12_helpers import act_as, client_for
from workers.schedule_tasks import run_greedy_schedule


@pytest.fixture(autouse=True)
def _cleanup():
    yield
    clear_current_principal_override()
    app.dependency_overrides.pop(get_db, None)


@pytest.fixture
def dispatch(monkeypatch):
    calls: list[Any] = []

    def _fake_delay(*args, **kwargs):
        calls.append((args, kwargs))
        return SimpleNamespace(id=f"celery-task-{len(calls)}")

    monkeypatch.setattr(run_greedy_schedule, "delay", _fake_delay)
    monkeypatch.setattr(priority_move, "publish_progress", lambda *a, **k: None)
    return calls


async def _world(db) -> SimpleNamespace:
    greece = await make_hub(db, name=HubName.RD_GREECE, lab_region=LabRegion.GREECE)
    india = await make_hub(db, name=HubName.PD_INDIA, lab_region=LabRegion.INDIA)
    seitek = await make_hub(
        db, name=HubName.OEM_SEITEK, lab_region=LabRegion.GREECE, is_oem=True,
        capacity_hub=greece,
    )
    cats = [EngineerAllowedCategory(c) for c in ("A+", "A", "B", "C")]
    lead = await make_engineer(db, greece, name="Lead", allowed_categories=cats)
    helper = await make_engineer(db, greece, name="Helper", allowed_categories=cats)

    def chamber(code: str, region: LabRegion) -> Chamber:
        return Chamber(
            code=code, lab_region=region, max_concurrent=2, platforms=2, efficiency=1.0,
            maintenance_weeks=0, breakdown_weeks=0, calibration_weeks=0,
            allowed_stages=["PDD-F", "PDD-H"],
        )

    gr_ch, in_ch = chamber("GR-CH-P69", LabRegion.GREECE), chamber("IN-CH-P69", LabRegion.INDIA)
    db.add_all([gr_ch, in_ch])
    project = await make_project(
        db, greece, leader=lead, name="Own steps", category=ProjectCategory.C,
        priority=ProjectPriority.P2, schedule_stale=False,
    )
    await sync_project_steps(db, project, False)
    await db.flush()
    return SimpleNamespace(
        greece=greece, india=india, seitek=seitek, lead=lead, helper=helper,
        gr_ch=gr_ch, in_ch=in_ch, project=project,
    )


def _url(w, sid: str | None = None) -> str:
    base = f"/projects/{w.project.id}/steps"
    return base if sid is None else f"{base}/{sid}"


async def _rows(db, pid) -> list[tuple[int, str]]:
    return [
        (r.sequence_order, r.step_template_id)
        for r in (
            await db.execute(
                select(ProjectWorkflowStep)
                .where(ProjectWorkflowStep.project_id == pid)
                .order_by(ProjectWorkflowStep.sequence_order)
                .execution_options(populate_existing=True)
            )
        ).scalars()
    ]


async def _audit(db, action: str) -> list[AuditLogEntry]:
    return list(
        (await db.execute(select(AuditLogEntry).where(AuditLogEntry.action == action))).scalars()
    )


async def _add(client, w, **body: Any):
    payload = {"name": "Customer review", "kind": "elapsed", "insert_after_step_id": "PDD-C"}
    payload.update(body)
    return await client.post(_url(w), json=payload)


# --- add ---------------------------------------------------------------------------------


async def test_add_default_precedence_rows_audit_stale_recalc(db_session, dispatch) -> None:
    w = await _world(db_session)
    before = await _rows(db_session, w.project.id)
    await act_as(db_session, RoleName.ADMIN)
    async with client_for(db_session) as client:
        r = await _add(client, w)
        listed = await client.get(_url(w))
    assert r.status_code == 201, r.text
    body = r.json()
    step = body["step"]
    sid = step["step_id"]
    assert sid.startswith("PS-") and step["is_project_step"] is True
    assert step["predecessor_ids"] == ["PDD-C"]
    assert step["code"] == "CUSTOMER_REVIEW"
    assert step["weeks"] == 0 and step["status"] == "Not Started"
    assert body["warnings"] == []  # 0 weeks, default precedence (I74)
    assert body["recalc_status"] in ("queued", "deferred", "not_needed")
    assert r.headers.get("X-Schedule-Recalc") == body["recalc_status"]
    if body["recalc_status"] == "queued":
        assert len(dispatch) == 1
    after = await _rows(db_session, w.project.id)
    c_seq = dict((s, q) for q, s in before)["PDD-C"]
    assert (c_seq + 1, sid) in after
    assert len(after) == len(before) + 1
    assert [s for _q, s in after if s != sid] == [s for _q, s in before]
    assert listed.status_code == 200
    got = listed.json()
    assert got["project_step_count"] == 1 and got["project_step_limit"] == 10
    assert [s["step_id"] for s in got["steps"]] == [s for _q, s in after]
    # The default successors of PDD-C now wait on the new step too.
    succs = [s for s in got["steps"] if sid in s["predecessor_ids"]]
    assert succs and all("PDD-C" in s["predecessor_ids"] for s in succs)
    [audit] = await _audit(db_session, "project_step.add")
    assert audit.entity_id == str(w.project.id) and audit.hub_id == w.greece.id
    assert audit.after_state["step"]["step_id"] == sid
    tpl = await db_session.get(WorkflowStepTemplate, sid)
    assert tpl is not None and tpl.project_id == w.project.id and tpl.workflow_id == "PDD"


async def test_ids_are_never_reused_and_weeks_warn(db_session, dispatch) -> None:
    w = await _world(db_session)
    await act_as(db_session, RoleName.ADMIN)
    async with client_for(db_session) as client:
        a = (await _add(client, w, name="One")).json()["step"]["step_id"]
        assert (await client.delete(_url(w, a))).status_code == 200
        b = await _add(client, w, name="Two", weeks=3, kind="design")
    assert b.status_code == 201, b.text
    assert b.json()["step"]["step_id"] != a
    assert "moves_plan" in b.json()["warnings"]


async def test_i74_zero_week_add_leaves_the_plan_unchanged(db_session, dispatch) -> None:
    w = await _world(db_session)
    si0 = await build_schedule_input_from_db(db_session, current_week=TEST_WEEK)
    out0 = run_greedy_sgs(si0)
    await act_as(db_session, RoleName.ADMIN)
    async with client_for(db_session) as client:
        r = await _add(client, w, kind="design", insert_after_step_id="PDD-E")
    assert r.status_code == 201, r.text
    si1 = await build_schedule_input_from_db(db_session, current_week=TEST_WEEK)
    [p1] = [p for p in si1.projects if p.project_id == str(w.project.id)]
    assert [s.step_id for s in p1.extra_steps] == [r.json()["step"]["step_id"]]
    assert p1.step_order and r.json()["step"]["step_id"] in p1.step_order
    out1 = run_greedy_sgs(si1)

    def plan(out) -> tuple:
        [o] = [o for o in out.project_outcomes if o.project_id == str(w.project.id)]
        steps = {
            s.step_id: (s.start_week, s.end_week)
            for s in o.steps
            if not s.step_id.startswith("PS-")
        }
        return steps, o.end_week, o.projected_end_week

    assert plan(out1) == plan(out0)


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({"name": "Concept"}, "DUPLICATE_STEP_NAME"),
        ({"code": "bad code"}, "BAD_CODE"),
        ({"insert_after_step_id": "PDD-Z"}, "BAD_PREDECESSOR"),
        ({"predecessor_ids": ["PDD-Y"]}, "BAD_PREDECESSOR"),
        ({"predecessor_ids": []}, "EMPTY_PREDECESSORS"),
        ({"predecessor_ids": ["PDD-C"], "successor_ids": ["PDD-C"]}, "CYCLE"),
        ({"predecessor_ids": ["PDD-H"], "successor_ids": ["PDD-B"]}, "CYCLE"),
        ({"weeks": 105}, "BAD_WEEKS"),
        ({"weeks": 2, "lab_hold_weeks": 1}, "LAB_HOLD_NOT_LAB"),
        ({"kind": "lab", "weeks": 2, "lab_hold_weeks": 3}, "LAB_HOLD_RANGE"),
        ({"kind": "lab", "weeks": 2}, "PROJECT_STEP_NO_CHAMBER"),
    ],
)
async def test_add_rejections(db_session, dispatch, body, code) -> None:
    w = await _world(db_session)
    names = {t.name for t in (await db_session.execute(select(WorkflowStepTemplate))).scalars()}
    if body.get("name") == "Concept" and "Concept" not in names:
        body = {"name": sorted(names)[0]}
    await act_as(db_session, RoleName.ADMIN)
    async with client_for(db_session) as client:
        r = await _add(client, w, **body)
    assert r.status_code == 422, r.text
    assert r.json()["code"] == code
    assert await db_session.scalar(
        select(func.count()).select_from(WorkflowStepTemplate)
        .where(WorkflowStepTemplate.project_id.is_not(None))
    ) == 0


async def test_lab_chambers_must_be_in_region(db_session, dispatch) -> None:
    w = await _world(db_session)
    await act_as(db_session, RoleName.ADMIN)
    async with client_for(db_session) as client:
        bad = await _add(client, w, kind="lab", weeks=2, chamber_ids=[str(w.in_ch.id)])
        not_lab = await _add(client, w, kind="design", chamber_ids=[str(w.gr_ch.id)])
        ok = await _add(client, w, kind="lab", weeks=2, chamber_ids=[str(w.gr_ch.id)])
    assert bad.status_code == 422, bad.text
    assert bad.json()["code"] == "CHAMBER_NOT_IN_REGION", bad.text
    assert not_lab.status_code == 422 and not_lab.json()["code"] == "CHAMBERS_NOT_LAB"
    assert ok.status_code == 201, ok.text
    assert ok.json()["step"]["chamber_ids"] == [str(w.gr_ch.id)]
    si = await build_schedule_input_from_db(db_session, current_week=TEST_WEEK)
    [p] = [p for p in si.projects if p.project_id == str(w.project.id)]
    assert p.extra_steps[0].chamber_ids == (str(w.gr_ch.id),)


async def test_limit_of_ten(db_session, dispatch) -> None:
    w = await _world(db_session)
    await act_as(db_session, RoleName.ADMIN)
    async with client_for(db_session) as client:
        for i in range(10):
            r = await _add(client, w, name=f"Own {i}")
            assert r.status_code == 201, r.text
        over = await _add(client, w, name="Own 10")
    assert over.status_code == 422 and over.json()["code"] == "PROJECT_STEP_LIMIT"


@pytest.mark.parametrize("role", [RoleName.ENGINEER, RoleName.EXECUTIVE_VIEWER])
async def test_non_editors_cannot_add(db_session, dispatch, role) -> None:
    w = await _world(db_session)
    await act_as(db_session, role)
    async with client_for(db_session) as client:
        r = await _add(client, w)
    assert r.status_code in (403, 404)


async def test_out_of_scope_hub_planner_404(db_session, dispatch) -> None:
    w = await _world(db_session)
    await act_as(db_session, RoleName.HUB_PLANNER, hub_ids=[w.india.id])
    async with client_for(db_session) as client:
        r = await _add(client, w)
        g = await client.get(_url(w))
    assert r.status_code == 404 and g.status_code == 404


# --- edit ---------------------------------------------------------------------------------


async def test_edit_name_weeks_and_kind_guards(db_session, dispatch) -> None:
    w = await _world(db_session)
    await act_as(db_session, RoleName.ADMIN)
    async with client_for(db_session) as client:
        sid = (await _add(client, w, kind="design")).json()["step"]["step_id"]
        r = await client.patch(_url(w, sid), json={"name": "Renamed", "weeks": 2})
        assert r.status_code == 200, r.text
        assert r.json()["step"]["name"] == "Renamed" and r.json()["step"]["weeks"] == 2
        assert "moves_plan" in r.json()["warnings"]
        db_session.add(ProjectStepHelper(
            project_id=w.project.id, step_id=sid, engineer_id=w.helper.id, help_days=5,
            unit="weeks", added_week=TEST_WEEK,
        ))
        await db_session.commit()
        helpers = await client.patch(_url(w, sid), json={"kind": "elapsed"})
        cyc = await client.patch(_url(w, sid), json={"successor_ids": ["PDD-A"]})
        missing = await client.patch(_url(w, "PS-999999"), json={"name": "X"})
        global_ = await client.patch(_url(w, "PDD-A"), json={"name": "X"})
    assert helpers.status_code == 422 and helpers.json()["code"] == "PROJECT_STEP_HAS_HELPERS"
    assert cyc.status_code == 422 and cyc.json()["code"] == "CYCLE"
    assert missing.status_code == 404 and global_.status_code == 404
    [audit] = await _audit(db_session, "project_step.update")
    assert audit.before_state["step"]["name"] == "Customer review"
    assert audit.after_state["step"]["name"] == "Renamed"


async def test_edit_kind_blocked_with_progress(db_session, dispatch) -> None:
    w = await _world(db_session)
    await act_as(db_session, RoleName.ADMIN)
    async with client_for(db_session) as client:
        sid = (await _add(client, w)).json()["step"]["step_id"]
        row = (await db_session.execute(select(ProjectWorkflowStep).where(
            ProjectWorkflowStep.step_template_id == sid))).scalar_one()
        row.status = WorkflowStepStatus.IN_PROGRESS
        row.actual_start_week = 20
        row.percent_complete = 10
        await db_session.commit()
        r = await client.patch(_url(w, sid), json={"kind": "design"})
    assert r.status_code == 422 and r.json()["code"] == "PROJECT_STEP_HAS_PROGRESS"


# --- remove -------------------------------------------------------------------------------


async def test_remove_bridges_and_shifts_back(db_session, dispatch) -> None:
    w = await _world(db_session)
    before = await _rows(db_session, w.project.id)
    await act_as(db_session, RoleName.ADMIN)
    async with client_for(db_session) as client:
        a = (await _add(client, w, name="First")).json()["step"]["step_id"]
        b = (await _add(client, w, name="Second", insert_after_step_id=a,
                        predecessor_ids=[a])).json()["step"]["step_id"]
        db_session.add(ProjectStepHelper(
            project_id=w.project.id, step_id="PDD-C", engineer_id=w.helper.id, help_days=5,
            unit="weeks", added_week=TEST_WEEK,
        ))
        await db_session.commit()
        r = await client.delete(_url(w, a))
        again = await client.delete(_url(w, a))
    assert r.status_code == 200, r.text
    assert r.json()["step"] is None
    second = await db_session.get(WorkflowStepTemplate, b, populate_existing=True)
    assert second is not None and second.predecessor_ids == ["PDD-C"]  # bridged
    removed = await db_session.get(WorkflowStepTemplate, a, populate_existing=True)
    assert removed is not None and removed.removed_at is not None
    rows = await _rows(db_session, w.project.id)
    assert [s for _q, s in rows if s != b] == [s for _q, s in before]
    assert sorted(q for q, _s in rows) == list(range(1, len(rows) + 1))
    assert again.status_code == 404
    [audit] = await _audit(db_session, "project_step.remove")
    assert audit.after_state["bridged_predecessors"] == {b: ["PDD-C"]}


# --- global readers, global edits ---------------------------------------------------------


async def test_global_readers_exclude_project_steps(db_session, dispatch) -> None:
    w = await _world(db_session)
    await act_as(db_session, RoleName.SUPER_ADMIN)
    async with client_for(db_session) as client:
        sid = (await _add(client, w)).json()["step"]["step_id"]
        ref = await client.get("/workflow-step-templates")
        settings = await client.get("/workflow-settings")
        ch = await client.patch(f"/chambers/{w.gr_ch.id}",
                                json={"allowed_stages": ["PDD-F", sid]})
        tpl = (await db_session.execute(
            select(WorkflowStepTemplate).where(
                WorkflowStepTemplate.workflow_id == "PDD",
                WorkflowStepTemplate.project_id.is_(None),
            ).order_by(WorkflowStepTemplate.sequence_order)
        )).scalars().all()
        steps = [{"step_id": t.id, "kind": t.kind.value,
                  "predecessor_ids": list(t.predecessor_ids)} for t in tpl]
        put = await client.put("/workflow-settings/steps/PDD", json={"steps": steps})
    assert ref.status_code == 200
    assert sid not in ref.text
    assert settings.status_code == 200 and sid not in settings.text
    assert ch.status_code == 422, ch.text
    assert put.status_code == 200, put.text


async def test_global_precedence_edit_that_breaks_a_project_is_refused(
    db_session, dispatch
) -> None:
    w = await _world(db_session)
    await act_as(db_session, RoleName.SUPER_ADMIN)
    tpl = (await db_session.execute(
        select(WorkflowStepTemplate).where(
            WorkflowStepTemplate.workflow_id == "PDD",
            WorkflowStepTemplate.project_id.is_(None),
        ).order_by(WorkflowStepTemplate.sequence_order)
    )).scalars().all()
    ids = [t.id for t in tpl]
    first, second = ids[0], ids[1]
    async with client_for(db_session) as client:
        # Own step after `second`, before `ids[2]`.
        r = await _add(client, w, insert_after_step_id=second, predecessor_ids=[second],
                       successor_ids=[ids[2]])
        assert r.status_code == 201, r.text
        sid = r.json()["step"]["step_id"]
        # Make `second` wait on `ids[2]`: ids[2] -> second -> sid -> ids[2].
        steps = []
        for t in tpl:
            preds = list(t.predecessor_ids)
            if t.id == second:
                preds = [first, ids[2]]
            if t.id == ids[2]:
                preds = [p for p in preds if p != second] or [first]
            steps.append({"step_id": t.id, "kind": t.kind.value, "predecessor_ids": preds})
        put = await client.put("/workflow-settings/steps/PDD", json={"steps": steps})
    assert put.status_code == 422, put.text
    assert put.json()["code"] == "CYCLE"
    assert "Own steps" in put.json()["detail"] or "Own steps" in put.text
    assert sid


async def test_workflow_add_inserts_after_the_projects_own_row(db_session, dispatch) -> None:
    w = await _world(db_session)
    await act_as(db_session, RoleName.SUPER_ADMIN)
    async with client_for(db_session) as client:
        sid = (await _add(client, w, insert_after_step_id="PDD-C")).json()["step"]["step_id"]
        r = await client.post("/workflow-settings/steps/PDD", json={
            "name": "Global added", "kind": "elapsed", "insert_after_step_id": "PDD-C",
        })
    assert r.status_code == 201, r.text
    new_id = r.json()["step"]["step_id"] if "step" in r.json() else r.json()["step_id"]
    order = [s for _q, s in await _rows(db_session, w.project.id)]
    assert order[order.index("PDD-C") + 1] == new_id
    assert order[order.index(new_id) + 1] == sid
    rows = await _rows(db_session, w.project.id)
    assert sorted(q for q, _s in rows) == list(range(1, len(rows) + 1))


async def test_hub_change_switching_workflow_refused(db_session, dispatch) -> None:
    w = await _world(db_session)
    await act_as(db_session, RoleName.SUPER_ADMIN)
    async with client_for(db_session) as client:
        assert (await _add(client, w)).status_code == 201
        r = await client.patch(f"/projects/{w.project.id}", json={"hub_id": str(w.seitek.id)})
    assert r.status_code == 422, r.text
    assert r.json()["code"] == "PROJECT_STEPS_PRESENT"


async def test_non_schedulable_project_needs_no_recalc(db_session, dispatch) -> None:
    w = await _world(db_session)
    w.project = await make_project(
        db_session, w.greece, leader=w.lead, name="Held", category=ProjectCategory.C,
        priority=ProjectPriority.P2, status=ProjectStatus.ON_HOLD,
    )
    await sync_project_steps(db_session, w.project, False)
    await db_session.commit()
    await act_as(db_session, RoleName.ADMIN)
    async with client_for(db_session) as client:
        r = await _add(client, w)
    assert r.status_code == 201, r.text
    assert r.json()["recalc_status"] == "not_needed" and dispatch == []
    assert (await db_session.get(Project, w.project.id, populate_existing=True)).status


# --- migration ----------------------------------------------------------------------------


def test_p76a_migration_up_down_up() -> None:
    import asyncio

    import asyncpg
    from testcontainers.postgres import PostgresContainer

    def q(url: str, sql: str) -> Any:
        async def _run() -> Any:
            conn = await asyncpg.connect(url.replace("postgresql+asyncpg", "postgresql"))
            try:
                return await conn.fetchval(sql)
            finally:
                await conn.close()

        return asyncio.run(_run())

    with PostgresContainer("postgres:17", driver="asyncpg") as pg:
        url = pg.get_connection_url()
        # P70: p76a is no longer head (p77a follows it).
        r = run_alembic(["upgrade", "p76a_helpers_project_steps"], url)
        assert r.returncode == 0, r.stderr
        assert q(url, "SELECT version_num FROM alembic_version") == "p76a_helpers_project_steps"
        assert q(url, "SELECT to_regclass('project_step_helpers') IS NOT NULL")
        assert q(url, "SELECT count(*) FROM information_schema.sequences "
                      "WHERE sequence_name = 'project_step_id_seq'") == 1
        assert q(url, "SELECT count(*) FROM information_schema.columns WHERE table_name = "
                      "'workflow_step_templates' AND column_name IN ('project_id', "
                      "'successor_ids', 'chamber_ids', 'removed_at')") == 4
        r = run_alembic(["downgrade", "-1"], url)
        assert r.returncode == 0, r.stderr
        assert q(url, "SELECT to_regclass('project_step_helpers') IS NULL")
        assert q(url, "SELECT count(*) FROM information_schema.columns WHERE table_name = "
                      "'workflow_step_templates' AND column_name = 'project_id'") == 0
        r = run_alembic(["upgrade", "p76a_helpers_project_steps"], url)
        assert r.returncode == 0, r.stderr
        assert q(url, "SELECT version_num FROM alembic_version") == "p76a_helpers_project_steps"



