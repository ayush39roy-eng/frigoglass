"""P66-T03: the leader team, backend (ADR 0075, DOMAIN_RULES "Leader team"
R66-1 … R66-11, I71).

- writes: `leader_engineer_ids` on registration create and the project
  PATCH (rows, main leader, history, audit, stale, every 422, the `base`
  conflict in order, RBAC), the single `leader_engineer_id` write as a team
  of one, `PUT /projects/{id}/leaders` gone;
- reads: `leaders` on the project reads, the register rows, the workspace,
  `GET /projects/{id}/leaders`;
- deactivation (R66-10): a member is dropped silently, a main leader is
  replaced by the next member, neither is in the popup;
- engine input (`ProjectInput.leader_team`) and run rows (`leader_team`
  persisted; per-member load R66-8 in Capacity / Planning / engineer status
  / Gantt / export), old ADR 0074 segment rows still read;
- migration p75a: R66-11 conversion and up / down / up.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from testcontainers.postgres import PostgresContainer

import api.routers.engineers as engineers_router
import api.routers.projects as projects_router
import services.priority_move as priority_move
from api.db import get_db
from api.main import app
from models.audit import AuditLogEntry
from models.engineer import Engineer, ProjectLeaderHistory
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
from models.project_leader import ProjectLeader
from models.schedule import ScheduleRun, ScheduleRunProjectStep
from models.workflow import WorkflowStepTemplate
from services.project_leaders import served_leader_team, team_json, team_rate
from services.project_steps import sync_project_steps
from services.run_row_leaders import row_engineer_spans, split_weekly, team_shares
from services.schedule_persistence import build_schedule_input_from_db
from tests._plan_week import TEST_WEEK
from tests.auth_helpers import (
    clear_current_principal_override,
    make_principal,
    override_current_principal,
)
from tests.conftest import run_alembic
from tests.factories import make_engineer, make_hub, make_project, make_user
from workers.schedule_tasks import run_greedy_schedule


@pytest.fixture
def dispatch(monkeypatch):
    """No broker in the tests: the deactivation's recalc is recorded."""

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
    w.only_a = await make_engineer(
        db_session, w.hub, name="OnlyA", allowed_categories=[EngineerAllowedCategory.A]
    )
    w.project = await make_project(
        db_session, w.hub, leader=w.elena, name="Team Me", category=ProjectCategory.C,
        priority=ProjectPriority.P2, schedule_stale=False, leader_is_provisional=True,
    )
    await sync_project_steps(db_session, w.project, False)
    await db_session.flush()
    return w


async def _fresh(db_session, pid) -> Project:
    return (
        await db_session.execute(
            select(Project).where(Project.id == pid).execution_options(populate_existing=True)
        )
    ).scalar_one()


async def _team_rows(db_session, pid) -> list[tuple[int, uuid.UUID]]:
    return [
        (r.position, r.engineer_id)
        for r in (
            await db_session.execute(
                select(ProjectLeader)
                .where(ProjectLeader.project_id == pid)
                .order_by(ProjectLeader.position)
                .execution_options(populate_existing=True)
            )
        ).scalars()
    ]


async def _count(db_session, model, *where) -> int:
    return (
        await db_session.execute(select(func.count()).select_from(model).where(*where))
    ).scalar_one()


def _ids(*engineers: Engineer) -> list[str]:
    return [str(e.id) for e in engineers]


async def _patch(client, pid, body):
    return await client.patch(f"/projects/{pid}", json=body)


# --- writes: PATCH --------------------------------------------------------------------


async def test_patch_team_rows_main_leader_history_audit_stale(db_session) -> None:
    w = await _world(db_session)
    await _act_as(db_session, RoleName.ADMIN)
    async with _client(db_session) as client:
        r = await _patch(client, w.project.id, {"leader_engineer_ids": _ids(w.nikos, w.elena,
                                                                            w.maria)})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["leader_engineer_id"] == str(w.nikos.id)
    assert body["leaders"] == [
        {"engineer_id": str(w.nikos.id), "name": "Nikos"},
        {"engineer_id": str(w.elena.id), "name": "Elena"},
        {"engineer_id": str(w.maria.id), "name": "Maria"},
    ]
    assert "has_leader_schedule" not in body
    assert await _team_rows(db_session, w.project.id) == [
        (0, w.nikos.id), (1, w.elena.id), (2, w.maria.id)
    ]
    project = await _fresh(db_session, w.project.id)
    assert project.leader_engineer_id == w.nikos.id
    assert project.leader_is_provisional is False
    assert project.schedule_stale is True
    # R66-3: one history row for the main leader change.
    assert await _count(
        db_session, ProjectLeaderHistory, ProjectLeaderHistory.project_id == w.project.id,
        ProjectLeaderHistory.new_engineer_id == w.nikos.id,
    ) == 1
    audit = (
        await db_session.execute(
            select(AuditLogEntry)
            .where(AuditLogEntry.entity_id == str(w.project.id),
                   AuditLogEntry.action == "project.update")
        )
    ).scalars().all()
    [audit] = [a for a in audit if "leader_engineer_ids" in (a.after_state or {})]
    assert audit.before_state["leader_engineer_ids"] == _ids(w.elena)
    assert audit.after_state["leader_engineer_ids"] == _ids(w.nikos, w.elena, w.maria)


