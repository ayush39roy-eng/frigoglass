"""P63-T03: migration `p72a_passed_steps` (ADR 0072 R63-2 / R63-7;
`docs/API_CONTRACT_P63.md`), in its own container (never the shared test DB,
never a dev DB).

The seeded demo DB is taken down to `p71a_lab_hold_weeks`; one PDD project
is given `external_code` 26-S0596-14 and the 19 Nov shape (PDD-B In
Progress, PDD-K In Progress since W41 at 50 %, a design figure so the R6
re-derivation runs). Then:

- upgrade to p72a: the run-row `passed` column exists, false on every stored
  row; PDD-K is Not Started (percent 0, weeks / override / reason NULL); one
  `project_stage.update` audit row (reason `adr_0072_data_fix`, actor NULL);
  the effort re-derived (trigger `stage_status`); the project stale; no run;
  nothing else changed;
- a second pass writes nothing (the guard no longer matches);
- the guard: PDD-B not In Progress, or K started another week → no-op;
- downgrade drops the column, upgrade again succeeds (up / down / up).
"""

from __future__ import annotations

import asyncio
import importlib
import importlib.util
import json
from pathlib import Path
from typing import Any

import asyncpg  # type: ignore[import-untyped]
import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from testcontainers.postgres import PostgresContainer

from tests.conftest import run_alembic

_BEFORE = "p71a_lab_hold_weeks"
_P72 = "p72a_passed_steps"
_MIGRATION = Path(__file__).resolve().parents[1] / "alembic" / "versions" / "p72a_passed_steps.py"
_CODE = "26-S0596-14"


def _dsn(url: str) -> str:
    return url.replace("postgresql+asyncpg://", "postgresql://")


def _run(url: str, fn: Any) -> Any:
    async def go() -> Any:
        conn = await asyncpg.connect(_dsn(url))
        try:
            return await fn(conn)
        finally:
            await conn.close()

    return asyncio.run(go())


def _q(url: str, sql: str, *args: Any) -> list[Any]:
    return list(_run(url, lambda c: c.fetch(sql, *args)))


def _v(url: str, sql: str, *args: Any) -> Any:
    return _run(url, lambda c: c.fetchval(sql, *args))


def _x(url: str, sql: str, *args: Any) -> None:
    _run(url, lambda c: c.execute(sql, *args))


def _load_migration() -> Any:
    spec = importlib.util.spec_from_file_location("p72a_under_test", _MIGRATION)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _fix_again(url: str) -> Any:
    """One more pass of the data fix in a transaction that is rolled back."""

    module = _load_migration()

    async def go() -> Any:
        engine = create_async_engine(url)
        try:
            async with engine.connect() as conn:
                trans = await conn.begin()
                result = await conn.run_sync(module.run_data_fix)
                await trans.rollback()
                return result
        finally:
            await engine.dispose()

    return asyncio.run(go())


def _set_stage(url: str, pid: Any, step: str, status: str, start: int | None, pct: int) -> None:
    _x(
        url,
        "UPDATE project_workflow_steps SET status = $3::workflow_step_status, "
        "percent_complete = $4, actual_start_week = $5, actual_end_week = $6 "
        "WHERE project_id = $1 AND step_template_id = $2",
        pid, step, status, pct, start, start if status == "Done" else None,
    )  # fmt: skip


def _stages(url: str, pid: Any) -> dict[str, tuple[Any, ...]]:
    return {
        r["step_template_id"]: (
            r["status"],
            r["percent_complete"],
            r["actual_start_week"],
            r["actual_end_week"],
            r["remaining_weeks_override"],
            r["blocked_reason"],
            r["effort_weeks"],
        )  # fmt: skip
        for r in _q(
            url,
            "SELECT step_template_id, status::text AS status, percent_complete, "
            "actual_start_week, actual_end_week, remaining_weeks_override, blocked_reason, "
            "effort_weeks FROM project_workflow_steps WHERE project_id = $1",
            pid,
        )
    }


@pytest.fixture(scope="module")
def monkeypatch_module() -> Any:
    mp = pytest.MonkeyPatch()
    yield mp
    mp.undo()


@pytest.fixture(scope="module")
def world(monkeypatch_module: pytest.MonkeyPatch) -> Any:
    with PostgresContainer("postgres:17", driver="asyncpg") as pg:
        url = pg.get_connection_url()
        r = run_alembic(["upgrade", "head"], url)
        assert r.returncode == 0, r.stderr
        monkeypatch_module.setenv("RPD_DATABASE_URL", url)
        seed = importlib.import_module("seed.seed_demo_data")
        importlib.reload(seed)
        counts = asyncio.run(seed.run(reset_first=False))
        assert counts["projects"] > 100
        r = run_alembic(["downgrade", _BEFORE], url)
        assert r.returncode == 0, r.stderr
        pid = _v(
            url,
            "SELECT p.id FROM projects p JOIN hubs h ON h.id = p.hub_id WHERE NOT h.is_oem "
            "AND p.category = 'B' AND NOT p.frozen "
            "AND p.status::text NOT IN ('Cancelled', 'Commercialized', 'Draft', 'On Hold') "
            "ORDER BY p.id LIMIT 1",
        )
        assert pid is not None
        _x(url, "UPDATE projects SET external_code = NULL WHERE external_code = $1", _CODE)
        _x(
            url,
            "UPDATE projects SET external_code = $2, design_effort_weeks = 4, "
            "lab_effort_weeks = NULL, schedule_stale = false WHERE id = $1",
            pid, _CODE,
        )  # fmt: skip
        _x(
            url,
            "UPDATE project_workflow_steps SET status = 'Not Started', percent_complete = 0, "
            "actual_start_week = NULL, actual_end_week = NULL, effort_weeks = NULL, "
            "excluded = false WHERE project_id = $1",
            pid,
        )
        _set_stage(url, pid, "PDD-A", "Done", 33, 100)
        _set_stage(url, pid, "PDD-B", "In Progress", 47, 0)
        _set_stage(url, pid, "PDD-K", "In Progress", 41, 50)
        yield {"url": url, "pid": pid}


