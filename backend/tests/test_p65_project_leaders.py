"""P65-T03 part 1: several leaders by week range, backend (ADR 0074,
DOMAIN_RULES "Several leaders by week range" R65-1 … R65-3, R65-8).

In-session tests (the shared container, one rolled-back transaction per
test): `GET /projects/{id}/leaders` (shape, version, scope), `PUT` (Super
Admin only; every 422 code; 409 stale `base_version`; R65-3 current leader
covering / next / last; `leader_is_provisional`; history row; audit; stale),
the R65-1 single-leader guard on PATCH / register batch / deactivation, the
Gantt `leader_segments`, and the part-2 engine-input loader.

The migration's up / down / up is in `test_p65_migration_up_down_up`, on its
own container.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, update
from testcontainers.postgres import PostgresContainer

import api.routers.engineers as engineers_router
import api.routers.projects as projects_router
from api.db import get_db
from api.main import app
from models.audit import AuditLogEntry
from models.engineer import Engineer, EngineerInactivePeriod, ProjectLeaderHistory
from models.enums import (
    EngineerAllowedCategory,
    HubName,
    LabRegion,
    ProjectCategory,
    ProjectPriority,
    ProjectStatus,
    RoleName,
    SolverType,
)
from models.project import Project
from models.project_leader import ProjectLeader
from models.schedule import ScheduleRunProjectStep
from scheduling.greedy import run_greedy_sgs
from scheduling.types import LeaderSpan
from schemas.project_leaders import ProjectLeaderRowWrite
from services.project_leaders import (
    LeaderRange,
    current_leader_for,
    leaders_version,
    load_leader_schedules,
    served_leader_segments,
)
from services.project_steps import sync_project_steps
from services.schedule_apply import persist_solved_run
from services.schedule_persistence import build_schedule_input_from_db
from tests._plan_week import TEST_WEEK
from tests.auth_helpers import (
    clear_current_principal_override,
    make_principal,
    override_current_principal,
)
from tests.conftest import run_alembic
from tests.factories import make_engineer, make_hub, make_project, make_user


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
    w.other = await make_hub(db_session, name=HubName.PD_INDIA, lab_region=LabRegion.INDIA)
    cats = [EngineerAllowedCategory.C, EngineerAllowedCategory.A]
    w.elena = await make_engineer(db_session, w.hub, name="Elena", allowed_categories=cats)
    w.nikos = await make_engineer(db_session, w.hub, name="Nikos", allowed_categories=cats)
    w.maria = await make_engineer(db_session, w.hub, name="Maria", allowed_categories=cats)
    w.project = await make_project(
        db_session, w.hub, leader=w.elena, name="Lead Me", category=ProjectCategory.C,
        priority=ProjectPriority.P2, schedule_stale=False, leader_is_provisional=True,
    )
    await sync_project_steps(db_session, w.project, False)
    await db_session.flush()
    return w


async def _deactivate_in_db(db_session, engineer: Engineer) -> None:
    engineer.active = False
    engineer.deactivated_at = datetime.now(UTC)
    engineer.deactivated_week = 20
    engineer.deactivated_plan_year = 2026
    engineer.deactivation_reason = "other"
    db_session.add(
        EngineerInactivePeriod(engineer_id=engineer.id, from_plan_year=2026, from_week=20)
    )
    await db_session.flush()


def _row(engineer: Engineer, frm: int, to: int | None, pct: int | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"engineer_id": str(engineer.id), "from_week": frm, "to_week": to}
    if pct is not None:
        out["time_pct"] = pct
    return out


async def _put(client, project_id, rows, base_version=None):
    return await client.put(
        f"/projects/{project_id}/leaders", json={"base_version": base_version, "rows": rows}
    )


async def _fresh_project(db_session, pid) -> Project:
    return (
        await db_session.execute(
            select(Project).where(Project.id == pid).execution_options(populate_existing=True)
        )
    ).scalar_one()


async def _count(db_session, model, *where) -> int:
    return (
        await db_session.execute(select(func.count()).select_from(model).where(*where))
    ).scalar_one()


# --- R65-3 (pure) ---------------------------------------------------------------------


def _r(eid: uuid.UUID, frm: int, to: int | None) -> LeaderRange:
    return LeaderRange(engineer_id=eid, from_week=frm, to_week=to)


def test_current_leader_covering_next_last() -> None:
    a, b, c = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    rows = [_r(b, 40, 50), _r(a, 10, 20), _r(c, 60, None)]
    assert current_leader_for(rows, 15) == a  # covering
    assert current_leader_for(rows, 20) == a  # inclusive end
    assert current_leader_for(rows, 5) == a  # none covers: the next to start
    assert current_leader_for(rows, 30) == b  # gap: the next to start
    assert current_leader_for(rows, 100) == c  # open-ended row covers
    assert current_leader_for([_r(a, 10, 20), _r(b, 30, 40)], 99) == b  # last row
    assert current_leader_for([], 31) is None


# --- GET ------------------------------------------------------------------------------


async def test_get_empty_schedule(db_session) -> None:
    w = await _world(db_session)
    # A Workspace reader without Registration access.
    await _act_as(db_session, RoleName.EXECUTIVE_VIEWER)
    async with _client(db_session) as client:
        resp = await client.get(f"/projects/{w.project.id}/leaders")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body == {
        "project_id": str(w.project.id),
        "current_leader_engineer_id": str(w.elena.id),
        "version": leaders_version([]),
        "rows": [],
    }


async def test_get_is_hub_scoped(db_session) -> None:
    w = await _world(db_session)
    await _act_as(db_session, RoleName.HUB_PLANNER, hub_ids=[w.other.id])
    async with _client(db_session) as client:
        resp = await client.get(f"/projects/{w.project.id}/leaders")
    assert resp.status_code == 404


async def test_get_unknown_project_404(db_session) -> None:
    await _world(db_session)
    await _act_as(db_session, RoleName.SUPER_ADMIN)
    async with _client(db_session) as client:
        resp = await client.get(f"/projects/{uuid.uuid4()}/leaders")
    assert resp.status_code == 404


# --- PUT: success ---------------------------------------------------------------------


async def test_put_replaces_rows_sets_current_leader_history_audit_stale(db_session) -> None:
    w = await _world(db_session)
    user = await _act_as(db_session, RoleName.SUPER_ADMIN)
    async with _client(db_session) as client:
        before = (await client.get(f"/projects/{w.project.id}/leaders")).json()
        # Unsorted on purpose; Nikos covers the current week (TEST_WEEK = 31).
        resp = await _put(
            client, w.project.id,
            [_row(w.maria, 41, None, 50), _row(w.elena, 1, 20), _row(w.nikos, 21, 40)],
            base_version=before["version"],
        )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["current_leader_engineer_id"] == str(w.nikos.id)
    assert body["version"] != before["version"]
    assert [
        (r["engineer_name"], r["from_week"], r["to_week"], r["time_pct"], r["engineer_active"])
        for r in body["rows"]
    ] == [
        ("Elena", 1, 20, 100, True),
        ("Nikos", 21, 40, 100, True),
        ("Maria", 41, None, 50, True),
    ]

    project = await _fresh_project(db_session, w.project.id)
    assert project.leader_engineer_id == w.nikos.id
    assert project.leader_is_provisional is False
    assert project.schedule_stale is True
    assert project.has_leader_schedule is True

    history = (
        await db_session.execute(
            select(ProjectLeaderHistory).where(ProjectLeaderHistory.project_id == w.project.id)
        )
    ).scalars().all()
    assert [(h.engineer_id, h.new_engineer_id, h.cause, h.to_week) for h in history] == [
        (w.elena.id, w.nikos.id, "project_update", TEST_WEEK)
    ]
    assert history[0].changed_by_user_id == user.id

    audit = (
        await db_session.execute(
            select(AuditLogEntry).where(
                AuditLogEntry.action == "project.leaders",
                AuditLogEntry.entity_id == str(w.project.id),
            )
        )
    ).scalars().all()
    assert len(audit) == 1
    assert audit[0].actor_user_id == user.id
    assert audit[0].entity_type == "Project"
    assert audit[0].before_state["leaders"] == []
    assert audit[0].before_state["leader_engineer_id"] == str(w.elena.id)
    assert [r["engineer_id"] for r in audit[0].after_state["leaders"]] == [
        str(w.elena.id), str(w.nikos.id), str(w.maria.id)
    ]
    assert audit[0].after_state["leader_engineer_id"] == str(w.nikos.id)
    for state in (audit[0].before_state, audit[0].after_state):
        assert not {"tcogs", "gross_margin", "selling_price", "customer_name"} & set(state)


async def test_put_current_leader_next_and_last(db_session) -> None:
    w = await _world(db_session)
    await _act_as(db_session, RoleName.SUPER_ADMIN)
    async with _client(db_session) as client:
        # Nothing covers week 31: the next row to start (Maria at 50).
        resp = await _put(
            client, w.project.id, [_row(w.nikos, 1, 10), _row(w.maria, 50, 60)]
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["current_leader_engineer_id"] == str(w.maria.id)
        # Every row is over: the last row (Nikos 20..25).
        resp = await _put(
            client, w.project.id, [_row(w.maria, 1, 10), _row(w.nikos, 20, 25)]
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["current_leader_engineer_id"] == str(w.nikos.id)
    # Two leader changes: Elena -> Maria -> Nikos.
    history = (
        await db_session.execute(
            select(ProjectLeaderHistory.engineer_id, ProjectLeaderHistory.new_engineer_id)
            .where(ProjectLeaderHistory.project_id == w.project.id)
            .order_by(ProjectLeaderHistory.created_at)
        )
    ).all()
    assert {tuple(h) for h in history} == {(w.elena.id, w.maria.id), (w.maria.id, w.nikos.id)}


async def test_put_same_leader_no_history_row(db_session) -> None:
    w = await _world(db_session)
    await _act_as(db_session, RoleName.SUPER_ADMIN)
    async with _client(db_session) as client:
        resp = await _put(client, w.project.id, [_row(w.elena, 1, None)])
    assert resp.status_code == 200, resp.text
    assert await _count(
        db_session, ProjectLeaderHistory, ProjectLeaderHistory.project_id == w.project.id
    ) == 0
    project = await _fresh_project(db_session, w.project.id)
    # Leader weeks changed (no schedule -> one), so the plan is stale.
    assert project.schedule_stale is True
    assert project.leader_is_provisional is False


async def test_put_time_pct_only_not_stale(db_session) -> None:
    w = await _world(db_session)
    await _act_as(db_session, RoleName.SUPER_ADMIN)
    async with _client(db_session) as client:
        first = await _put(client, w.project.id, [_row(w.elena, 1, None)])
        await db_session.execute(
            update(Project).where(Project.id == w.project.id).values(schedule_stale=False)
        )
        resp = await _put(
            client, w.project.id, [_row(w.elena, 1, None, 40)],
            base_version=first.json()["version"],
        )
    assert resp.status_code == 200, resp.text
    assert resp.json()["rows"][0]["time_pct"] == 40
    # R65-7: % of time does not change scheduling.
    assert (await _fresh_project(db_session, w.project.id)).schedule_stale is False


async def test_put_on_hold_project_not_stale(db_session) -> None:
    w = await _world(db_session)
    await db_session.execute(
        update(Project)
        .where(Project.id == w.project.id)
        .values(status=ProjectStatus.ON_HOLD, priority=None, band_rank=None)
    )
    await _act_as(db_session, RoleName.SUPER_ADMIN)
    async with _client(db_session) as client:
        resp = await _put(client, w.project.id, [_row(w.nikos, 1, None)])
    assert resp.status_code == 200, resp.text
    project = await _fresh_project(db_session, w.project.id)
    assert project.leader_engineer_id == w.nikos.id
    assert project.schedule_stale is False


async def test_put_empty_list_removes_schedule_keeps_leader(db_session) -> None:
    w = await _world(db_session)
    await _act_as(db_session, RoleName.SUPER_ADMIN)
    async with _client(db_session) as client:
        first = await _put(client, w.project.id, [_row(w.nikos, 1, None)])
        resp = await _put(client, w.project.id, [], base_version=first.json()["version"])
    assert resp.status_code == 200, resp.text
    assert resp.json()["rows"] == []
    assert resp.json()["current_leader_engineer_id"] == str(w.nikos.id)
    assert await _count(db_session, ProjectLeader, ProjectLeader.project_id == w.project.id) == 0


# --- PUT: errors ----------------------------------------------------------------------


@pytest.mark.parametrize("role", [RoleName.ADMIN, RoleName.PORTFOLIO_MANAGER])
async def test_put_super_admin_only(db_session, role) -> None:
    w = await _world(db_session)
    await _act_as(db_session, role)
    async with _client(db_session) as client:
        resp = await _put(client, w.project.id, [_row(w.nikos, 1, None)])
    assert resp.status_code == 403
    assert resp.json()["code"] == "SUPER_ADMIN_ONLY"
    assert await _count(db_session, ProjectLeader) == 0


async def test_put_engineer_role_403(db_session) -> None:
    w = await _world(db_session)
    await _act_as(db_session, RoleName.ENGINEER)
    async with _client(db_session) as client:
        resp = await _put(client, w.project.id, [_row(w.nikos, 1, None)])
    assert resp.status_code == 403


async def test_put_unknown_project_404(db_session) -> None:
    w = await _world(db_session)
    await _act_as(db_session, RoleName.SUPER_ADMIN)
    async with _client(db_session) as client:
        resp = await _put(client, uuid.uuid4(), [_row(w.nikos, 1, None)])
    assert resp.status_code == 404


def _bad(eng: Engineer) -> list[tuple[str, list[dict[str, Any]], str]]:
    return [
        ("too many", [_row(eng, i * 10 + 1, i * 10 + 5) for i in range(9)], "LEADER_TOO_MANY"),
        ("from > to", [_row(eng, 20, 10)], "LEADER_BAD_RANGE"),
        ("from 0", [_row(eng, 0, 10)], "LEADER_BAD_RANGE"),
        ("beyond 5200", [_row(eng, 5000, 5201)], "LEADER_BAD_RANGE"),
        ("pct 0", [_row(eng, 1, 10, 0)], "LEADER_BAD_RANGE"),
        ("pct 101", [_row(eng, 1, 10, 101)], "LEADER_BAD_RANGE"),
        ("open not last", [_row(eng, 1, None), _row(eng, 20, 30)], "LEADER_OPEN_NOT_LAST"),
        ("overlap", [_row(eng, 1, 20), _row(eng, 20, 30)], "LEADER_RANGES_OVERLAP"),
        (
            "overlap a long earlier row",
            [_row(eng, 1, 100), _row(eng, 101, 110), _row(eng, 5, 8)],
            "LEADER_RANGES_OVERLAP",
        ),
        ("overlap open last", [_row(eng, 1, 30), _row(eng, 25, None)], "LEADER_RANGES_OVERLAP"),
    ]


async def test_put_shape_errors(db_session) -> None:
    w = await _world(db_session)
    await _act_as(db_session, RoleName.SUPER_ADMIN)
    async with _client(db_session) as client:
        for label, rows, code in _bad(w.nikos):
            resp = await _put(client, w.project.id, rows)
            assert resp.status_code == 422, (label, resp.text)
            assert resp.json()["code"] == code, (label, resp.json())
            assert isinstance(resp.json()["detail"], list), label
    assert await _count(db_session, ProjectLeader) == 0
    project = await _fresh_project(db_session, w.project.id)
    assert project.leader_engineer_id == w.elena.id and project.schedule_stale is False


async def test_put_overlap_points_at_the_request_row(db_session) -> None:
    w = await _world(db_session)
    await _act_as(db_session, RoleName.SUPER_ADMIN)
    async with _client(db_session) as client:
        resp = await _put(client, w.project.id, [_row(w.nikos, 15, 30), _row(w.elena, 1, 20)])
    assert resp.json()["code"] == "LEADER_RANGES_OVERLAP"
    assert resp.json()["detail"][0]["loc"] == ["body", "rows", 0, "from_week"]


async def test_put_gaps_and_same_engineer_twice_allowed(db_session) -> None:
    w = await _world(db_session)
    await _act_as(db_session, RoleName.SUPER_ADMIN)
    async with _client(db_session) as client:
        resp = await _put(
            client, w.project.id,
            [_row(w.nikos, 1, 10), _row(w.elena, 15, 20), _row(w.nikos, 25, None)],
        )
    assert resp.status_code == 200, resp.text
    assert len(resp.json()["rows"]) == 3


async def test_put_unknown_engineer(db_session) -> None:
    w = await _world(db_session)
    await _act_as(db_session, RoleName.SUPER_ADMIN)
    async with _client(db_session) as client:
        resp = await _put(
            client, w.project.id,
            [{"engineer_id": str(uuid.uuid4()), "from_week": 1, "to_week": None}],
        )
    assert resp.status_code == 422
    assert resp.json()["code"] == "LEADER_UNKNOWN"


async def test_put_inactive_engineer(db_session) -> None:
    w = await _world(db_session)
    await _deactivate_in_db(db_session, w.maria)
    await _act_as(db_session, RoleName.SUPER_ADMIN)
    async with _client(db_session) as client:
        resp = await _put(client, w.project.id, [_row(w.maria, 1, None)])
    assert resp.status_code == 422
    assert resp.json()["code"] == "LEADER_INACTIVE"


async def test_put_keeps_stored_row_of_a_deactivated_engineer(db_session) -> None:
    """A stored, unchanged row may keep an engineer deactivated since (their
    weeks stop supplying, R65-5); the current leader must still be active."""

    w = await _world(db_session)
    await _act_as(db_session, RoleName.SUPER_ADMIN)
    async with _client(db_session) as client:
        first = await _put(client, w.project.id, [_row(w.maria, 1, 20), _row(w.nikos, 21, None)])
        assert first.status_code == 200, first.text
        await _deactivate_in_db(db_session, w.maria)
        # Maria's past row unchanged, Nikos's % changed: accepted.
        resp = await _put(
            client, w.project.id, [_row(w.maria, 1, 20), _row(w.nikos, 21, None, 60)],
            base_version=first.json()["version"],
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["rows"][0]["engineer_active"] is False
        # Moving Maria's row to cover the current week: refused.
        resp = await _put(
            client, w.project.id, [_row(w.maria, 1, 40), _row(w.nikos, 41, None)],
            base_version=resp.json()["version"],
        )
        assert resp.status_code == 422
        assert resp.json()["code"] == "LEADER_INACTIVE"


async def test_put_stale_base_version_409(db_session) -> None:
    w = await _world(db_session)
    await _act_as(db_session, RoleName.SUPER_ADMIN)
    async with _client(db_session) as client:
        start = (await client.get(f"/projects/{w.project.id}/leaders")).json()["version"]
        first = await _put(client, w.project.id, [_row(w.nikos, 1, None)], base_version=start)
        assert first.status_code == 200
        # A second editor started from the same empty schedule.
        resp = await _put(client, w.project.id, [_row(w.maria, 1, None)], base_version=start)
        assert resp.status_code == 409, resp.text
        body = resp.json()
        assert body["code"] == "EDIT_CONFLICT"
        conflict, version = body["conflicts"]
        assert version["field"] == "version"
        assert version["your_value"] == start
        assert version["current_value"] == first.json()["version"]
        assert conflict["entity"] == "project"
        assert conflict["id"] == str(w.project.id)
        assert conflict["field"] == "leaders"
        assert conflict["current_value"][0]["engineer_id"] == str(w.nikos.id)
        assert conflict["your_value"][0]["engineer_id"] == str(w.maria.id)
        assert conflict["changed_by"] == "Test User"
        # Asking for exactly the stored schedule is not a conflict.
        same = await _put(client, w.project.id, [_row(w.nikos, 1, None)], base_version=start)
        assert same.status_code == 200, same.text
    rows = (await db_session.execute(select(ProjectLeader))).scalars().all()
    assert [r.engineer_id for r in rows] == [w.nikos.id]


# --- R65-1 guard ----------------------------------------------------------------------


async def _with_schedule(db_session, w) -> None:
    db_session.add(
        ProjectLeader(project_id=w.project.id, engineer_id=w.elena.id, from_week=1, to_week=None)
    )
    await db_session.flush()


async def test_patch_leader_on_scheduled_project_422(db_session) -> None:
    w = await _world(db_session)
    await _with_schedule(db_session, w)
    await _act_as(db_session, RoleName.SUPER_ADMIN)
    async with _client(db_session) as client:
        resp = await client.patch(
            f"/projects/{w.project.id}", json={"leader_engineer_id": str(w.nikos.id)}
        )
        assert resp.status_code == 422, resp.text
        assert resp.json()["code"] == "LEADER_SCHEDULE_SET"
        # Re-sending the stored leader is not a change.
        ok = await client.patch(
            f"/projects/{w.project.id}",
            json={"leader_engineer_id": str(w.elena.id), "name": "Renamed"},
        )
        assert ok.status_code == 200, ok.text
    assert (await _fresh_project(db_session, w.project.id)).leader_engineer_id == w.elena.id


async def test_patch_leader_without_schedule_unchanged(db_session) -> None:
    w = await _world(db_session)
    await _act_as(db_session, RoleName.ADMIN)
    async with _client(db_session) as client:
        resp = await client.patch(
            f"/projects/{w.project.id}", json={"leader_engineer_id": str(w.nikos.id)}
        )
    assert resp.status_code == 200, resp.text
    assert resp.json()["leader_engineer_id"] == str(w.nikos.id)


async def test_register_batch_leader_on_scheduled_project_422(db_session) -> None:
    w = await _world(db_session)
    await _with_schedule(db_session, w)
    await _act_as(db_session, RoleName.SUPER_ADMIN)
    async with _client(db_session) as client:
        resp = await client.post(
            "/projects/register-edits",
            json={
                "edits": [
                    {"project_id": str(w.project.id), "leader_engineer_id": str(w.nikos.id)}
                ]
            },
        )
    assert resp.status_code == 422, resp.text
    body = resp.json()
    assert body["code"] == "REGISTER_EDITS_INVALID"
    assert [e["code"] for e in body["detail"]["errors"]] == ["LEADER_SCHEDULE_SET"]


async def test_deactivation_popup_refuses_scheduled_project(db_session) -> None:
    """R65-1: the current leader of a scheduled project is changed through
    the leader schedule. Deactivating an engineer who only appears in a
    schedule's rows (not the current leader) stays allowed."""

    w = await _world(db_session)
    await _with_schedule(db_session, w)
    await _act_as(db_session, RoleName.SUPER_ADMIN)
    # The 422 rolls the request back, expiring the ORM objects.
    pid, elena_id, nikos_id, maria_id = w.project.id, w.elena.id, w.nikos.id, w.maria.id
    async with _client(db_session) as client:
        token = (await client.get(f"/engineers/{elena_id}/deactivation-preview")).json()[
            "led_projects_token"
        ]
        resp = await client.post(
            f"/engineers/{elena_id}/deactivate",
            json={
                "reason": "left_company",
                "led_projects_token": token,
                "reassignments": [
                    {"project_id": str(pid), "leader_engineer_id": str(nikos_id)}
                ],
            },
        )
        assert resp.status_code == 422, resp.text
        assert resp.json()["code"] == "LEADER_SCHEDULE_SET"
        assert resp.json()["detail"][0]["row_index"] == 0

        # Maria is in a future row only: she leads no open project.
        db_session.add(
            ProjectLeader(project_id=pid, engineer_id=maria_id, from_week=200,
                          to_week=210)
        )
        await db_session.execute(
            update(ProjectLeader)
            .where(ProjectLeader.engineer_id == elena_id)
            .values(to_week=199)
        )
        await db_session.flush()
        token = (await client.get(f"/engineers/{maria_id}/deactivation-preview")).json()[
            "led_projects_token"
        ]
        resp = await client.post(
            f"/engineers/{maria_id}/deactivate",
            json={"reason": "left_company", "led_projects_token": token, "reassignments": []},
        )
        assert resp.status_code == 200, resp.text