async def test_adding_a_member_keeps_main_leader_no_history(db_session) -> None:
    w = await _world(db_session)
    await _act_as(db_session, RoleName.SUPER_ADMIN)
    before = await _count(db_session, ProjectLeaderHistory,
                          ProjectLeaderHistory.project_id == w.project.id)
    async with _client(db_session) as client:
        r = await _patch(client, w.project.id, {"leader_engineer_ids": _ids(w.elena, w.nikos)})
    assert r.status_code == 200, r.text
    assert (await _fresh(db_session, w.project.id)).schedule_stale is True
    assert await _count(db_session, ProjectLeaderHistory,
                        ProjectLeaderHistory.project_id == w.project.id) == before


async def test_team_of_one_and_none_store_no_rows(db_session) -> None:
    w = await _world(db_session)
    await _act_as(db_session, RoleName.ADMIN)
    async with _client(db_session) as client:
        assert (await _patch(client, w.project.id,
                             {"leader_engineer_ids": _ids(w.elena, w.nikos)})).status_code == 200
        r = await _patch(client, w.project.id, {"leader_engineer_ids": _ids(w.maria)})
        assert r.status_code == 200, r.text
        assert r.json()["leaders"] == [{"engineer_id": str(w.maria.id), "name": "Maria"}]
        assert await _team_rows(db_session, w.project.id) == []
        r = await _patch(client, w.project.id, {"leader_engineer_ids": []})
        assert r.status_code == 200, r.text
        assert r.json()["leaders"] == [] and r.json()["leader_engineer_id"] is None


async def test_single_field_write_means_team_of_one_and_resend_keeps_team(db_session) -> None:
    w = await _world(db_session)
    await _act_as(db_session, RoleName.ADMIN)
    async with _client(db_session) as client:
        await _patch(client, w.project.id, {"leader_engineer_ids": _ids(w.elena, w.nikos)})
        # Re-sending the stored main leader is not a change: the team stays.
        r = await _patch(client, w.project.id, {"leader_engineer_id": str(w.elena.id)})
        assert r.status_code == 200, r.text
        assert len(r.json()["leaders"]) == 2
        # A different single leader: a team of exactly that engineer.
        r = await _patch(client, w.project.id, {"leader_engineer_id": str(w.maria.id)})
        assert r.status_code == 200, r.text
        assert r.json()["leaders"] == [{"engineer_id": str(w.maria.id), "name": "Maria"}]
    assert await _team_rows(db_session, w.project.id) == []


async def test_both_fields_must_agree(db_session) -> None:
    w = await _world(db_session)
    await _act_as(db_session, RoleName.ADMIN)
    async with _client(db_session) as client:
        bad = await _patch(client, w.project.id, {
            "leader_engineer_ids": _ids(w.nikos, w.elena),
            "leader_engineer_id": str(w.elena.id),
        })
        good = await _patch(client, w.project.id, {
            "leader_engineer_ids": _ids(w.nikos, w.elena),
            "leader_engineer_id": str(w.nikos.id),
        })
    assert bad.status_code == 422 and bad.json()["code"] == "LEADER_IDS_MISMATCH"
    assert good.status_code == 200, good.text


@pytest.mark.parametrize(
    ("make_ids", "code"),
    [
        (lambda w: _ids(w.elena, w.nikos, w.elena), "LEADER_DUPLICATE"),
        (lambda w: [str(uuid.uuid4()) for _ in range(9)], "LEADER_TEAM_TOO_LARGE"),
        (lambda w: [*_ids(w.elena), str(uuid.uuid4())], "UNKNOWN_LEADER"),
        (lambda w: _ids(w.elena, w.ravi), "LEADER_NOT_IN_CAPACITY_HUB"),
        (lambda w: _ids(w.elena, w.only_a), "LEADER_CAT_NOT_ALLOWED"),
    ],
)
async def test_patch_errors_write_nothing(db_session, make_ids, code) -> None:
    w = await _world(db_session)
    await _act_as(db_session, RoleName.ADMIN)
    async with _client(db_session) as client:
        r = await _patch(client, w.project.id, {"leader_engineer_ids": make_ids(w)})
    assert r.status_code == 422, r.text
    assert r.json()["code"] == code
    assert await _team_rows(db_session, w.project.id) == []
    assert (await _fresh(db_session, w.project.id)).leader_engineer_id == w.elena.id


async def test_inactive_member_refused_and_null_refused(db_session) -> None:
    w = await _world(db_session)
    w.maria.active = False
    w.maria.deactivated_at = datetime.now(UTC)
    w.maria.deactivated_week = 20
    w.maria.deactivated_plan_year = 2026
    w.maria.deactivation_reason = "other"
    await db_session.flush()
    await _act_as(db_session, RoleName.ADMIN)
    async with _client(db_session) as client:
        r = await _patch(client, w.project.id, {"leader_engineer_ids": _ids(w.elena, w.maria)})
        n = await _patch(client, w.project.id, {"leader_engineer_ids": None})
    assert r.status_code == 422 and r.json()["code"] == "LEADER_INACTIVE"
    assert n.status_code == 422 and n.json()["code"] == "NULL_NOT_ALLOWED"