def test_p72a_fix_guard_idempotent_down_up(world: dict[str, Any]) -> None:
    url, pid = world["url"], world["pid"]
    old_audits = [r["id"] for r in _q(url, "SELECT id FROM audit_log_entries")]
    runs_before = int(_v(url, "SELECT count(*) FROM schedule_runs"))
    stages_before = _stages(url, pid)
    other_before = _q(
        url,
        "SELECT id, status::text, percent_complete, actual_start_week, effort_weeks "
        "FROM project_workflow_steps WHERE project_id <> $1 ORDER BY id",
        pid,
    )

    # The guard: PDD-B not In Progress → no-op (rolled back pass, pre-upgrade
    # schema is fine: the fix does not touch run rows).
    _set_stage(url, pid, "PDD-B", "Done", 34, 100)
    assert _fix_again(url).applied is False
    _set_stage(url, pid, "PDD-B", "In Progress", 47, 0)
    # K started another week → no-op.
    _set_stage(url, pid, "PDD-K", "In Progress", 42, 50)
    assert _fix_again(url).applied is False
    _set_stage(url, pid, "PDD-K", "In Progress", 41, 50)

    r = run_alembic(["upgrade", _P72], url)
    assert r.returncode == 0, r.stderr

    # --- schema --------------------------------------------------------------------------
    col = _q(
        url,
        "SELECT is_nullable, column_default FROM information_schema.columns "
        "WHERE table_name = 'schedule_run_project_steps' AND column_name = 'passed'",
    )
    assert len(col) == 1 and col[0]["is_nullable"] == "NO" and "false" in col[0]["column_default"]
    assert int(_v(url, "SELECT count(*) FROM schedule_run_project_steps WHERE passed")) == 0

    # --- the fix ---------------------------------------------------------------------------
    stages = _stages(url, pid)
    assert stages["PDD-K"][:6] == ("Not Started", 0, None, None, None, None)
    for sid, values in stages.items():
        if sid != "PDD-K":
            assert values[:6] == stages_before[sid][:6], sid
    assert _v(url, "SELECT schedule_stale FROM projects WHERE id = $1", pid) is True
    assert int(_v(url, "SELECT count(*) FROM schedule_runs")) == runs_before

    new = _q(
        url,
        "SELECT action, entity_type, entity_id, actor_user_id, hub_id, before_state, "
        "after_state FROM audit_log_entries WHERE NOT (id = ANY($1::uuid[])) ORDER BY action",
        old_audits,
    )
    stage_audits = [a for a in new if a["action"] == "project_stage.update"]
    assert len(stage_audits) == 1
    (audit,) = stage_audits
    k_row_id = _v(url, "SELECT id FROM project_workflow_steps WHERE project_id = $1 "
                       "AND step_template_id = 'PDD-K'", pid)  # fmt: skip
    assert audit["entity_type"] == "ProjectWorkflowStep" and audit["entity_id"] == str(k_row_id)
    assert audit["actor_user_id"] is None
    before, after = json.loads(audit["before_state"]), json.loads(audit["after_state"])
    assert before == {
        "project_id": str(pid), "step_id": "PDD-K", "status": "In Progress",
        "percent_complete": 50, "actual_start_week": 41, "actual_end_week": None,
        "remaining_weeks_override": None, "blocked_reason_length": 0,
    }  # fmt: skip
    assert after == {
        "project_id": str(pid), "step_id": "PDD-K", "status": "Not Started",
        "percent_complete": 0, "actual_start_week": None, "actual_end_week": None,
        "remaining_weeks_override": None, "blocked_reason_length": 0,
        "reason": "adr_0072_data_fix",
    }  # fmt: skip
    # ADR 0041 R3 / R6: the design figure is re-split with K no longer started.
    rederived = [a for a in new if a["action"] == "project.effort_rederived"]
    assert len(rederived) == 1
    assert json.loads(rederived[0]["after_state"])["trigger"] == "stage_status"
    assert {a["action"] for a in new} == {"project_stage.update", "project.effort_rederived"}
    # No other project's stage changed.
    assert (
        _q(
            url,
            "SELECT id, status::text, percent_complete, actual_start_week, effort_weeks "
            "FROM project_workflow_steps WHERE project_id <> $1 ORDER BY id",
            pid,
        )
        == other_before
    )

    # --- idempotent --------------------------------------------------------------------------
    again = _fix_again(url)
    assert again.applied is False and again.rederived is False

    # --- down / up ---------------------------------------------------------------------------
    r = run_alembic(["downgrade", _BEFORE], url)
    assert r.returncode == 0, r.stderr
    assert not _q(
        url,
        "SELECT 1 FROM information_schema.columns "
        "WHERE table_name = 'schedule_run_project_steps' AND column_name = 'passed'",
    )
    assert _stages(url, pid)["PDD-K"][0] == "Not Started"  # the data fix is not reverted
    r = run_alembic(["upgrade", "head"], url)
    assert r.returncode == 0, r.stderr
    assert int(_v(url, "SELECT count(*) FROM audit_log_entries WHERE action = "
                       "'project_stage.update' AND NOT (id = ANY($1::uuid[]))",
                  old_audits)) == 1  # fmt: skip
