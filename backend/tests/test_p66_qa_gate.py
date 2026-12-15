"""P66-T05 gate (qa-inspector): gaps the P66-T03 suite does not pin.

- R66-3: the single-field `leader_engineer_id` write is "a team of exactly
  this engineer", so it now passes R66-2's member checks
  (`LEADER_NOT_IN_CAPACITY_HUB`, `LEADER_CAT_NOT_ALLOWED`) on the PATCH and
  on the register batch (`POST /projects/register-edits`), whose row error
  carries the server's readable message (the register popup / inline cell
  show `RegisterEditError.message`);
- the register batch re-sending a team project's stored main leader keeps
  the team (the round-trip guard);
- registration create refuses an out-of-hub / not-allowed member and writes
  no project;
- the frontend's "team + hub in one PATCH" (registration-drawer.tsx) checks
  the new members against the target hub;
- I14 across p75a: run rows' `leader_segments` survive the upgrade.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import func, select
from testcontainers.postgres import PostgresContainer

import api.routers.engineers as engineers_router
import api.routers.projects as projects_router
from api.db import get_db
from api.main import app
from models.enums import RoleName
from models.project import Project
from tests.auth_helpers import clear_current_principal_override
from tests.conftest import run_alembic
from tests.test_p66_leader_team import (
    _act_as,
    _client,
    _fresh,
    _ids,
    _patch,
    _team_rows,
    _world,
)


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


@pytest.mark.parametrize(
    ("who", "code", "msg"),
    [
        (
            "ravi",
            "LEADER_NOT_IN_CAPACITY_HUB",
            "This engineer is not in the project's capacity hub.",
        ),
        (
            "only_a",
            "LEADER_CAT_NOT_ALLOWED",
            "This engineer is not allowed to lead this project's category.",
        ),
    ],
)
async def test_single_field_leader_write_passes_member_checks(db_session, who, code, msg) -> None:
    w = await _world(db_session)
    await _act_as(db_session, RoleName.ADMIN)
    eng = getattr(w, who)
    eng_id, elena_id, pid = eng.id, w.elena.id, w.project.id
    async with _client(db_session) as client:
        r = await _patch(client, pid, {"leader_engineer_id": str(eng_id)})
        batch = await client.post(
            "/projects/register-edits",
            json={
                "edits": [{"project_id": str(pid), "leader_engineer_id": str(eng_id)}],
            },
        )
    assert r.status_code == 422, r.text
    assert r.json()["code"] == code
    assert batch.status_code == 422, batch.text
    body = batch.json()
    assert body["code"] == "REGISTER_EDITS_INVALID"
    [err] = body["detail"]["errors"] if isinstance(body["detail"], dict) else body["errors"]
    assert err["code"] == code
    # Readable: the server's sentence, no field path.
    assert err["message"] == msg
    assert (await _fresh(db_session, pid)).leader_engineer_id == elena_id


async def test_register_batch_resending_main_leader_keeps_team(db_session) -> None:
    w = await _world(db_session)
    await _act_as(db_session, RoleName.ADMIN)
    async with _client(db_session) as client:
        r = await _patch(client, w.project.id, {"leader_engineer_ids": _ids(w.elena, w.nikos)})
        assert r.status_code == 200, r.text
        batch = await client.post(
            "/projects/register-edits",
            json={
                "edits": [
                    {
                        "project_id": str(w.project.id),
                        "leader_engineer_id": str(w.elena.id),
                        "actual_start_week": 5,
                    }
                ],
                "defer_recalc": True,
            },
        )
    assert batch.status_code == 200, batch.text
    assert await _team_rows(db_session, w.project.id) == [(0, w.elena.id), (1, w.nikos.id)]


@pytest.mark.parametrize(
    ("who", "code"),
    [("ravi", "LEADER_NOT_IN_CAPACITY_HUB"), ("only_a", "LEADER_CAT_NOT_ALLOWED")],
)
async def test_create_refuses_ineligible_member_and_writes_nothing(db_session, who, code) -> None:
    w = await _world(db_session)
    await _act_as(db_session, RoleName.ADMIN)
    before = (await db_session.execute(select(func.count()).select_from(Project))).scalar_one()
    async with _client(db_session) as client:
        r = await client.post(
            "/projects",
            json={
                "name": "Bad team",
                "hub_id": str(w.hub.id),
                "category": "C",
                "leader_engineer_ids": _ids(w.nikos, getattr(w, who)),
            },
        )
    assert r.status_code == 422, r.text
    assert r.json()["code"] == code
    [entry] = r.json()["detail"]
    assert entry["loc"] == ["body", "leader_engineer_ids", 1]
    after = (await db_session.execute(select(func.count()).select_from(Project))).scalar_one()
    assert after == before


async def test_team_and_hub_in_one_patch_checks_the_target_hub(db_session) -> None:
    """registration-drawer.tsx moves `hub_id` into the identity PATCH when the
    team changes, so new members are checked against the new hub."""

    w = await _world(db_session)
    await _act_as(db_session, RoleName.ADMIN)
    ravi_id = str(w.ravi.id)
    async with _client(db_session) as client:
        # A Greece member is refused for an India target hub.
        bad = await _patch(
            client,
            w.project.id,
            {
                "hub_id": str(w.india.id),
                "leader_engineer_ids": _ids(w.ravi, w.nikos),
            },
        )
        # An India-only team for an India target hub is accepted.
        ok = await _patch(
            client,
            w.project.id,
            {
                "hub_id": str(w.india.id),
                "leader_engineer_ids": _ids(w.ravi),
            },
        )
    assert bad.status_code == 422, bad.text
    assert bad.json()["code"] == "LEADER_NOT_IN_CAPACITY_HUB"
    assert bad.json()["detail"][0]["loc"] == ["body", "leader_engineer_ids", 1]
    assert ok.status_code == 200, ok.text
    assert ok.json()["leaders"] == [{"engineer_id": ravi_id, "name": "Ravi"}]


# --- migration p75a: I14 ----------------------------------------------------------------


def test_p75a_keeps_run_row_leader_segments() -> None:
    """I14 / R66-11: stored run rows are never rewritten; a p74a row's
    `leader_segments` / `no_leader` are byte-identical after p75a, and its
    new `leader_team` is NULL."""

    import asyncio
    import json

    import asyncpg  # type: ignore[import-untyped]

    async def go(url: str) -> Any:
        conn = await asyncpg.connect(url.replace("postgresql+asyncpg://", "postgresql://"))
        try:
            return await _seed_run_row(conn)
        finally:
            await conn.close()

    async def read(url: str, row_id: uuid.UUID) -> Any:
        conn = await asyncpg.connect(url.replace("postgresql+asyncpg://", "postgresql://"))
        try:
            row = await conn.fetchrow(
                "SELECT leader_segments::text AS seg, no_leader, "
                "to_jsonb(s) -> 'leader_team' AS leader_team "
                "FROM schedule_run_project_steps s WHERE id = $1",
                row_id,
            )
            return dict(row)
        finally:
            await conn.close()

    with PostgresContainer("postgres:17", driver="asyncpg") as pg:
        url = pg.get_connection_url()
        r = run_alembic(["upgrade", "p74a_project_leaders"], url)
        assert r.returncode == 0, r.stderr
        row_id, segments = asyncio.run(go(url))
        before = asyncio.run(read(url, row_id))
        r = run_alembic(["upgrade", "head"], url)
        assert r.returncode == 0, r.stderr
        after = asyncio.run(read(url, row_id))
        assert after["seg"] == before["seg"]
        assert json.loads(after["seg"]) == segments
        assert after["no_leader"] == before["no_leader"] is True
        assert after["leader_team"] in (None, "null")
        # Down and up again: the run row is still untouched.
        assert run_alembic(["downgrade", "-1"], url).returncode == 0
        assert run_alembic(["upgrade", "head"], url).returncode == 0
        again = asyncio.run(read(url, row_id))
        assert again["seg"] == before["seg"]


async def _seed_run_row(conn: Any) -> tuple[uuid.UUID, list[dict[str, Any]]]:
    """One schedule run + one design run row with ADR 0074 segments, filling
    every NOT NULL column without a default from the live catalog (so the
    test does not hard-code the p74a column list)."""

    hub = uuid.uuid4()
    await conn.execute(
        "INSERT INTO hubs (id, name, lab_region, is_oem) "
        "VALUES ($1, 'R&D-Greece', 'Greece', false)",
        hub,
    )
    a, b = uuid.uuid4(), uuid.uuid4()
    for eid, name in ((a, "a"), (b, "b")):
        await conn.execute(
            "INSERT INTO engineers (id, name, hub_id, fte, active, allowed_categories) "
            "VALUES ($1, $2, $3, 1.0, true, '{}')",
            eid,
            name,
            hub,
        )
    pid = uuid.uuid4()
    await conn.execute(
        "INSERT INTO projects (id, name, hub_id, leader_engineer_id, status, schedule_stale, "
        "frozen, delay_weeks, carry_over) "
        "VALUES ($1, 'p', $2, $3, 'In Queue', false, false, 0, false)",
        pid,
        hub,
        a,
    )
    run_id = await _insert_minimal(conn, "schedule_runs", {})
    template = await conn.fetchval("SELECT id FROM workflow_step_templates LIMIT 1")
    assert template is not None, "p74a seeds the workflow step templates"
    segments = [
        {"engineer_id": str(a), "from_week": 10, "to_week": 11, "fte": 1.0},
        {"engineer_id": str(b), "from_week": 12, "to_week": 13, "fte": 1.0},
    ]
    row_id = await _insert_minimal(
        conn,
        "schedule_run_project_steps",
        {
            "schedule_run_id": run_id,
            "project_id": pid,
            "engineer_id": a,
            "step_template_id": template,
            "leader_segments": segments,
            "no_leader": True,
        },
    )
    return row_id, segments


async def _insert_minimal(conn: Any, table: str, given: dict[str, Any]) -> uuid.UUID:
    import json

    cols = await conn.fetch(
        "SELECT column_name, data_type, udt_name, is_nullable, column_default "
        "FROM information_schema.columns WHERE table_name = $1",
        table,
    )
    values: dict[str, Any] = {"id": uuid.uuid4()}
    for c in cols:
        name = c["column_name"]
        if name in given:
            v = given[name]
            values[name] = json.dumps(v) if c["data_type"] == "jsonb" else v
            continue
        if name in values or c["is_nullable"] == "YES" or c["column_default"] is not None:
            continue
        dt, udt = c["data_type"], c["udt_name"]
        if dt == "uuid":
            values[name] = uuid.uuid4()
        elif dt in ("integer", "smallint", "bigint"):
            values[name] = 1
        elif dt in ("numeric", "double precision", "real"):
            values[name] = 1
        elif dt == "boolean":
            values[name] = False
        elif dt == "jsonb":
            values[name] = "{}"
        elif dt.startswith("timestamp"):
            from datetime import UTC, datetime

            values[name] = datetime.now(UTC)
        elif dt == "USER-DEFINED":
            label = await conn.fetchval(
                "SELECT enumlabel FROM pg_enum e JOIN pg_type t ON t.oid = e.enumtypid "
                "WHERE t.typname = $1 ORDER BY enumsortorder LIMIT 1",
                udt,
            )
            values[name] = label
        elif dt == "ARRAY":
            values[name] = []
        else:
            values[name] = "x"
    # COPY with asyncpg-quoted identifiers: no SQL text is built from strings.
    names = list(values)
    await conn.copy_records_to_table(
        table, records=[tuple(values[n] for n in names)], columns=names
    )
    return values["id"]
