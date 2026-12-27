"""P67-69-T05 qa-inspector gap tests (ADR 0076 / 0077 / 0078; DOMAIN_RULES R67
/ R68 / R69 as ruled in MEMORY "[2026-12-18] P68-T02 (workflow-auditor)").

Gaps in the builders' suites that these cover:

- p76a on a POPULATED database: every pre-existing business row (hubs,
  engineers, projects, workflows, templates, project rows, leaders) keeps
  every pre-p76a column byte-identical across upgrade -> downgrade -> upgrade
  (additive only; the hosted-data rule). The downgrade refuses while a
  project-only template exists and leaves the database at p76a, unchanged.
- R69-7 / ADR 0077: a project-only DESIGN step can take helpers through the
  project PATCH; a project-only lab step cannot (HELPER_STEP_NOT_DESIGN);
  removing the PS step deletes its helpers and lists them in the audit
  (R69-9); a removed id is never valid for a helper write again.
- `GET /projects/{id}/steps` hub scope (404 outside) and read-only roles.
- R69-6 precedence edit round trip: what the dialog reads back as a PS step's
  predecessors is what the server stores (no silent no-op edit).
"""

from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select

import services.priority_move as priority_move
from api.db import get_db
from api.main import app
from models.audit import AuditLogEntry
from models.enums import RoleName
from models.project_step_helper import ProjectStepHelper
from tests.auth_helpers import clear_current_principal_override
from tests.conftest import run_alembic
from tests.p12_helpers import act_as, client_for
from tests.test_p69_project_steps_api import _add, _url, _world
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


async def _helpers(db, pid) -> list[tuple[str, uuid.UUID, int, str]]:
    return [
        (h.step_id, h.engineer_id, h.help_days, h.unit)
        for h in (
            await db.execute(
                select(ProjectStepHelper)
                .where(ProjectStepHelper.project_id == pid)
                .execution_options(populate_existing=True)
            )
        ).scalars()
    ]


# --- helpers on project-only steps (R69-7 x ADR 0077) ------------------------------------


async def test_ps_design_step_takes_helpers_and_removal_deletes_them(db_session, dispatch):
    w = await _world(db_session)
    await act_as(db_session, RoleName.ADMIN)
    async with client_for(db_session) as client:
        design = (await _add(client, w, name="Own design", kind="design", weeks=2)).json()
        sid = design["step"]["step_id"]
        lab = (await _add(client, w, name="Own lab", kind="lab")).json()["step"]["step_id"]
        ok = await client.patch(
            f"/projects/{w.project.id}",
            json={
                "step_helpers": [
                    {"step_id": sid, "engineer_id": str(w.helper.id), "amount": 3, "unit": "days"}
                ]
            },
        )
        on_lab = await client.patch(
            f"/projects/{w.project.id}",
            json={
                "step_helpers": [
                    {"step_id": lab, "engineer_id": str(w.helper.id), "amount": 1, "unit": "weeks"}
                ]
            },
        )
        served = (await client.get(f"/projects/{w.project.id}")).json()["step_helpers"]
        removed = await client.delete(_url(w, sid))
        again = await client.patch(
            f"/projects/{w.project.id}",
            json={
                "step_helpers": [
                    {"step_id": sid, "engineer_id": str(w.helper.id), "amount": 3, "unit": "days"}
                ]
            },
        )
    assert ok.status_code == 200, ok.text
    assert [(h["step_id"], h["amount"], h["unit"], h["help_days"]) for h in served] == [
        (sid, 3, "days", 3)
    ]
    assert served[0]["step_name"] == "Own design"
    assert (on_lab.status_code, on_lab.json()["code"]) == (422, "HELPER_STEP_NOT_DESIGN")
    assert removed.status_code == 200, removed.text
    assert await _helpers(db_session, w.project.id) == []
    [audit] = list(
        (
            await db_session.execute(
                select(AuditLogEntry).where(AuditLogEntry.action == "project_step.remove")
            )
        ).scalars()
    )
    assert audit.after_state["helpers_removed"], audit.after_state
    assert str(w.helper.id) in str(audit.after_state["helpers_removed"])
    # R69-9: a removed id is never valid again.
    assert (again.status_code, again.json()["code"]) == (422, "HELPER_STEP_NOT_DESIGN")
    assert await _helpers(db_session, w.project.id) == []


# --- GET /projects/{id}/steps scope ------------------------------------------------------