async def test_base_conflict_is_ordered(db_session) -> None:
    w = await _world(db_session)
    await _act_as(db_session, RoleName.ADMIN)
    async with _client(db_session) as client:
        await _patch(client, w.project.id, {"leader_engineer_ids": _ids(w.elena, w.nikos)})
        # Someone reordered: base [elena, nikos] is stale against [nikos, elena].
        await _patch(client, w.project.id, {"leader_engineer_ids": _ids(w.nikos, w.elena)})
        r = await _patch(client, w.project.id, {
            "leader_engineer_ids": _ids(w.elena, w.nikos, w.maria),
            "base": {"leader_engineer_ids": _ids(w.elena, w.nikos)},
        })
        ok = await _patch(client, w.project.id, {
            "leader_engineer_ids": _ids(w.nikos, w.elena, w.maria),
            "base": {"leader_engineer_ids": _ids(w.nikos, w.elena)},
        })
    assert r.status_code == 409, r.text
    [conflict] = [c for c in r.json()["conflicts"] if c["field"] == "leader_engineer_ids"]
    assert conflict["current_value"] == _ids(w.nikos, w.elena)
    assert ok.status_code == 200, ok.text


@pytest.mark.parametrize("role", [RoleName.ENGINEER, RoleName.EXECUTIVE_VIEWER])
async def test_non_editors_cannot_write_team(db_session, role) -> None:
    w = await _world(db_session)
    await _act_as(db_session, role)
    async with _client(db_session) as client:
        r = await _patch(client, w.project.id, {"leader_engineer_ids": _ids(w.elena, w.nikos)})
    assert r.status_code in (403, 404)
    assert await _team_rows(db_session, w.project.id) == []


async def test_put_leaders_is_removed(db_session) -> None:
    w = await _world(db_session)
    await _act_as(db_session, RoleName.SUPER_ADMIN)
    async with _client(db_session) as client:
        r = await client.put(f"/projects/{w.project.id}/leaders",
                             json={"base_version": None, "rows": []})
    assert r.status_code == 405


# --- writes: create -------------------------------------------------------------------


async def test_create_with_team(db_session) -> None:
    w = await _world(db_session)
    await _act_as(db_session, RoleName.ADMIN)
    async with _client(db_session) as client:
        r = await client.post("/projects", json={
            "name": "New team", "hub_id": str(w.hub.id), "category": "C",
            "leader_engineer_ids": _ids(w.maria, w.nikos),
        })
        bad = await client.post("/projects", json={
            "name": "Dup", "hub_id": str(w.hub.id), "category": "C",
            "leader_engineer_ids": _ids(w.maria, w.maria),
        })
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["leader_engineer_id"] == str(w.maria.id)
    assert [m["name"] for m in body["leaders"]] == ["Maria", "Nikos"]
    assert await _team_rows(db_session, uuid.UUID(body["id"])) == [
        (0, w.maria.id), (1, w.nikos.id)
    ]
    assert bad.status_code == 422 and bad.json()["code"] == "LEADER_DUPLICATE"


async def test_create_single_leader_unchanged(db_session) -> None:
    w = await _world(db_session)
    await _act_as(db_session, RoleName.ADMIN)
    async with _client(db_session) as client:
        r = await client.post("/projects", json={
            "name": "Solo", "hub_id": str(w.hub.id), "category": "C",
            "leader_engineer_id": str(w.elena.id),
        })
    assert r.status_code == 201, r.text
    assert r.json()["leaders"] == [{"engineer_id": str(w.elena.id), "name": "Elena"}]
    assert await _team_rows(db_session, uuid.UUID(r.json()["id"])) == []


# --- reads ----------------------------------------------------------------------------


async def test_reads_serve_leaders(db_session) -> None:
    w = await _world(db_session)
    await _act_as(db_session, RoleName.SUPER_ADMIN)
    async with _client(db_session) as client:
        await _patch(client, w.project.id, {"leader_engineer_ids": _ids(w.nikos, w.elena)})
        one = (await client.get(f"/projects/{w.project.id}")).json()
        team = (await client.get(f"/projects/{w.project.id}/leaders")).json()
        ws = (await client.get(f"/projects/{w.project.id}/workspace")).json()
        listed = (await client.get("/dashboard/projects")).json()
    want = [{"engineer_id": str(w.nikos.id), "name": "Nikos"},
            {"engineer_id": str(w.elena.id), "name": "Elena"}]
    assert one["leaders"] == want
    assert team == {"project_id": str(w.project.id), "leader_engineer_id": str(w.nikos.id),
                    "leaders": want}
    assert ws["project"]["leaders"] == want
    [row] = [r for r in listed["rows"] if r["project_id"] == str(w.project.id)]
    assert row["leaders"] == want and "has_leader_schedule" not in row