# --- Gantt ----------------------------------------------------------------------------


async def test_gantt_leader_segments(db_session) -> None:
    w = await _world(db_session)
    schedule_input = await build_schedule_input_from_db(db_session, current_week=TEST_WEEK)
    await persist_solved_run(
        db_session, schedule_input, run_greedy_sgs(schedule_input),
        solver=SolverType.GREEDY, trigger_reason="manual", actor_user_id=None, activate=True,
    )
    await db_session.flush()
    await _act_as(db_session, RoleName.SUPER_ADMIN)
    async with _client(db_session) as client:
        gantt = (await client.get("/gantt", params={"project_id": str(w.project.id)})).json()
        [row] = [p for p in gantt["rows"] if p["project_id"] == str(w.project.id)]
        assert row["steps"]
        assert all(s["leader_segments"] is None for s in row["steps"])

        step = (
            await db_session.execute(
                select(ScheduleRunProjectStep)
                .where(
                    ScheduleRunProjectStep.project_id == w.project.id,
                    ScheduleRunProjectStep.assigned_engineer_id.is_not(None),
                )
                .limit(1)
            )
        ).scalar_one()
        step.leader_segments = [
            {"engineer_id": str(w.nikos.id), "from_week": step.start_week + 1,
             "to_week": step.end_week},
            {"engineer_id": str(w.elena.id), "from_week": step.start_week,
             "to_week": step.start_week},
        ]
        await db_session.flush()
        gantt = (await client.get("/gantt", params={"project_id": str(w.project.id)})).json()
    [row] = [p for p in gantt["rows"] if p["project_id"] == str(w.project.id)]
    [served] = [s for s in row["steps"] if s["step_id"] == step.step_template_id]
    assert served["leader_segments"] == [
        {"engineer_id": str(w.elena.id), "engineer_name": "Elena",
         "from_week": step.start_week, "to_week": step.start_week},
        {"engineer_id": str(w.nikos.id), "engineer_name": "Nikos",
         "from_week": step.start_week + 1, "to_week": step.end_week},
    ]