async def test_steps_read_is_hub_scoped_and_needs_registration_read(db_session, dispatch):
    w = await _world(db_session)
    await act_as(db_session, RoleName.HUB_PLANNER, hub_ids=[w.india.id])
    async with client_for(db_session) as client:
        outside = await client.get(_url(w))
    await act_as(db_session, RoleName.EXECUTIVE_VIEWER)
    async with client_for(db_session) as client:
        viewer = await client.get(_url(w))
        viewer_add = await _add(client, w)
    assert outside.status_code == 404
    # Contract (MEMORY P68-T04 + P69-T03): readable with Project Registration
    # READ only; the Executive Viewer has none, so read and write are 403.
    assert viewer.status_code == 403, viewer.text
    assert viewer_add.status_code == 403


# --- R69-6 precedence round trip ----------------------------------------------------------


async def test_ps_predecessor_edit_reads_back_what_was_sent(db_session, dispatch):
    """Two PS steps after PDD-C, both with the default precedence. The
    second one's default successors are "the steps that had PDD-C as a
    predecessor", which include the first PS step, so the first one is read
    back with predecessors [PDD-C, <second>] (the derived R69-6 edge).

    The Workspace dialog edits the served `predecessor_ids`. A user who
    unticks <second> sends `predecessor_ids: ["PDD-C"]`; the server answers
    200. The served predecessors afterwards must equal what was sent, or
    the edit was a silent no-op."""

    w = await _world(db_session)
    await act_as(db_session, RoleName.ADMIN)
    async with client_for(db_session) as client:
        first = (await _add(client, w, name="First own")).json()["step"]["step_id"]
        second_resp = (await _add(client, w, name="Second own")).json()
        second = second_resp["step"]["step_id"]
        steps = {s["step_id"]: s for s in second_resp["steps"]["steps"]}
        served_before = steps[first]["predecessor_ids"]
        edit = await client.patch(_url(w, first), json={"predecessor_ids": ["PDD-C"]})
        after = {s["step_id"]: s for s in (await client.get(_url(w))).json()["steps"]}
    if second not in served_before:
        pytest.skip(f"default successors of {second} did not include {first}: {served_before}")
    assert edit.status_code == 200, edit.text
    assert after[first]["predecessor_ids"] == ["PDD-C"], (
        f"PATCH predecessor_ids=['PDD-C'] answered 200 but {first} still reads "
        f"{after[first]['predecessor_ids']} (the edge is stored on {second}.successor_ids)"
    )


# --- p76a on a populated database ---------------------------------------------------------


def _pg(url: str) -> str:
    return url.replace("postgresql+asyncpg://", "postgresql://")


def _q(url: str, sql: str, *args: Any, fetch: str = "val") -> Any:
    import asyncpg  # type: ignore[import-untyped]

    async def go() -> Any:
        conn = await asyncpg.connect(_pg(url))
        try:
            if fetch == "exec":
                return await conn.execute(sql, *args)
            if fetch == "rows":
                return await conn.fetch(sql, *args)
            return await conn.fetchval(sql, *args)
        finally:
            await conn.close()

    return asyncio.run(go())


_CHECKED = (
    "hubs",
    "engineers",
    "projects",
    "workflows",
    "workflow_step_templates",
    "project_workflow_steps",
    "project_leaders",
)