async def test_no_leader_reads_empty(db_session) -> None:
    w = await _world(db_session)
    w.project.leader_engineer_id = None
    await db_session.flush()
    await _act_as(db_session, RoleName.SUPER_ADMIN)
    async with _client(db_session) as client:
        team = (await client.get(f"/projects/{w.project.id}/leaders")).json()
    assert team["leaders"] == [] and team["leader_engineer_id"] is None


# --- deactivation (R66-10) ------------------------------------------------------------


async def _deactivation(client, engineer: Engineer, pairs=()):
    preview = (await client.get(f"/engineers/{engineer.id}/deactivation-preview")).json()
    r = await client.post(f"/engineers/{engineer.id}/deactivate", json={
        "reason": "left_company",
        "led_projects_token": preview["led_projects_token"],
        "reassignments": [
            {"project_id": str(p), "leader_engineer_id": str(e) if e else None}
            for p, e in pairs
        ],
    })
    return preview, r


async def test_deactivating_a_member_drops_them_silently(db_session, dispatch) -> None:
    w = await _world(db_session)
    await _act_as(db_session, RoleName.SUPER_ADMIN)
    async with _client(db_session) as client:
        await _patch(client, w.project.id,
                     {"leader_engineer_ids": _ids(w.elena, w.nikos, w.maria)})
        preview, r = await _deactivation(client, w.nikos)
    assert r.status_code == 200, r.text
    assert preview["open_projects"] == []
    assert len(dispatch) == 1  # the schedulable project changed: one run
    assert await _team_rows(db_session, w.project.id) == [(0, w.elena.id), (1, w.maria.id)]
    audits = (
        await db_session.execute(
            select(AuditLogEntry).where(
                AuditLogEntry.entity_id == str(w.project.id),
                AuditLogEntry.action == "project.update",
            )
        )
    ).scalars().all()
    [audit] = [a for a in audits if (a.after_state or {}).get("cause") == "engineer_deactivated"]
    assert audit.before_state["leader_engineer_ids"] == _ids(w.elena, w.nikos, w.maria)
    assert audit.after_state["leader_engineer_ids"] == _ids(w.elena, w.maria)


async def test_deactivating_the_main_leader_promotes_the_next(db_session, dispatch) -> None:
    w = await _world(db_session)
    await _act_as(db_session, RoleName.SUPER_ADMIN)
    async with _client(db_session) as client:
        await _patch(client, w.project.id, {"leader_engineer_ids": _ids(w.elena, w.nikos)})
        preview, r = await _deactivation(client, w.elena)
    assert r.status_code == 200, r.text
    assert preview["open_projects"] == []
    project = await _fresh(db_session, w.project.id)
    assert project.leader_engineer_id == w.nikos.id
    assert await _team_rows(db_session, w.project.id) == []  # a team of one now
    assert await _count(
        db_session, ProjectLeaderHistory, ProjectLeaderHistory.project_id == w.project.id,
        ProjectLeaderHistory.engineer_id == w.elena.id,
        ProjectLeaderHistory.new_engineer_id == w.nikos.id,
    ) == 1


async def test_only_leader_still_in_the_popup(db_session) -> None:
    w = await _world(db_session)
    await _act_as(db_session, RoleName.SUPER_ADMIN)
    async with _client(db_session) as client:
        preview = (await client.get(f"/engineers/{w.elena.id}/deactivation-preview")).json()
    assert [p["project_id"] for p in preview["open_projects"]] == [str(w.project.id)]


# --- run rows (R66-8, pure) -----------------------------------------------------------


class _Row:
    def __init__(self, **kw: Any) -> None:
        self.assigned_engineer_id = kw.get("assigned_engineer_id")
        self.start_week = kw.get("start_week", 10)
        self.end_week = kw.get("end_week", 11)
        self.leader_team = kw.get("leader_team")
        self.leader_segments = kw.get("leader_segments")


def test_team_json_and_rate() -> None:
    assert team_json(None) is None and team_json(()) is None
    assert team_json((("a", 0.5), ("b", 1.0))) == [
        {"engineer_id": "a", "fte": 0.5}, {"engineer_id": "b", "fte": 1.0}
    ]
    assert team_rate((("a", 0.5), ("b", 1.0), ("c", 0.0))) == 1.5
    assert team_rate((("a", 0.0),)) is None


def test_team_split_fte_weighted_and_fixed_even() -> None:
    a, b = uuid.uuid4(), uuid.uuid4()
    row = _Row(assigned_engineer_id=a, start_week=10, end_week=11, leader_team=[
        {"engineer_id": str(a), "fte": 0.5}, {"engineer_id": str(b), "fte": 1.0}
    ])
    # d = 3 effort, F = 1.5 -> D = 2 weeks, 1.5 a week.
    weekly = [(10, 1.5), (11, 1.5)]
    split = split_weekly(row, weekly)
    assert split[a] == [(10, 0.5), (11, 0.5)] and split[b] == [(10, 1.0), (11, 1.0)]
    fixed = split_weekly(row, weekly, fixed=True)
    assert fixed[a] == [(10, 0.75), (11, 0.75)] == fixed[b]
    assert team_shares(_Row(assigned_engineer_id=a), fixed=False) is None
    assert [s[0] for s in row_engineer_spans(row)] == [a, b]


