"""P67-69-R02 (qa gate 2026-12-19; DOMAIN_RULES R69-6 / R69-8 / R69-9 as
ruled in MEMORY "[2026-12-18] P68-T02 (workflow-auditor)").

A sent `predecessor_ids` / `successor_ids` of a project-only step is its FULL
R69-6 set, wherever each edge is stored:

- predecessors: an edge stored on another PS step's `successor_ids` that is
  not in the sent list is dropped from that step, in the same transaction,
  after the DAG check, audited, `moves_plan` warned;
- successors (symmetric): an edge stored as another PS step's own
  `predecessor_ids` naming this step is dropped from that step;
- a cycle through the other step is 422 `CYCLE` with nothing written;
- removal (R69-9) still bridges with the removed step's R69-6 predecessors.
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import select

import services.priority_move as priority_move
from api.db import get_db
from api.main import app
from models.audit import AuditLogEntry
from models.enums import RoleName
from models.workflow import WorkflowStepTemplate
from tests.auth_helpers import clear_current_principal_override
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

    class _Task:
        id = "celery-task"

    def _fake_delay(*args, **kwargs):
        calls.append((args, kwargs))
        return _Task()

    monkeypatch.setattr(run_greedy_schedule, "delay", _fake_delay)
    monkeypatch.setattr(priority_move, "publish_progress", lambda *a, **k: None)
    return calls


async def _stored(db, sid: str) -> tuple[list[str], list[str]]:
    t = (
        await db.execute(
            select(WorkflowStepTemplate)
            .where(WorkflowStepTemplate.id == sid)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    return list(t.predecessor_ids or []), list(t.successor_ids or [])


async def _updates(db) -> list[AuditLogEntry]:
    return list(
        (
            await db.execute(
                select(AuditLogEntry)
                .where(AuditLogEntry.action == "project_step.update")
                .order_by(AuditLogEntry.id)
            )
        ).scalars()
    )


async def _served(client, w) -> dict[str, dict[str, Any]]:
    return {s["step_id"]: s for s in (await client.get(_url(w))).json()["steps"]}


async def _two_after_c(client, w) -> tuple[str, str]:
    """PS-a then PS-b, both after PDD-C with the default precedence: PS-b's
    default successors include PS-a (stored on PS-b.successor_ids)."""

    a = (await _add(client, w, name="First own")).json()["step"]["step_id"]
    b = (await _add(client, w, name="Second own")).json()["step"]["step_id"]
    return a, b


async def test_predecessor_edit_drops_edge_stored_on_other_step_and_audits(
    db_session, dispatch
) -> None:
    w = await _world(db_session)
    await act_as(db_session, RoleName.ADMIN)
    async with client_for(db_session) as client:
        a, b = await _two_after_c(client, w)
        before = await _served(client, w)
        assert before[a]["predecessor_ids"] == ["PDD-C", b]
        b_succs_before = (await _stored(db_session, b))[1]
        assert a in b_succs_before
        edit = await client.patch(_url(w, a), json={"predecessor_ids": ["PDD-C"]})
        after = await _served(client, w)
    assert edit.status_code == 200, edit.text
    assert "moves_plan" in edit.json()["warnings"]
    assert edit.json()["step"]["predecessor_ids"] == ["PDD-C"]
    assert after[a]["predecessor_ids"] == ["PDD-C"]
    assert a not in after[b]["successor_ids"]
    assert await _stored(db_session, a) == (["PDD-C"], (await _stored(db_session, a))[1])
    b_preds, b_succs = await _stored(db_session, b)
    assert b_succs == [q for q in b_succs_before if q != a]

    audit = (await _updates(db_session))[-1]
    assert audit.before_state["other_steps"] == {
        b: {"predecessor_ids": b_preds, "successor_ids": b_succs_before}
    }
    assert audit.after_state["other_steps"] == {
        b: {"predecessor_ids": b_preds, "successor_ids": b_succs}
    }
    assert audit.before_state["step"]["predecessor_ids"] == ["PDD-C", b]
    assert audit.after_state["step"]["predecessor_ids"] == ["PDD-C"]


async def test_sent_predecessors_already_on_other_step_are_not_stored_twice(
    db_session, dispatch
) -> None:
    w = await _world(db_session)
    await act_as(db_session, RoleName.ADMIN)
    async with client_for(db_session) as client:
        a, b = await _two_after_c(client, w)
        # Re-send the served full set unchanged: PS-b stays on PS-b's list only.
        edit = await client.patch(_url(w, a), json={"predecessor_ids": ["PDD-C", b]})
        after = await _served(client, w)
    assert edit.status_code == 200, edit.text
    assert after[a]["predecessor_ids"] == ["PDD-C", b]
    assert (await _stored(db_session, a))[0] == ["PDD-C"]
    assert a in (await _stored(db_session, b))[1]
    assert (await _updates(db_session))[-1].after_state["other_steps"] == {}


async def test_successor_edit_drops_edge_stored_as_other_steps_predecessor(
    db_session, dispatch
) -> None:
    w = await _world(db_session)
    await act_as(db_session, RoleName.ADMIN)
    async with client_for(db_session) as client:
        a = (await _add(client, w, name="First own")).json()["step"]["step_id"]
        add_c = await _add(
            client,
            w,
            name="Waits for first",
            insert_after_step_id=a,
            predecessor_ids=[a, "PDD-C"],
            successor_ids=[],
        )
        assert add_c.status_code == 201, add_c.text
        c = add_c.json()["step"]["step_id"]
        before = await _served(client, w)
        # The served successors of PS-a include PS-c (stored on PS-c).
        assert c in before[a]["successor_ids"]
        sent = [q for q in before[a]["successor_ids"] if q != c]
        edit = await client.patch(_url(w, a), json={"successor_ids": sent})
        after = await _served(client, w)
    assert edit.status_code == 200, edit.text
    assert "moves_plan" in edit.json()["warnings"]
    assert after[a]["successor_ids"] == sent
    assert after[c]["predecessor_ids"] == ["PDD-C"]
    assert (await _stored(db_session, c))[0] == ["PDD-C"]
    audit = (await _updates(db_session))[-1]
    assert audit.before_state["other_steps"][c]["predecessor_ids"] == [a, "PDD-C"]
    assert audit.after_state["other_steps"][c]["predecessor_ids"] == ["PDD-C"]


async def test_successor_edit_that_leaves_other_step_without_predecessor_is_refused(
    db_session, dispatch
) -> None:
    w = await _world(db_session)
    await act_as(db_session, RoleName.ADMIN)
    async with client_for(db_session) as client:
        a = (await _add(client, w, name="First own")).json()["step"]["step_id"]
        c = (
            await _add(
                client,
                w,
                name="Waits for first",
                insert_after_step_id=a,
                predecessor_ids=[a],
                successor_ids=[],
            )
        ).json()["step"]["step_id"]
        before = await _served(client, w)
        sent = [q for q in before[a]["successor_ids"] if q != c]
        edit = await client.patch(_url(w, a), json={"successor_ids": sent})
        after = await _served(client, w)
    assert edit.status_code == 422, edit.text
    assert edit.json()["code"] == "EMPTY_PREDECESSORS"
    assert after == before
    assert await _updates(db_session) == []


async def test_cycle_through_the_other_step_is_refused_and_nothing_written(
    db_session, dispatch
) -> None:
    w = await _world(db_session)
    await act_as(db_session, RoleName.ADMIN)
    async with client_for(db_session) as client:
        a, b = await _two_after_c(client, w)  # b -> a (on b.successor_ids)
        c = (
            await _add(
                client,
                w,
                name="After first",
                insert_after_step_id=a,
                predecessor_ids=[a],
                successor_ids=[],
            )
        ).json()["step"]["step_id"]  # a -> c
        before = await _served(client, w)
        stored_before = {s: await _stored(db_session, s) for s in (a, b, c)}
        # c -> b would close c -> b -> a -> c.
        edit = await client.patch(_url(w, b), json={"predecessor_ids": [c]})
        after = await _served(client, w)
    assert edit.status_code == 422, edit.text
    assert edit.json()["code"] == "CYCLE"
    assert after == before
    assert {s: await _stored(db_session, s) for s in (a, b, c)} == stored_before
    assert await _updates(db_session) == []


async def test_remove_bridges_through_edges_stored_on_either_side(db_session, dispatch) -> None:
    """p -> r stored on p.successor_ids; r -> q stored on r.successor_ids.
    Removing r gives q the predecessor p (its R69-6 predecessors), so the
    p-before-q order is kept (R69-9)."""

    w = await _world(db_session)
    await act_as(db_session, RoleName.ADMIN)
    async with client_for(db_session) as client:
        p = (await _add(client, w, name="P own", successor_ids=[])).json()["step"]["step_id"]
        r = (await _add(client, w, name="R own", successor_ids=[])).json()["step"]["step_id"]
        q = (await _add(client, w, name="Q own", successor_ids=[])).json()["step"]["step_id"]
        e1 = await client.patch(_url(w, p), json={"successor_ids": [r]})
        e2 = await client.patch(_url(w, r), json={"successor_ids": [q]})
        assert e1.status_code == 200 and e2.status_code == 200, (e1.text, e2.text)
        mid = await _served(client, w)
        assert mid[r]["predecessor_ids"] == ["PDD-C", p]
        assert mid[q]["predecessor_ids"] == ["PDD-C", r]
        gone = await client.delete(_url(w, r))
        after = await _served(client, w)
    assert gone.status_code == 200, gone.text
    assert r not in after
    assert after[q]["predecessor_ids"] == ["PDD-C", p]
    assert after[p]["successor_ids"] == [q]  # now stored as q's own predecessor


async def test_successor_edit_keeps_other_step_on_edges_a_third_step_stores(
    db_session, dispatch
) -> None:
    """PS-q's only own predecessor is PS-a, but PS-p lists PS-q as a
    successor. Dropping PS-q from PS-a's successors leaves PS-q's R69-6
    predecessors [PS-p], which it now stores as its own (the engine needs a
    non-empty own list)."""

    w = await _world(db_session)
    await act_as(db_session, RoleName.ADMIN)
    async with client_for(db_session) as client:
        a = (await _add(client, w, name="A own", successor_ids=[])).json()["step"]["step_id"]
        q = (
            await _add(
                client,
                w,
                name="Q own",
                insert_after_step_id=a,
                predecessor_ids=[a],
                successor_ids=[],
            )
        ).json()["step"]["step_id"]
        p = (await _add(client, w, name="P own", successor_ids=[q])).json()["step"]["step_id"]
        before = await _served(client, w)
        assert before[q]["predecessor_ids"] == [a, p]
        assert before[a]["successor_ids"] == [q]
        edit = await client.patch(_url(w, a), json={"successor_ids": []})
        after = await _served(client, w)
    assert edit.status_code == 200, edit.text
    assert after[a]["successor_ids"] == []
    assert after[q]["predecessor_ids"] == [p]
    assert (await _stored(db_session, q))[0] == [p]
    assert after[p]["successor_ids"] == [q]