def test_served_leader_segments_tolerates_bad_entries() -> None:
    eid = uuid.uuid4()
    assert served_leader_segments(None, {}) is None
    assert served_leader_segments([], {}) is None
    assert served_leader_segments([{"engineer_id": "x"}, 3], {}) is None
    [seg] = served_leader_segments(
        [{"engineer_id": str(eid), "from_week": 5, "to_week": 6}], {eid: "A"}
    ) or []
    assert (seg.engineer_name, seg.from_week, seg.to_week) == ("A", 5, 6)


# --- Engine input (part 2) ------------------------------------------------------------


async def test_load_leader_schedules(db_session) -> None:
    w = await _world(db_session)
    other = await make_project(db_session, w.hub, leader=w.nikos, name="No schedule")
    db_session.add_all(
        [
            ProjectLeader(project_id=w.project.id, engineer_id=w.nikos.id, from_week=40,
                          to_week=None, time_pct=30),
            ProjectLeader(project_id=w.project.id, engineer_id=w.elena.id, from_week=1,
                          to_week=39),
        ]
    )
    await db_session.flush()
    out = await load_leader_schedules(db_session, [w.project.id, other.id])
    assert out == {
        w.project.id: (
            LeaderSpan(engineer_id=str(w.elena.id), from_week=1, to_week=39),
            LeaderSpan(engineer_id=str(w.nikos.id), from_week=40, to_week=None),
        )
    }
    assert await load_leader_schedules(db_session, []) == {}