def test_old_segment_rows_still_split_by_week() -> None:
    a, b = uuid.uuid4(), uuid.uuid4()
    row = _Row(assigned_engineer_id=a, start_week=10, end_week=12, leader_segments=[
        {"engineer_id": str(a), "from_week": 10, "to_week": 10},
        {"engineer_id": str(b), "from_week": 11, "to_week": 12},
    ])
    split = split_weekly(row, [(10, 1.0), (11, 1.0), (12, 1.0)])
    assert split == {a: [(10, 1.0)], b: [(11, 1.0), (12, 1.0)]}
    served = served_leader_team(None, row.leader_segments, {a: "A", b: "B"})
    assert served is not None and [m.name for m in served] == ["A", "B"]


# --- run rows (DB) --------------------------------------------------------------------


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


async def _synthetic_run(db_session, w) -> tuple[ScheduleRun, ScheduleRunProjectStep]:
    """A persisted active run whose project has one Not Started team design
    row: effort 3, Elena 0.5 + Nikos 1.0 (F = 1.5), weeks 40-41."""

    from scheduling.greedy import run_greedy_sgs
    from services.schedule_apply import persist_solved_run

    w.elena.fte = 0.5
    await db_session.flush()
    schedule_input = await build_schedule_input_from_db(db_session, current_week=TEST_WEEK)
    run = await persist_solved_run(
        db_session, schedule_input, run_greedy_sgs(schedule_input),
        solver=SolverType.GREEDY, trigger_reason="manual", actor_user_id=None, activate=True,
    )
    await db_session.flush()
    design = await _design_ids(db_session)
    rows = list(
        (
            await db_session.execute(
                select(ScheduleRunProjectStep).where(
                    ScheduleRunProjectStep.schedule_run_id == run.id,
                    ScheduleRunProjectStep.project_id == w.project.id,
                )
            )
        ).scalars()
    )
    for r in rows:
        if r.step_template_id in design:
            r.skipped = True  # only the one row below books anyone
    row = next(r for r in rows if r.step_template_id in design)
    row.skipped = False
    row.start_week, row.end_week, row.duration_weeks = 40, 41, 3
    row.assigned_engineer_id = w.elena.id
    row.span_fte = 1.5
    row.leader_team = [
        {"engineer_id": str(w.elena.id), "fte": 0.5},
        {"engineer_id": str(w.nikos.id), "fte": 1.0},
    ]
    await db_session.flush()
    return run, row


async def test_team_row_load_capacity_planning_gantt(db_session) -> None:
    w = await _world(db_session)
    _run, row = await _synthetic_run(db_session, w)
    await _act_as(db_session, RoleName.SUPER_ADMIN)
    async with _client(db_session) as client:
        util = (await client.get("/capacity/engineer-utilization")).json()
        matrix = (await client.get("/capacity/utilization-matrix")).json()
        load = (await client.get("/planning/resource-load")).json()
        gantt = (await client.get("/gantt", params={"project_id": str(w.project.id)})).json()
    by_name = {e["name"]: e for e in util["engineers"]}
    elena = {c["week"]: c["booked"] for c in by_name["Elena"]["weeks"] if c["booked"]}
    nikos = {c["week"]: c["booked"] for c in by_name["Nikos"]["weeks"] if c["booked"]}
    assert elena == {40: 0.5, 41: 0.5} and nikos == {40: 1.0, 41: 1.0}
    assert by_name["Elena"]["total_booked"] == pytest.approx(1.0)
    assert by_name["Nikos"]["total_booked"] == pytest.approx(2.0)
    assert all(c["utilization_pct"] <= 100.0 for c in by_name["Elena"]["weeks"])
    busy = {e["engineer_id"]: set(e["busy_weeks"]) for e in matrix["engineers"]}
    assert {40, 41} <= busy[str(w.nikos.id)] and {40, 41} <= busy[str(w.elena.id)]
    loads = {e["name"]: e["load_weeks"] for e in load["engineers"]}
    assert loads["Elena"] == pytest.approx(1.0) and loads["Nikos"] == pytest.approx(2.0)
    [g_row] = [r for r in gantt["rows"] if r["project_id"] == str(w.project.id)]
    [g_step] = [s for s in g_row["steps"] if s["step_id"] == row.step_template_id]
    assert g_step["leader_team"] == [
        {"engineer_id": str(w.elena.id), "name": "Elena"},
        {"engineer_id": str(w.nikos.id), "name": "Nikos"},
    ]
    assert "leader_segments" not in g_step
    others = [s for s in g_row["steps"] if s["step_id"] != row.step_template_id]
    assert all(s["leader_team"] is None for s in others)


async def test_frozen_team_row_splits_evenly(db_session) -> None:
    from services.run_step_effort import engineer_effort_for_rows

    w = await _world(db_session)
    run, row = await _synthetic_run(db_session, w)
    w.project.frozen = True
    await db_session.flush()
    split = (await engineer_effort_for_rows(db_session, run, [row]))[row.id]
    assert split[w.elena.id] == {40: 0.75, 41: 0.75} == split[w.nikos.id]


