"""P68-T04: step helpers, backend (ADR 0077, DOMAIN_RULES "Step helpers"
R68-1 … R68-11 as ruled in MEMORY "P68-T02").

- writes: `step_helpers` on create and PATCH (rows, `added_week`, audit,
  stale, every 422, the `base` conflict, RBAC and hub scope);
- a leader-team write that makes a helper a leader drops that helper row;
- deactivation (R68-11): the engineer leaves every open helper list;
- engine input (`ProjectInput.step_helpers`, sorted) and run rows
  (`helpers` / `helper_warnings` persisted, `multi_resource` on outcomes);
- reads: `step_helpers` / `multi_resource` on the project reads, the
  priority board, the dashboard filter rows, the workspace.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select

import api.routers.engineers as engineers_router
import api.routers.projects as projects_router
import services.priority_move as priority_move
from api.db import get_db
from api.main import app
from models.audit import AuditLogEntry
from models.engineer import Engineer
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
from models.project import Project
from models.project_step_helper import ProjectStepHelper
from models.schedule import ScheduleRunProjectOutcome, ScheduleRunProjectStep
from models.workflow import ProjectWorkflowStep, WorkflowStepTemplate
from services.multi_resource import served_multi_resource
from services.project_steps import sync_project_steps
from services.schedule_persistence import build_schedule_input_from_db
from tests._plan_week import TEST_WEEK
from tests.auth_helpers import (
    clear_current_principal_override,
    make_principal,
    override_current_principal,
)
from tests.factories import make_engineer, make_hub, make_project, make_user
from workers.schedule_tasks import run_greedy_schedule


@pytest.fixture
def dispatch(monkeypatch):
    calls: list[tuple[tuple, dict]] = []

    def _fake_delay(*args, **kwargs):
        calls.append((args, kwargs))
        return SimpleNamespace(id=f"celery-task-{len(calls)}")

    monkeypatch.setattr(run_greedy_schedule, "delay", _fake_delay)
    monkeypatch.setattr(priority_move, "publish_progress", lambda *a, **k: None)
    return calls


@pytest.fixture(autouse=True)
def _cleanup():
    for limiter in (
        engineers_router.ENGINEER_STATUS_RATE_LIMIT,
        engineers_router.DEACTIVATION_PREVIEW_RATE_LIMIT,
        projects_router.REGISTER_EDITS_RATE_LIMIT,
    ):
        limiter.reset()
    yield
    clear_current_principal_override()
    app.dependency_overrides.pop(get_db, None)


def _client(db_session) -> AsyncClient:
    async def _override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _act_as(db_session, *roles: RoleName, hub_ids=None):
    scope_all = hub_ids is None
    user = await make_user(db_session, *roles, hub_ids=hub_ids or [], hub_scope_all=scope_all)
    override_current_principal(
        make_principal(
            *roles, user_id=user.id, email=user.email, hub_scope_all=scope_all,
            hub_ids=hub_ids or [],
        )
    )
    await db_session.commit()
    return user


class _W:
    pass


async def _world(db_session) -> Any:
    w: Any = _W()
    w.hub = await make_hub(db_session, name=HubName.RD_GREECE, lab_region=LabRegion.GREECE)
    w.india = await make_hub(db_session, name=HubName.PD_INDIA, lab_region=LabRegion.INDIA)
    cats = [EngineerAllowedCategory.C, EngineerAllowedCategory.A]
    w.elena = await make_engineer(db_session, w.hub, name="Elena", allowed_categories=cats)
    w.nikos = await make_engineer(db_session, w.hub, name="Nikos", allowed_categories=cats)
    w.maria = await make_engineer(db_session, w.hub, name="Maria", allowed_categories=cats)
    w.ravi = await make_engineer(db_session, w.india, name="Ravi", allowed_categories=cats)
    w.project = await make_project(
        db_session, w.hub, leader=w.elena, name="Helped", category=ProjectCategory.C,
        priority=ProjectPriority.P2, schedule_stale=False,
    )
    await sync_project_steps(db_session, w.project, False)
    await db_session.flush()
    kinds = dict(
        (
            await db_session.execute(
                select(WorkflowStepTemplate.id, WorkflowStepTemplate.kind).where(
                    WorkflowStepTemplate.workflow_id == "PDD",
                    WorkflowStepTemplate.project_id.is_(None),
                )
            )
        ).all()
    )
    w.design = sorted(s for s, k in kinds.items() if k == WorkflowStepKind.DESIGN)
    w.lab = sorted(s for s, k in kinds.items() if k == WorkflowStepKind.LAB)
    return w


async def _fresh(db_session, pid) -> Project:
    return (
        await db_session.execute(
            select(Project).where(Project.id == pid).execution_options(populate_existing=True)
        )
    ).scalar_one()


async def _helper_rows(db_session, pid) -> list[ProjectStepHelper]:
    return list(
        (
            await db_session.execute(
                select(ProjectStepHelper)
                .where(ProjectStepHelper.project_id == pid)
                .order_by(ProjectStepHelper.step_id, ProjectStepHelper.engineer_id)
                .execution_options(populate_existing=True)
            )
        ).scalars()
    )


def _h(step: str, eng: Engineer, amount: int = 2, unit: str = "weeks") -> dict[str, Any]:
    return {"step_id": step, "engineer_id": str(eng.id), "amount": amount, "unit": unit}


async def _patch(client, pid, body):
    return await client.patch(f"/projects/{pid}", json=body)


async def _audits(db_session, pid) -> list[AuditLogEntry]:
    return list(
        (
            await db_session.execute(
                select(AuditLogEntry).where(
                    AuditLogEntry.entity_id == str(pid),
                    AuditLogEntry.action == "project.update",
                ).order_by(AuditLogEntry.occurred_at)
            )
        ).scalars()
    )


# --- writes -----------------------------------------------------------------------------


async def test_patch_writes_rows_added_week_audit_stale_and_reads(db_session) -> None:
    w = await _world(db_session)
    await _act_as(db_session, RoleName.ADMIN)
    step = w.design[0]
    async with _client(db_session) as client:
        r = await _patch(client, w.project.id, {"step_helpers": [
            _h(step, w.nikos, 2, "weeks"), _h(step, w.maria, 3, "days"),
        ]})
        assert r.status_code == 200, r.text
        body = r.json()
        got = await client.get(f"/projects/{w.project.id}")
    served = {(h["engineer_id"], h["amount"], h["unit"]) for h in body["step_helpers"]}
    assert served == {(str(w.nikos.id), 2, "weeks"), (str(w.maria.id), 3, "days")}
    assert all(h["step_id"] == step and h["added_week"] == TEST_WEEK
               for h in body["step_helpers"])
    assert {h["engineer_name"] for h in body["step_helpers"]} == {"Nikos", "Maria"}
    assert body["multi_resource"] is True
    assert got.json()["step_helpers"] == body["step_helpers"]
    rows = await _helper_rows(db_session, w.project.id)
    assert sorted(r.help_days for r in rows) == [3, 10]
    assert (await _fresh(db_session, w.project.id)).schedule_stale is True
    [audit] = [a for a in await _audits(db_session, w.project.id)
               if "step_helpers" in (a.after_state or {})]
    assert audit.before_state["step_helpers"] == []
    assert len(audit.after_state["step_helpers"]) == 2


async def test_unit_only_change_keeps_added_week_and_amount_change_resets(db_session) -> None:
    w = await _world(db_session)
    await _act_as(db_session, RoleName.ADMIN)
    step = w.design[0]
    async with _client(db_session) as client:
        await _patch(client, w.project.id, {"step_helpers": [_h(step, w.nikos, 2, "weeks")]})
        [row] = await _helper_rows(db_session, w.project.id)
        row.added_week = 5
        await db_session.commit()
        # 2 weeks == 10 days: same help_days, unit changes only.
        r = await _patch(client, w.project.id,
                         {"step_helpers": [_h(step, w.nikos, 10, "days")]})
        assert r.status_code == 200, r.text
        [row] = await _helper_rows(db_session, w.project.id)
        assert (row.unit, row.help_days, row.added_week) == ("days", 10, 5)
        r = await _patch(client, w.project.id,
                         {"step_helpers": [_h(step, w.nikos, 11, "days")]})
        assert r.status_code == 200, r.text
        [row] = await _helper_rows(db_session, w.project.id)
        assert (row.help_days, row.added_week) == (11, TEST_WEEK)
        r = await _patch(client, w.project.id, {"step_helpers": []})
        assert r.status_code == 200, r.text
    assert await _helper_rows(db_session, w.project.id) == []


async def test_create_with_helpers(db_session) -> None:
    w = await _world(db_session)
    await _act_as(db_session, RoleName.ADMIN)
    async with _client(db_session) as client:
        r = await client.post("/projects", json={
            "name": "New helped",
            "hub_id": str(w.hub.id),
            "leader_engineer_id": str(w.elena.id),
            "category": "C",
            "step_helpers": [_h(w.design[0], w.nikos, 1, "weeks")],
        })
    assert r.status_code == 201, r.text
    [h] = r.json()["step_helpers"]
    assert (h["engineer_id"], h["help_days"], h["added_week"]) == (str(w.nikos.id), 5, TEST_WEEK)


@pytest.mark.parametrize(
    ("make", "code"),
    [
        (lambda w: [_h(w.lab[0], w.nikos)], "HELPER_STEP_NOT_DESIGN"),
        (lambda w: [_h("PDD-Z", w.nikos)], "HELPER_STEP_NOT_DESIGN"),
        (lambda w: [_h(w.design[0], w.elena)], "HELPER_IS_LEADER"),
        (lambda w: [_h(w.design[0], w.nikos), _h(w.design[0], w.nikos, 3)], "HELPER_DUPLICATE"),
        (lambda w: [_h(w.design[0], w.nikos, 0)], "HELPER_AMOUNT_RANGE"),
        (lambda w: [_h(w.design[0], w.nikos, 105)], "HELPER_AMOUNT_RANGE"),
        (lambda w: [_h(w.design[0], w.nikos, 521, "days")], "HELPER_AMOUNT_RANGE"),
        (lambda w: [{"step_id": w.design[0], "engineer_id": str(uuid.uuid4()),
                     "amount": 1, "unit": "weeks"}], "UNKNOWN_HELPER"),
    ],
)
async def test_patch_rejections(db_session, make, code) -> None:
    w = await _world(db_session)
    await _act_as(db_session, RoleName.ADMIN)
    async with _client(db_session) as client:
        r = await _patch(client, w.project.id, {"step_helpers": make(w)})
    assert r.status_code == 422, r.text
    assert r.json()["code"] == code
    assert await _helper_rows(db_session, w.project.id) == []


async def test_inactive_helper_and_limit_and_null(db_session) -> None:
    w = await _world(db_session)
    await _act_as(db_session, RoleName.ADMIN)
    w.maria.active = False
    w.maria.deactivated_at = datetime.now(UTC)
    w.maria.deactivated_week = 20
    w.maria.deactivated_plan_year = 2026
    w.maria.deactivation_reason = "other"
    many = [
        await make_engineer(db_session, w.hub, name=f"E{i}",
                            allowed_categories=[EngineerAllowedCategory.C])
        for i in range(9)
    ]
    await db_session.commit()
    async with _client(db_session) as client:
        inactive = await _patch(client, w.project.id,
                                {"step_helpers": [_h(w.design[0], w.maria)]})
        limit = await _patch(client, w.project.id,
                             {"step_helpers": [_h(w.design[0], e) for e in many]})
        null = await _patch(client, w.project.id, {"step_helpers": None})
    assert inactive.status_code == 422 and inactive.json()["code"] == "HELPER_INACTIVE"
    assert limit.status_code == 422 and limit.json()["code"] == "HELPER_LIMIT"
    assert null.status_code == 422 and null.json()["code"] == "NULL_NOT_ALLOWED"


async def test_bad_unit_and_extra_field_are_schema_errors(db_session) -> None:
    w = await _world(db_session)
    await _act_as(db_session, RoleName.ADMIN)
    async with _client(db_session) as client:
        unit = await _patch(client, w.project.id,
                            {"step_helpers": [_h(w.design[0], w.nikos, 1, "months")]})
        extra = await _patch(client, w.project.id, {"step_helpers": [
            {**_h(w.design[0], w.nikos), "added_week": 3}
        ]})
        bad_id = await _patch(client, w.project.id,
                              {"step_helpers": [_h("PS-0", w.nikos)]})
    assert unit.status_code == 422
    assert extra.status_code == 422
    assert bad_id.status_code == 422


async def test_leader_team_write_drops_a_helper_who_becomes_leader(db_session) -> None:
    w = await _world(db_session)
    await _act_as(db_session, RoleName.ADMIN)
    async with _client(db_session) as client:
        await _patch(client, w.project.id, {"step_helpers": [
            _h(w.design[0], w.nikos), _h(w.design[0], w.maria),
        ]})
        r = await _patch(client, w.project.id,
                         {"leader_engineer_ids": [str(w.elena.id), str(w.nikos.id)]})
    assert r.status_code == 200, r.text
    assert [h["engineer_id"] for h in r.json()["step_helpers"]] == [str(w.maria.id)]
    [audit] = [a for a in await _audits(db_session, w.project.id)
               if "leader_engineer_ids" in (a.after_state or {})]
    assert [h["engineer_id"] for h in audit.after_state["step_helpers"]] == [str(w.maria.id)]
    assert len(audit.before_state["step_helpers"]) == 2


async def test_base_conflict(db_session) -> None:
    w = await _world(db_session)
    await _act_as(db_session, RoleName.ADMIN)
    step = w.design[0]
    async with _client(db_session) as client:
        await _patch(client, w.project.id, {"step_helpers": [_h(step, w.nikos)]})
        stale = await _patch(client, w.project.id, {
            "step_helpers": [_h(step, w.maria)],
            "base": {"step_helpers": []},
        })
        ok = await _patch(client, w.project.id, {
            "step_helpers": [_h(step, w.maria)],
            "base": {"step_helpers": [_h(step, w.nikos)]},
        })
    assert stale.status_code == 409, stale.text
    [conflict] = [c for c in stale.json()["conflicts"] if c["field"] == "step_helpers"]
    assert conflict["current_value"] == [_h(step, w.nikos)]
    assert ok.status_code == 200, ok.text


@pytest.mark.parametrize("role", [RoleName.ENGINEER, RoleName.EXECUTIVE_VIEWER])
async def test_non_editors_cannot_write(db_session, role) -> None:
    w = await _world(db_session)
    await _act_as(db_session, role)
    async with _client(db_session) as client:
        r = await _patch(client, w.project.id, {"step_helpers": [_h(w.design[0], w.nikos)]})
    assert r.status_code in (403, 404)
    assert await _helper_rows(db_session, w.project.id) == []


async def test_out_of_scope_hub_planner_gets_404(db_session) -> None:
    w = await _world(db_session)
    await _act_as(db_session, RoleName.HUB_PLANNER, hub_ids=[w.india.id])
    async with _client(db_session) as client:
        r = await _patch(client, w.project.id, {"step_helpers": [_h(w.design[0], w.nikos)]})
    assert r.status_code == 404
    assert await _helper_rows(db_session, w.project.id) == []


# --- deactivation (R68-11) --------------------------------------------------------------


async def test_deactivating_a_helper_removes_them(db_session, dispatch) -> None:
    w = await _world(db_session)
    await _act_as(db_session, RoleName.SUPER_ADMIN)
    async with _client(db_session) as client:
        await _patch(client, w.project.id, {"step_helpers": [
            _h(w.design[0], w.nikos), _h(w.design[0], w.maria),
        ]})
        await db_session.commit()
        preview = (await client.get(f"/engineers/{w.nikos.id}/deactivation-preview")).json()
        r = await client.post(f"/engineers/{w.nikos.id}/deactivate", json={
            "reason": "left_company",
            "led_projects_token": preview["led_projects_token"],
            "reassignments": [],
        })
    assert r.status_code == 200, r.text
    assert preview["open_projects"] == []
    assert [h.engineer_id for h in await _helper_rows(db_session, w.project.id)] == [w.maria.id]
    assert len(dispatch) == 1
    [audit] = [a for a in await _audits(db_session, w.project.id)
               if (a.after_state or {}).get("cause") == "engineer_deactivated"]
    assert [h["engineer_id"] for h in audit.after_state["step_helpers"]] == [str(w.maria.id)]


# --- engine input and run rows ----------------------------------------------------------


async def test_engine_input_sorted_and_run_rows_persist_helpers(db_session) -> None:
    from scheduling.greedy import run_greedy_sgs
    from services.schedule_apply import persist_solved_run

    w = await _world(db_session)
    await _act_as(db_session, RoleName.ADMIN)
    step = w.design[0]
    # Give the step weeks so it books someone.
    row = (
        await db_session.execute(
            select(ProjectWorkflowStep).where(
                ProjectWorkflowStep.project_id == w.project.id,
                ProjectWorkflowStep.step_template_id == step,
            )
        )
    ).scalar_one()
    row.plan_weeks = max(row.plan_weeks, 4)
    await db_session.commit()
    async with _client(db_session) as client:
        r = await _patch(client, w.project.id, {"step_helpers": [
            _h(step, w.nikos, 2), _h(step, w.maria, 4, "days"),
        ]})
        assert r.status_code == 200, r.text
    si = await build_schedule_input_from_db(db_session, current_week=TEST_WEEK)
    [p] = [p for p in si.projects if p.project_id == str(w.project.id)]
    assert [(h.step_id, h.engineer_id) for h in p.step_helpers] == sorted(
        [(step, str(w.nikos.id)), (step, str(w.maria.id))]
    )
    assert {h.help_days for h in p.step_helpers} == {10, 4}
    assert all(h.added_week == TEST_WEEK for h in p.step_helpers)
    run = await persist_solved_run(
        db_session, si, run_greedy_sgs(si), solver=SolverType.GREEDY,
        trigger_reason="manual", actor_user_id=None, activate=True,
    )
    await db_session.flush()
    run_row = (
        await db_session.execute(
            select(ScheduleRunProjectStep).where(
                ScheduleRunProjectStep.schedule_run_id == run.id,
                ScheduleRunProjectStep.project_id == w.project.id,
                ScheduleRunProjectStep.step_template_id == step,
            )
        )
    ).scalar_one()
    if not run_row.skipped:
        assert run_row.helpers or run_row.helper_warnings
    outcome = (
        await db_session.execute(
            select(ScheduleRunProjectOutcome).where(
                ScheduleRunProjectOutcome.schedule_run_id == run.id,
                ScheduleRunProjectOutcome.project_id == w.project.id,
            )
        )
    ).scalar_one()
    assert outcome.multi_resource is True
    project = await _fresh(db_session, w.project.id)
    assert (await served_multi_resource(db_session, [project]))[project.id] is True


async def test_multi_resource_false_without_helpers_and_on_board(db_session) -> None:
    w = await _world(db_session)
    await _act_as(db_session, RoleName.ADMIN)
    project = await _fresh(db_session, w.project.id)
    assert (await served_multi_resource(db_session, [project]))[project.id] is False
    async with _client(db_session) as client:
        await _patch(client, w.project.id, {"step_helpers": [_h(w.design[0], w.nikos)]})
        board = await client.get("/priority-board")
        listing = await client.get("/projects")
        ws = await client.get(f"/projects/{w.project.id}/workspace")
    assert board.status_code == 200, board.text
    cards = [c for col in board.json()["columns"] for c in col["cards"]
             if c["project_id"] == str(w.project.id)]
    assert cards and cards[0]["multi_resource"] is True
    assert listing.status_code == 200
    items = listing.json()["items"] if isinstance(listing.json(), dict) else listing.json()
    [item] = [i for i in items if i["id"] == str(w.project.id)]
    assert item["multi_resource"] is True and len(item["step_helpers"]) == 1
    assert ws.status_code == 200, ws.text
    assert ws.json()["project"]["multi_resource"] is True
    assert len(ws.json()["project"]["step_helpers"]) == 1


async def test_migration_table_shape(db_session) -> None:
    n = (
        await db_session.execute(
            select(func.count()).select_from(ProjectStepHelper)
        )
    ).scalar_one()
    assert n == 0