# --- Schema / OpenAPI -----------------------------------------------------------------


def test_openapi_contract() -> None:
    spec = app.openapi()
    paths = spec["paths"]["/projects/{project_id}/leaders"]
    assert set(paths) == {"get", "put"}
    schemas = spec["components"]["schemas"]
    read = schemas["ProjectLeadersRead"]
    assert set(read["properties"]) == {
        "project_id", "current_leader_engineer_id", "version", "rows"
    }
    assert set(schemas["ProjectLeaderRowRead"]["properties"]) == {
        "engineer_id", "engineer_name", "engineer_active", "from_week", "to_week", "time_pct"
    }
    write = schemas["ProjectLeadersWrite"]
    assert set(write["properties"]) == {"base_version", "rows"}
    assert write["required"] == ["rows"]
    assert set(schemas["ProjectLeaderRowWrite"]["properties"]) == {
        "engineer_id", "from_week", "to_week", "time_pct"
    }
    assert set(schemas["ProjectLeaderRowWrite"]["required"]) == {
        "engineer_id", "from_week", "to_week"
    }
    assert set(schemas["GanttLeaderSegment"]["properties"]) == {
        "engineer_id", "engineer_name", "from_week", "to_week"
    }
    assert "leader_segments" in schemas["GanttStepRow"]["properties"]