async def test_engineer_status_counts_team_rows(db_session) -> None:
    from services.engineer_status import _remaining_design_load, active_run_books_after

    w = await _world(db_session)
    await _synthetic_run(db_session, w)
    load = await _remaining_design_load(db_session, [w.elena.id, w.nikos.id], 39)
    assert load[w.elena.id] == pytest.approx(1.0) and load[w.nikos.id] == pytest.approx(2.0)
    assert await active_run_books_after(db_session, w.nikos.id, 39) is True
    assert await active_run_books_after(db_session, w.maria.id, 39) is False


# --- engine input and a real run ------------------------------------------------------


async def test_engine_input_carries_team(db_session) -> None:
    w = await _world(db_session)
    solo = await make_project(db_session, w.hub, leader=w.maria, name="Solo",
                              category=ProjectCategory.C, priority=ProjectPriority.P3)
    db_session.add_all([
        ProjectLeader(project_id=w.project.id, engineer_id=w.nikos.id, position=0),
        ProjectLeader(project_id=w.project.id, engineer_id=w.elena.id, position=1),
    ])
    w.project.leader_engineer_id = w.nikos.id
    await db_session.flush()
    si = await build_schedule_input_from_db(db_session, current_week=TEST_WEEK)
    by_id = {p.project_id: p for p in si.projects}
    assert by_id[str(w.project.id)].leader_team == (str(w.nikos.id), str(w.elena.id))
    assert by_id[str(w.project.id)].leader_engineer_id == str(w.nikos.id)
    assert by_id[str(solo.id)].leader_team == ()