def _columns(url: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for table in _CHECKED:
        rows = _q(
            url,
            "SELECT column_name FROM information_schema.columns WHERE table_name = $1 "
            "ORDER BY ordinal_position",
            table,
            fetch="rows",
        )
        out[table] = [r["column_name"] for r in rows]
    return out


def _digest(url: str, cols: dict[str, list[str]]) -> dict[str, tuple[int, str]]:
    """Row count and md5 over the given (pre-p76a) columns of every table.
    Identifiers come from information_schema, never from user input."""

    out: dict[str, tuple[int, str]] = {}
    for table, names in cols.items():
        proj = ", ".join(f'"{n}"' for n in names)
        n = _q(url, f'SELECT count(*) FROM "{table}"')  # noqa: S608 - fixed identifiers
        md5 = _q(
            url,
            f"SELECT md5(coalesce(string_agg(r::text, '|' ORDER BY r::text), '')) "  # noqa: S608
            f'FROM (SELECT {proj} FROM "{table}") r',
        )
        out[table] = (n, md5)
    return out


def test_p76a_is_additive_on_a_populated_database_and_downgrade_refuses_ps_rows() -> None:
    from testcontainers.postgres import PostgresContainer

    with PostgresContainer("postgres:17", driver="asyncpg") as pg:
        url = pg.get_connection_url()
        r = run_alembic(["upgrade", "p75a_leader_team"], url)
        assert r.returncode == 0, r.stderr

        hub, eng_a, eng_b, proj = (uuid.uuid4() for _ in range(4))
        _q(
            url,
            "INSERT INTO hubs (id, name, lab_region, is_oem) "
            "VALUES ($1, 'R&D-Greece', 'Greece', false)",
            hub,
            fetch="exec",
        )
        for eid, name in ((eng_a, "a"), (eng_b, "b")):
            _q(
                url,
                "INSERT INTO engineers (id, name, hub_id, fte, active, allowed_categories) "
                "VALUES ($1, $2, $3, 1.0, true, '{}')",
                eid,
                name,
                hub,
                fetch="exec",
            )
        _q(
            url,
            "INSERT INTO projects (id, name, hub_id, leader_engineer_id, status, "
            "schedule_stale, frozen, delay_weeks, carry_over) "
            "VALUES ($1, 'Populated', $2, $3, 'In Queue', false, false, 0, false)",
            proj,
            hub,
            eng_a,
            fetch="exec",
        )
        for pos, eid in enumerate((eng_a, eng_b)):  # a stored team of two (P66)
            _q(
                url,
                "INSERT INTO project_leaders (id, project_id, engineer_id, position) "
                "VALUES ($1, $2, $3, $4)",
                uuid.uuid4(),
                proj,
                eid,
                pos,
                fetch="exec",
            )
        _q(
            url,
            "INSERT INTO workflows (id, name) VALUES ('PDD', 'PDD') ON CONFLICT (id) DO NOTHING",
            fetch="exec",
        )
        prev: list[str] = []
        for seq, letter in enumerate("ABC", start=1):
            sid = f"PDD-{letter}"
            _q(
                url,
                "INSERT INTO workflow_step_templates (id, workflow_id, code, name, kind, "
                "sequence_order, predecessor_ids) "
                "VALUES ($1, 'PDD', $2, $3, 'design', $4, $5::jsonb) "
                "ON CONFLICT (id) DO NOTHING",
                sid,
                f"S_{letter}",
                f"Step {letter}",
                seq,
                "[" + ", ".join(f'"{p}"' for p in prev) + "]",
                fetch="exec",
            )
            _q(
                url,
                "INSERT INTO project_workflow_steps (id, project_id, step_template_id, "
                "sequence_order, duration_weeks, plan_weeks, eng_conflict, "
                "chamber_overlap, status, percent_complete) "
                "VALUES ($1, $2, $3, $4, 2, 2, false, false, 'Not Started', 0)",
                uuid.uuid4(),
                proj,
                sid,
                seq,
                fetch="exec",
            )
            prev = [sid]

        cols = _columns(url)
        before = _digest(url, cols)
        assert before["projects"][0] >= 1 and before["project_workflow_steps"][0] >= 3

        r = run_alembic(["upgrade", "p76a_helpers_project_steps"], url)
        assert r.returncode == 0, r.stderr
        assert _digest(url, cols) == before, "p76a upgrade changed pre-existing business rows"
        # New columns are at their defaults on old rows.
        assert (
            _q(
                url,
                "SELECT count(*) FROM workflow_step_templates WHERE project_id IS NOT NULL "
                "OR successor_ids IS NOT NULL OR chamber_ids IS NOT NULL "
                "OR removed_at IS NOT NULL",
            )
            == 0
        )

        # A project-only row makes the downgrade refuse, with nothing changed.
        _q(
            url,
            "INSERT INTO workflow_step_templates (id, workflow_id, code, name, kind, "
            "sequence_order, predecessor_ids, project_id, successor_ids) "
            "VALUES ('PS-1', 'PDD', 'QA_OWN', 'QA own', 'elapsed', 4, '[\"PDD-C\"]'::jsonb, "
            "$1, '[]'::jsonb)",
            proj,
            fetch="exec",
        )
        with_ps = _digest(url, cols)
        r = run_alembic(["downgrade", "p75a_leader_team"], url)
        assert r.returncode != 0
        assert "project-only steps exist" in (r.stderr + r.stdout)
        assert _q(url, "SELECT version_num FROM alembic_version") == "p76a_helpers_project_steps"
        assert _q(url, "SELECT to_regclass('project_step_helpers') IS NOT NULL")
        assert _digest(url, cols) == with_ps

        # Test-only cleanup of the row this test made.
        _q(url, "DELETE FROM workflow_step_templates WHERE id = 'PS-1'", fetch="exec")

        # Security L-2 (P67-69-R01): a helper row also makes the downgrade
        # refuse, so helper business rows are never dropped silently.
        _q(
            url,
            "INSERT INTO project_step_helpers (id, project_id, step_id, engineer_id, "
            "help_days, unit, added_week) VALUES ($1, $2, 'PDD-B', $3, 10, 'weeks', 31)",
            uuid.uuid4(),
            proj,
            eng_b,
            fetch="exec",
        )
        r = run_alembic(["downgrade", "p75a_leader_team"], url)
        assert r.returncode != 0
        assert "step helpers exist" in (r.stderr + r.stdout)
        assert _q(url, "SELECT version_num FROM alembic_version") == "p76a_helpers_project_steps"
        assert _q(url, "SELECT count(*) FROM project_step_helpers") == 1
        _q(url, "DELETE FROM project_step_helpers", fetch="exec")  # test-only cleanup

        r = run_alembic(["downgrade", "p75a_leader_team"], url)
        assert r.returncode == 0, r.stderr
        assert _digest(url, cols) == before
        # P70: p76a is no longer head (p77a follows it).
        r = run_alembic(["upgrade", "p76a_helpers_project_steps"], url)
        assert r.returncode == 0, r.stderr
        assert _q(url, "SELECT version_num FROM alembic_version") == "p76a_helpers_project_steps"
        assert _digest(url, cols) == before


# --- P67-69-R02 re-check probes (R69-6 full sets, R69-9 bridging) ------------------------


async def _two_defaults(client, w) -> tuple[str, str]:
    a = (await _add(client, w, name="First own")).json()["step"]["step_id"]
    b = (await _add(client, w, name="Second own")).json()["step"]["step_id"]
    return a, b


async def _served(client, w) -> dict[str, dict[str, Any]]:
    return {s["step_id"]: s for s in (await client.get(_url(w))).json()["steps"]}


async def test_r02_cycle_and_empty_are_refused_and_change_nothing(db_session, dispatch):
    w = await _world(db_session)
    await act_as(db_session, RoleName.ADMIN)
    async with client_for(db_session) as client:
        a, b = await _two_defaults(client, w)
        before = await _served(client, w)
        assert b in before[a]["predecessor_ids"]
        cyc = await client.patch(_url(w, b), json={"predecessor_ids": ["PDD-C", a]})
        empty = await client.patch(_url(w, a), json={"predecessor_ids": []})
        after = await _served(client, w)
    assert (cyc.status_code, cyc.json()["code"]) == (422, "CYCLE"), cyc.text
    assert (empty.status_code, empty.json()["code"]) == (422, "EMPTY_PREDECESSORS")
    assert after == before


async def test_r02_successor_side_drop_and_remove_bridging(db_session, dispatch):
    w = await _world(db_session)
    await act_as(db_session, RoleName.ADMIN)
    async with client_for(db_session) as client:
        a, b = await _two_defaults(client, w)
        served = await _served(client, w)
        assert a in served[b]["successor_ids"]
        # Successor side: unticking PS-a on PS-b removes the same edge.
        succ = [s for s in served[b]["successor_ids"] if s != a]
        r = await client.patch(_url(w, b), json={"successor_ids": succ})
        mid = await _served(client, w)
        # Re-link, then remove PS-b: PS-a is bridged to PS-b's predecessors.
        relink = await client.patch(_url(w, a), json={"predecessor_ids": ["PDD-C", b]})
        removed = await client.delete(_url(w, b))
        end = await _served(client, w)
    assert r.status_code == 200, r.text
    assert "moves_plan" in r.json()["warnings"]
    assert a not in mid[b]["successor_ids"] and b not in mid[a]["predecessor_ids"]
    assert relink.status_code == 200, relink.text
    assert removed.status_code == 200, removed.text
    assert b not in end
    assert end[a]["predecessor_ids"] == ["PDD-C"]
    assert all(b not in s["predecessor_ids"] + s["successor_ids"] for s in end.values())
