"""P64-T03: migration `p73a_added_steps` (ADR 0073), in its own container
(never the shared test DB, never a dev DB).

- upgrade: the `sequence_order` CHECK is 1..26 (a 15th..26th step fits, 27
  does not); the effort-weight trigger still allows the ADR 0070 revive on
  A–N and refuses it on an added step (O–Z); no business row changed;
- downgrade: the 1..14 CHECK and the p70a trigger body are back (an added
  step's weight can be revived again);
- upgrade again (up / down / up).
"""

from __future__ import annotations

import asyncio
from typing import Any

import asyncpg  # type: ignore[import-untyped]
import pytest
from testcontainers.postgres import PostgresContainer

from tests.conftest import run_alembic

_BEFORE = "p72a_passed_steps"
_P73 = "p73a_added_steps"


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


def _v(url: str, sql: str, *args: Any) -> Any:
    return _run(url, lambda c: c.fetchval(sql, *args))


def _x(url: str, sql: str, *args: Any) -> None:
    _run(url, lambda c: c.execute(sql, *args))


def _check_def(url: str) -> str:
    return str(
        _v(
            url,
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conname = 'ck_workflow_step_templates_sequence_order_range'",
        )
    )


def _fn_def(url: str) -> str:
    return str(
        _v(url, "SELECT pg_get_functiondef('workflow_lead_times_effort_weight'::regproc)")
    )


def _snapshot(url: str) -> Any:
    return _run(
        url,
        lambda c: c.fetch(
            "SELECT id, sequence_order, predecessor_ids::text FROM workflow_step_templates "
            "UNION ALL SELECT workflow_id || '/' || category || '/' || step_id, weeks, "
            "effort_weight_weeks::text FROM workflow_lead_times ORDER BY 1"
        ),
    )


def _add_o(url: str, seq: int) -> None:
    _x(
        url,
        "INSERT INTO workflow_step_templates (id, workflow_id, code, name, kind, "
        "sequence_order, predecessor_ids, created_at, updated_at) VALUES ('PDD-O', 'PDD', "
        "'EXTRA', 'Extra', 'design', $1, '[\"PDD-N\"]'::jsonb, now(), now())",
        seq,
    )
    _x(
        url,
        "INSERT INTO workflow_lead_times (workflow_id, category, step_id, weeks, gap_weeks, "
        "effort_weight_weeks) VALUES ('PDD', 'B', 'PDD-O', 3, 0, 0)",
    )


def _drop_o(url: str) -> None:
    _x(url, "DELETE FROM workflow_lead_times WHERE step_id = 'PDD-O'")
    _x(url, "DELETE FROM workflow_step_templates WHERE id = 'PDD-O'")


def _revive(url: str, step_id: str) -> None:
    _x(
        url,
        "UPDATE workflow_lead_times SET effort_weight_weeks = weeks "
        "WHERE workflow_id = 'PDD' AND category = 'B' AND step_id = $1",
        step_id,
    )


@pytest.fixture(scope="module")
def url() -> Any:
    with PostgresContainer("postgres:17", driver="asyncpg") as pg:
        u = pg.get_connection_url()
        r = run_alembic(["upgrade", _BEFORE], u)
        assert r.returncode == 0, r.stderr
        yield u


def test_up_down_up(url: str) -> None:
    assert "<= 14" in _check_def(url)
    before = _snapshot(url)

    r = run_alembic(["upgrade", _P73], url)
    assert r.returncode == 0, r.stderr
    assert "<= 26" in _check_def(url)
    assert _snapshot(url) == before  # additive: no business row written
    assert "[A-N]" in _fn_def(url)

    # A step at 26 fits; 27 does not.
    _add_o(url, 26)
    with pytest.raises(asyncpg.CheckViolationError):
        _x(url, "UPDATE workflow_step_templates SET sequence_order = 27 WHERE id = 'PDD-O'")
    # The added step's weight 0 is immutable (R64-6) ...
    with pytest.raises(asyncpg.CheckViolationError):
        _revive(url, "PDD-O")
    # ... while the ADR 0070 revive of a seeded step still works (PDD-B is
    # 0 weeks / weight 0 in category B).
    _x(
        url,
        "UPDATE workflow_lead_times SET weeks = 2 "
        "WHERE workflow_id = 'PDD' AND category = 'B' AND step_id = 'PDD-B'",
    )
    _revive(url, "PDD-B")
    assert (
        _v(
            url,
            "SELECT effort_weight_weeks FROM workflow_lead_times "
            "WHERE workflow_id = 'PDD' AND category = 'B' AND step_id = 'PDD-B'",
        )
        == 2
    )

    # Downgrade with a step at position 26 is refused by Postgres (nothing
    # changes); without it, it restores 1..14 and the p70a body.
    r = run_alembic(["downgrade", _BEFORE], url)
    assert r.returncode != 0
    assert "<= 26" in _check_def(url)
    _drop_o(url)
    r = run_alembic(["downgrade", _BEFORE], url)
    assert r.returncode == 0, r.stderr
    assert "<= 14" in _check_def(url)
    assert "[A-N]" not in _fn_def(url)

    r = run_alembic(["upgrade", _P73], url)
    assert r.returncode == 0, r.stderr
    assert "<= 26" in _check_def(url)
    assert "[A-N]" in _fn_def(url)