def test_write_row_rejects_unknown_keys() -> None:
    with pytest.raises(ValueError):
        ProjectLeaderRowWrite.model_validate(
            {"engineer_id": str(uuid.uuid4()), "from_week": 1, "to_week": None, "x": 1}
        )


# --- Migration ------------------------------------------------------------------------


def test_p65_migration_up_down_up() -> None:
    import asyncio

    import asyncpg  # type: ignore[import-untyped]

    def q(url: str, sql: str) -> Any:
        async def go() -> Any:
            conn = await asyncpg.connect(url.replace("postgresql+asyncpg://", "postgresql://"))
            try:
                return await conn.fetchval(sql)
            finally:
                await conn.close()

        return asyncio.run(go())

    table = "SELECT to_regclass('public.project_leaders') IS NOT NULL"
    column = (
        "SELECT count(*) FROM information_schema.columns WHERE table_name = "
        "'schedule_run_project_steps' AND column_name IN ('leader_segments', 'no_leader')"
    )
    with PostgresContainer("postgres:17", driver="asyncpg") as pg:
        url = pg.get_connection_url()
        r = run_alembic(["upgrade", "head"], url)
        assert r.returncode == 0, r.stderr
        assert q(url, table) is True and q(url, column) == 2
        assert q(url, "SELECT version_num FROM alembic_version") == "p74a_project_leaders"
        checks = q(
            url,
            "SELECT string_agg(conname, ',' ORDER BY conname) FROM pg_constraint "
            "WHERE conrelid = 'project_leaders'::regclass AND contype = 'c'",
        )
        assert checks == "ck_project_leaders_time_pct_range,ck_project_leaders_week_range"
        r = run_alembic(["downgrade", "-1"], url)
        assert r.returncode == 0, r.stderr
        assert q(url, table) is False and q(url, column) == 0
        r = run_alembic(["upgrade", "head"], url)
        assert r.returncode == 0, r.stderr
        assert q(url, table) is True and q(url, column) == 2