async def test_real_run_persists_team_and_is_faster(db_session) -> None:
    from scheduling.greedy import run_greedy_sgs
    from services.schedule_apply import persist_solved_run

    async def run_rows() -> list[ScheduleRunProjectStep]:
        si = await build_schedule_input_from_db(db_session, current_week=TEST_WEEK)
        run = await persist_solved_run(
            db_session, si, run_greedy_sgs(si), solver=SolverType.GREEDY,
            trigger_reason="manual", actor_user_id=None, activate=True,
        )
        await db_session.flush()
        design = await _design_ids(db_session)
        return [
            r for r in (
                await db_session.execute(
                    select(ScheduleRunProjectStep).where(
                        ScheduleRunProjectStep.schedule_run_id == run.id,
                        ScheduleRunProjectStep.project_id == w.project.id,
                    ).order_by(ScheduleRunProjectStep.sequence_order)
                )
            ).scalars()
            if r.step_template_id in design and not r.skipped and r.duration_weeks > 0
        ]

    w = await _world(db_session)
    solo_rows = await run_rows()
    assert solo_rows and all(r.leader_team is None for r in solo_rows)
    db_session.add_all([
        ProjectLeader(project_id=w.project.id, engineer_id=w.elena.id, position=0),
        ProjectLeader(project_id=w.project.id, engineer_id=w.nikos.id, position=1),
        ProjectLeader(project_id=w.project.id, engineer_id=w.maria.id, position=2),
    ])
    await db_session.flush()
    team_rows = await run_rows()
    assert team_rows
    for solo, team in zip(solo_rows, team_rows, strict=True):
        assert team.duration_weeks == solo.duration_weeks
        span = team.end_week - team.start_week + 1
        assert span == -(-team.duration_weeks // 3)  # I71: ceil(d / 3)
        assert team.assigned_engineer_id == w.elena.id
        assert team.leader_team == [
            {"engineer_id": str(w.elena.id), "fte": 1.0},
            {"engineer_id": str(w.nikos.id), "fte": 1.0},
            {"engineer_id": str(w.maria.id), "fte": 1.0},
        ]
        assert float(team.span_fte) == 3.0


# --- migration p75a (R66-11) ----------------------------------------------------------


def test_convert_schedule_pure() -> None:
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "alembic" / "versions" / "p75a_leader_team.py"
    spec = importlib.util.spec_from_file_location("p75a", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    a, b, c = "a", "b", "c"
    # Distinct in from_week order; the current leader moves to the front.
    assert mod.convert_schedule([(a, True), (b, True), (a, True), (c, True)], b) == [b, a, c]
    assert mod.convert_schedule([(a, True), (b, True)], None) == [a, b]
    # Inactive engineers are dropped (also a current leader).
    assert mod.convert_schedule([(a, False), (b, True)], a) == [b]
    assert mod.convert_schedule([(a, False)], a) == []


def test_p75a_migration_converts_and_up_down_up() -> None:
    import asyncio

    import asyncpg  # type: ignore[import-untyped]

    def q(url: str, sql: str, *args: Any, fetch: str = "val") -> Any:
        async def go() -> Any:
            conn = await asyncpg.connect(url.replace("postgresql+asyncpg://", "postgresql://"))
            try:
                if fetch == "exec":
                    return await conn.execute(sql, *args)
                if fetch == "rows":
                    return await conn.fetch(sql, *args)
                return await conn.fetchval(sql, *args)
            finally:
                await conn.close()

        return asyncio.run(go())

    def tx(url: str, statements: list[tuple[str, tuple[Any, ...]]]) -> None:
        async def go() -> None:
            conn = await asyncpg.connect(url.replace("postgresql+asyncpg://", "postgresql://"))
            try:
                async with conn.transaction():
                    for sql, args in statements:
                        await conn.execute(sql, *args)
            finally:
                await conn.close()

        asyncio.run(go())

    with PostgresContainer("postgres:17", driver="asyncpg") as pg:
        url = pg.get_connection_url()
        r = run_alembic(["upgrade", "p74a_project_leaders"], url)
        assert r.returncode == 0, r.stderr
        hub = uuid.uuid4()
        q(url, "INSERT INTO hubs (id, name, lab_region, is_oem) "
               "VALUES ($1, 'R&D-Greece', 'Greece', false)", hub, fetch="exec")
        eng = {n: uuid.uuid4() for n in ("a", "b", "c", "x")}
        for n, eid in eng.items():
            q(url, "INSERT INTO engineers (id, name, hub_id, fte, active, allowed_categories) "
                   "VALUES ($1, $2, $3, 1.0, true, '{}')", eid, n, hub, fetch="exec")
        tx(url, [
            ("INSERT INTO engineer_inactive_periods (id, engineer_id, from_plan_year, "
             "from_week) VALUES ($1, $2, 2026, 20)", (uuid.uuid4(), eng["x"])),
            ("UPDATE engineers SET active = false, deactivated_at = now(), "
             "deactivated_week = 20, deactivated_plan_year = 2026, "
             "deactivation_reason = 'other' WHERE id = $1", (eng["x"],)),
        ])
        projects = {n: uuid.uuid4() for n in ("team", "one", "none")}
        leaders = {"team": eng["b"], "one": eng["a"], "none": eng["a"]}
        for n, pid in projects.items():
            q(url, "INSERT INTO projects (id, name, hub_id, leader_engineer_id, status, "
                   "schedule_stale, frozen, delay_weeks, carry_over) "
                   "VALUES ($1, $2, $3, $4, 'In Queue', false, false, 0, false)",
              pid, n, hub, leaders[n], fetch="exec")
        rows = [
            ("team", "a", 1, 10), ("team", "b", 11, 20), ("team", "a", 21, 30),
            ("team", "c", 31, None),
            ("one", "x", 1, 10), ("one", "a", 11, None),
            ("none", "x", 1, None),
        ]
        for pn, en, frm, to in rows:
            q(url, "INSERT INTO project_leaders (id, project_id, engineer_id, from_week, "
                   "to_week) VALUES ($1, $2, $3, $4, $5)",
              uuid.uuid4(), projects[pn], eng[en], frm, to, fetch="exec")

        r = run_alembic(["upgrade", "p75a_leader_team"], url)
        assert r.returncode == 0, r.stderr
        assert q(url, "SELECT version_num FROM alembic_version") == "p75a_leader_team"
        team = q(url, "SELECT engineer_id FROM project_leaders WHERE project_id = $1 "
                      "ORDER BY position", projects["team"], fetch="rows")
        assert [t["engineer_id"] for t in team] == [eng["b"], eng["a"], eng["c"]]
        assert q(url, "SELECT count(*) FROM project_leaders WHERE project_id <> $1",
                 projects["team"]) == 0
        lead = {
            n: q(url, "SELECT leader_engineer_id FROM projects WHERE id = $1", pid)
            for n, pid in projects.items()
        }
        assert lead == {"team": eng["b"], "one": eng["a"], "none": eng["a"]}
        assert q(url, "SELECT count(*) FROM projects WHERE schedule_stale") == 3
        assert q(url, "SELECT count(*) FROM audit_log_entries WHERE action = 'project.update' "
                      "AND after_state->>'cause' = 'migration_p75a'") == 3
        cols = q(url, "SELECT string_agg(column_name, ',' ORDER BY column_name) FROM "
                      "information_schema.columns WHERE table_name = 'project_leaders'")
        assert cols == "created_at,engineer_id,id,position,project_id,updated_at"
        assert q(url, "SELECT count(*) FROM information_schema.columns WHERE table_name = "
                      "'schedule_run_project_steps' AND column_name IN "
                      "('leader_team', 'leader_segments', 'no_leader')") == 3
        r = run_alembic(["downgrade", "-1"], url)
        assert r.returncode == 0, r.stderr
        assert q(url, "SELECT count(*) FROM project_leaders") == 0
        assert q(url, "SELECT count(*) FROM information_schema.columns WHERE table_name = "
                      "'schedule_run_project_steps' AND column_name = 'leader_team'") == 0
        r = run_alembic(["upgrade", "p75a_leader_team"], url)
        assert r.returncode == 0, r.stderr
        assert q(url, "SELECT version_num FROM alembic_version") == "p75a_leader_team"


# --- P66-T03b: the register grid's batch (`POST /projects/register-edits`) ------------


async def _batch(client, *edits: dict[str, Any]):
    return await client.post("/projects/register-edits", json={"edits": list(edits)})


async def test_register_batch_writes_team_audit_history_and_recalc(db_session, dispatch) -> None:
    w = await _world(db_session)
    await _act_as(db_session, RoleName.ADMIN)
    async with _client(db_session) as client:
        r = await _batch(client, {
            "project_id": str(w.project.id),
            "leader_engineer_ids": _ids(w.nikos, w.elena),
            "base": {"leader_engineer_ids": _ids(w.elena)},
        })
    assert r.status_code == 200, r.text
    assert await _team_rows(db_session, w.project.id) == [(0, w.nikos.id), (1, w.elena.id)]
    project = await _fresh(db_session, w.project.id)
    assert project.leader_engineer_id == w.nikos.id and project.schedule_stale is True
    assert await _count(
        db_session, ProjectLeaderHistory, ProjectLeaderHistory.project_id == w.project.id,
        ProjectLeaderHistory.new_engineer_id == w.nikos.id,
        ProjectLeaderHistory.cause == "register_edit",
    ) == 1
    audits = (
        await db_session.execute(select(AuditLogEntry).where(
            AuditLogEntry.entity_id == str(w.project.id),
            AuditLogEntry.action == "project.update",
        ))
    ).scalars().all()
    assert any(
        (a.after_state or {}).get("leader_engineer_ids") == _ids(w.nikos, w.elena)
        for a in audits
    )
    assert len(dispatch) == 1  # the batch's one recalculation


@pytest.mark.parametrize(
    ("make_edit", "code"),
    [
        (lambda w: {"leader_engineer_ids": _ids(w.elena, w.elena)}, "LEADER_DUPLICATE"),
        (lambda w: {"leader_engineer_ids": [str(uuid.uuid4()) for _ in range(9)]},
         "LEADER_TEAM_TOO_LARGE"),
        (lambda w: {"leader_engineer_ids": _ids(w.nikos, w.elena),
                    "leader_engineer_id": str(w.elena.id)}, "LEADER_IDS_MISMATCH"),
        (lambda w: {"leader_engineer_ids": _ids(w.elena, w.only_a)}, "LEADER_CAT_NOT_ALLOWED"),
    ],
)
async def test_register_batch_team_errors_are_row_errors(db_session, make_edit, code) -> None:
    w = await _world(db_session)
    pid = w.project.id
    edit = {"project_id": str(pid), **make_edit(w)}
    await _act_as(db_session, RoleName.ADMIN)
    async with _client(db_session) as client:
        r = await _batch(client, edit)
    assert r.status_code == 422, r.text
    assert r.json()["code"] == "REGISTER_EDITS_INVALID"
    [err] = r.json()["detail"]["errors"]
    assert err["project_id"] == str(pid) and err["code"] == code
    assert await _team_rows(db_session, pid) == []


async def test_register_batch_null_team_is_a_validation_error(db_session) -> None:
    w = await _world(db_session)
    pid = w.project.id
    await _act_as(db_session, RoleName.ADMIN)
    async with _client(db_session) as client:
        r = await _batch(client, {"project_id": str(pid), "leader_engineer_ids": None})
    assert r.status_code == 422, r.text
    assert await _team_rows(db_session, pid) == []


async def test_register_batch_refuses_cross_hub_injection(db_session) -> None:
    """A Hub Planner of R&D-Greece can neither put an India engineer on a
    Greece project's team nor write the team of an India project."""

    w = await _world(db_session)
    india_project = await make_project(
        db_session, w.india, leader=w.ravi, name="India", category=ProjectCategory.C,
        priority=ProjectPriority.P2,
    )
    pid, india_id = w.project.id, india_project.id
    inject_edit = {"project_id": str(pid), "leader_engineer_ids": _ids(w.elena, w.ravi)}
    foreign_edit = {"project_id": str(india_id), "leader_engineer_ids": _ids(w.ravi, w.elena)}
    await _act_as(db_session, RoleName.HUB_PLANNER, hub_ids=[w.hub.id])
    async with _client(db_session) as client:
        inject = await _batch(client, inject_edit)
        foreign = await _batch(client, foreign_edit)
    assert inject.status_code == 422, inject.text
    assert inject.json()["detail"]["errors"][0]["code"] == "LEADER_NOT_IN_CAPACITY_HUB"
    assert foreign.status_code == 403, foreign.text
    assert foreign.json()["detail"]["errors"][0]["code"] == "FORBIDDEN_PROJECT"
    assert await _team_rows(db_session, pid) == []
    assert await _team_rows(db_session, india_id) == []


async def test_register_batch_stale_team_base_conflicts(db_session) -> None:
    w = await _world(db_session)
    await _act_as(db_session, RoleName.ADMIN)
    async with _client(db_session) as client:
        await _patch(client, w.project.id, {"leader_engineer_ids": _ids(w.nikos, w.elena)})
        r = await _batch(client, {
            "project_id": str(w.project.id),
            "leader_engineer_ids": _ids(w.elena, w.nikos, w.maria),
            "base": {"leader_engineer_ids": _ids(w.elena, w.nikos)},
        })
    assert r.status_code == 409, r.text
    assert [c["field"] for c in r.json()["conflicts"]] == ["leader_engineer_ids"]