async def test_has_leader_schedule_served(db_session) -> None:
    w = await _world(db_session)
    await _act_as(db_session, RoleName.SUPER_ADMIN)
    pid = str(w.project.id)
    async with _client(db_session) as client:
        assert (await client.get(f"/projects/{pid}")).json()["has_leader_schedule"] is False
        listed = (await client.get("/projects")).json()
        assert [p["has_leader_schedule"] for p in listed if p["id"] == pid] == [False]
        assert (await _put(client, w.project.id, [_row(w.nikos, 1, None)])).status_code == 200
        assert (await client.get(f"/projects/{pid}")).json()["has_leader_schedule"] is True
        listed = (await client.get("/projects")).json()
        assert [p["has_leader_schedule"] for p in listed if p["id"] == pid] == [True]
        rows = (await client.get("/dashboard/projects")).json()["rows"]
        assert [r["has_leader_schedule"] for r in rows if r["project_id"] == pid] == [True]
        patched = await client.patch(f"/projects/{pid}", json={"name": "Renamed"})
        assert patched.json()["has_leader_schedule"] is True
        assert (await _put(client, w.project.id, [])).status_code == 200
        assert (await client.get(f"/projects/{pid}")).json()["has_leader_schedule"] is False


def test_openapi_required_fields() -> None:
    schemas = app.openapi()["components"]["schemas"]
    assert "leader_segments" in schemas["GanttStepRow"]["required"]
    for name in ("ProjectRead", "ProjectListItem", "ProjectFilterRow"):
        assert "has_leader_schedule" in schemas[name]["required"], name
