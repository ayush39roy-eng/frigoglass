"""P67-T02 (ADR 0076, R67-1 .. R67-7, I72): continuous rank numbers across
the priority bands.

Covered:
- the six served fields (`overall_rank`, `overall_rank_first/_last`,
  `hub_overall_rank`, `hub_overall_rank_first/_last`) on `GET /projects`,
  `GET /projects/{id}`, the Workspace, `GET /dashboard/projects` and the
  Priority board cards; null for an unranked project (R67-5);
- I72: overall 1..N with no gap, and per hub 1..N_hub, in (band order,
  `band_rank`) order; a Hub Planner sees the same numbers (never scoped);
- the boundary: 32 ranked P1 projects -> P1 last is 32, P2 first is 33;
- writes by `to_overall_rank` / `to_hub_overall_rank` on
  `POST /projects/{id}/band-rank[/preview]` (converted to the in-band move;
  the response carries the new overall numbers; the audit logs the number as
  typed); outside the band's range 422 `RANK_OUTSIDE_BAND` naming the range;
  two rank fields 422 `RANK_AND_HUB_RANK`; with an anchor 422
  `ANCHOR_AND_RANK`; unranked 409 `NOT_RANKABLE`;
- the register export's "Hub rank" / "Global rank" columns carry the overall
  numbers;
- no change to any project's scheduling key: reads write nothing, and an
  overall write lands exactly where the equivalent in-band move does, other
  bands untouched (I37b dense).
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, get_type_hints

import pytest
from sqlalchemy import select

import api.routers.projects as projects_router
import services.priority_preview as priority_preview
from api.db import get_db
from api.main import app
from models.audit import AuditLogEntry
from models.enums import (
    EngineerAllowedCategory,
    HubName,
    LabRegion,
    ProjectCategory,
    ProjectPriority,
    ProjectStatus,
    RoleName,
)
from models.project import Project
from services.band_rank import OVERALL_RANK_FIELDS, OverallRanks, band_sizes
from services.project_steps import sync_project_steps
from tests.auth_helpers import clear_current_principal_override
from tests.factories import make_engineer, make_hub, make_project
from tests.test_p36_band_rank_api import _act_as, _assert_i37b, _client, _order
from tests.test_p58_projects_list_round_trip import _export, _rows_by_name, _sheet


@pytest.fixture(autouse=True)
def _cleanup(monkeypatch):
    monkeypatch.setattr(priority_preview, "publish_progress", lambda *a, **k: None)
    projects_router.PRIORITY_PREVIEW_RATE_LIMIT.reset()
    projects_router.PRIORITY_CONFIRM_RATE_LIMIT.reset()
    yield
    projects_router.PRIORITY_PREVIEW_RATE_LIMIT.reset()
    projects_router.PRIORITY_CONFIRM_RATE_LIMIT.reset()
    clear_current_principal_override()
    app.dependency_overrides.pop(get_db, None)


#: band -> names in rank order (hub = the name's first letter after the band
#: tag: "A" = R&D-Greece, "B" = PD-India).
BANDS: dict[ProjectPriority, tuple[str, ...]] = {
    ProjectPriority.P1: ("P1-A1", "P1-B1", "P1-A2"),
    ProjectPriority.P2: ("A1", "B1", "A2", "B2", "A3"),
    ProjectPriority.P3: ("P3-B1",),
    ProjectPriority.Q: ("Q-A1",),
}


def _hub_letter(name: str) -> str:
    return name.split("-")[-1][0]


async def _world(db_session) -> SimpleNamespace:
    """P1: 3, P2: 5, P3: 1, P4: none, Q: 1 ranked; one On Hold P2 (unranked).
    One shared leader so the order moves dates."""

    hub_a = await make_hub(db_session, name=HubName.RD_GREECE, lab_region=LabRegion.GREECE)
    hub_b = await make_hub(db_session, name=HubName.PD_INDIA, lab_region=LabRegion.INDIA)
    leader = await make_engineer(
        db_session, hub_a, name="Shared Leader", allowed_categories=[EngineerAllowedCategory.C]
    )
    hubs = {"A": hub_a, "B": hub_b}

    async def project(name: str, prio: ProjectPriority, hub: Any, **kw: Any) -> Project:
        p = await make_project(
            db_session,
            hub,
            leader=leader,
            name=name,
            category=ProjectCategory.C,
            priority=prio,
            status=kw.pop("status", ProjectStatus.IN_QUEUE),
            schedule_stale=False,
            certification_testing_required=False,
            **kw,
        )
        await sync_project_steps(db_session, p, False)
        return p

    named: dict[str, Project] = {}
    for prio, names in BANDS.items():
        for name in names:
            named[name] = await project(name, prio, hubs[_hub_letter(name)])
    held = await project("Held", ProjectPriority.P2, hub_a, status=ProjectStatus.ON_HOLD)
    await db_session.flush()
    # The unique (priority, band_rank) constraint is deferred: set the order.
    for names in BANDS.values():
        for rank, name in enumerate(names, start=1):
            named[name].band_rank = rank
    await db_session.flush()
    assert held.band_rank is None
    return SimpleNamespace(hub_a=hub_a, hub_b=hub_b, p=named, held=held)


#: name -> (overall, first, last, hub overall, hub first, hub last).
EXPECTED: dict[str, tuple[int | None, ...]] = {
    "P1-A1": (1, 1, 3, 1, 1, 2),
    "P1-B1": (2, 1, 3, 1, 1, 1),
    "P1-A2": (3, 1, 3, 2, 1, 2),
    "A1": (4, 4, 8, 3, 3, 5),
    "B1": (5, 4, 8, 2, 2, 3),
    "A2": (6, 4, 8, 4, 3, 5),
    "B2": (7, 4, 8, 3, 2, 3),
    "A3": (8, 4, 8, 5, 3, 5),
    "P3-B1": (9, 9, 9, 4, 4, 4),
    "Q-A1": (10, 10, 10, 6, 6, 6),
    "Held": (None, None, None, None, None, None),
}


def _six(row: dict[str, Any]) -> tuple[Any, ...]:
    return tuple(row[f] for f in OVERALL_RANK_FIELDS)


async def _keys(db_session) -> dict[str, tuple[Any, Any, Any]]:
    """Every project's stored scheduling inputs that a rank touches."""

    rows = (
        await db_session.execute(
            select(Project.name, Project.priority, Project.band_rank, Project.status)
            .execution_options(populate_existing=True)
        )
    ).all()
    return {name: (prio, rank, status) for name, prio, rank, status in rows}


async def _p2_names(db_session, w: SimpleNamespace) -> list[str]:
    by_id = {str(p.id): name for name, p in w.p.items()}
    return [by_id[pid] for pid in await _order(db_session, "P2")]


async def _move(client, project_id, body: dict[str, Any]) -> tuple[Any, Any]:
    preview = await client.post(f"/projects/{project_id}/band-rank/preview", json=body)
    assert preview.status_code == 200, preview.text
    confirm = await client.post(
        f"/projects/{project_id}/band-rank",
        json={**body, "preview_token": preview.json()["preview_token"] or "x" * 64},
    )
    assert confirm.status_code == 200, confirm.text
    return preview, confirm


def test_overall_field_names_match_the_typed_dict():
    assert tuple(get_type_hints(OverallRanks)) == OVERALL_RANK_FIELDS


# --- served ----------------------------------------------------------------------------------


async def test_overall_numbers_served_everywhere(db_session):
    w = await _world(db_session)
    await _act_as(db_session, RoleName.PORTFOLIO_MANAGER)
    async with _client(db_session) as client:
        listed = (await client.get("/projects")).json()
        register = (await client.get("/dashboard/projects")).json()["rows"]
        board = (await client.get("/priority-board")).json()
        detail = (await client.get(f"/projects/{w.p['A2'].id}")).json()
        workspace = (await client.get(f"/projects/{w.p['P3-B1'].id}/workspace")).json()

    assert {r["name"]: _six(r) for r in listed} == EXPECTED
    assert {r["project_name"]: _six(r) for r in register} == EXPECTED
    cards = {c["name"]: c for col in board["columns"] for c in col["cards"]}
    assert cards  # the board serves the ranked cards
    for name, card in cards.items():
        assert _six(card) == EXPECTED[name], name
    assert _six(detail) == EXPECTED["A2"]
    assert _six(workspace["project"]) == EXPECTED["P3-B1"]


async def test_i72_no_gap_overall_and_per_hub(db_session):
    w = await _world(db_session)
    await _act_as(db_session, RoleName.ADMIN)
    async with _client(db_session) as client:
        listed = (await client.get("/projects")).json()
    order = {p.value: i for i, p in enumerate(ProjectPriority)}
    ranked = sorted(
        (r for r in listed if r["band_rank"] is not None),
        key=lambda r: (order[r["priority"]], r["band_rank"]),
    )
    assert [r["overall_rank"] for r in ranked] == list(range(1, len(ranked) + 1))
    for hub in (w.hub_a, w.hub_b):
        mine = [r for r in ranked if r["hub_id"] == str(hub.id)]
        assert [r["hub_overall_rank"] for r in mine] == list(range(1, len(mine) + 1))
    # The range brackets the number; the first of a band follows the last of
    # the band before it.
    for r in ranked:
        assert r["overall_rank_first"] <= r["overall_rank"] <= r["overall_rank_last"]
        assert r["hub_overall_rank_first"] <= r["hub_overall_rank"] <= r["hub_overall_rank_last"]
        assert r["overall_rank"] == r["band_rank"] + r["overall_rank_first"] - 1
        assert r["hub_overall_rank"] == r["hub_rank"] + r["hub_overall_rank_first"] - 1
    unranked = [r for r in listed if r["band_rank"] is None]
    assert unranked and all(_six(r) == (None,) * 6 for r in unranked)


async def test_hub_planner_sees_the_same_numbers(db_session):
    w = await _world(db_session)
    await _act_as(db_session, RoleName.HUB_PLANNER, hub_ids=[w.hub_b.id])
    async with _client(db_session) as client:
        listed = (await client.get("/projects")).json()
        register = (await client.get("/dashboard/projects")).json()["rows"]
    in_b = {n for n in EXPECTED if n != "Held" and _hub_letter(n) == "B"}
    assert {r["name"]: _six(r) for r in listed} == {n: EXPECTED[n] for n in in_b}
    assert {r["project_name"]: _six(r) for r in register} == {n: EXPECTED[n] for n in in_b}


async def test_boundary_p1_last_32_p2_first_33(db_session):
    hub = await make_hub(db_session, name=HubName.RD_GREECE, lab_region=LabRegion.GREECE)
    p1 = [
        await make_project(db_session, hub, name=f"P1-{i:02d}", priority=ProjectPriority.P1)
        for i in range(1, 33)
    ]
    p2 = [
        await make_project(db_session, hub, name=f"P2-{i:02d}", priority=ProjectPriority.P2)
        for i in range(1, 3)
    ]
    await db_session.flush()
    for rank, p in enumerate(p1, start=1):
        p.band_rank = rank
    for rank, p in enumerate(p2, start=1):
        p.band_rank = rank
    await db_session.flush()

    sizes = await band_sizes(db_session)
    assert sizes.overall(p1[-1].id)["overall_rank"] == 32
    assert sizes.overall(p2[0].id)["overall_rank"] == 33
    await _act_as(db_session, RoleName.ADMIN)
    async with _client(db_session) as client:
        listed = {r["name"]: r for r in (await client.get("/projects")).json()}
    assert _six(listed["P1-32"]) == (32, 1, 32, 32, 1, 32)
    assert _six(listed["P2-01"]) == (33, 33, 34, 33, 33, 34)
    assert _six(listed["P2-02"]) == (34, 33, 34, 34, 33, 34)


# --- writes ----------------------------------------------------------------------------------


async def test_write_by_overall_rank_equals_the_in_band_move(db_session):
    w = await _world(db_session)
    await _act_as(db_session, RoleName.PORTFOLIO_MANAGER)
    before = await _keys(db_session)
    async with _client(db_session) as client:
        preview, confirm = await _move(client, w.p["A3"].id, {"to_overall_rank": 4})
        listed = {r["name"]: r for r in (await client.get("/projects")).json()}

    assert preview.json()["result"] == "preview"
    body = confirm.json()
    assert body["recalc_status"] == "applied"
    assert (body["band_rank"], body["hub_rank"]) == (1, 1)
    assert (body["overall_rank"], body["hub_overall_rank"]) == (4, 3)
    # The same place `to_rank: 1` gives (ADR 0050); only A3 moved.
    assert await _p2_names(db_session, w) == ["A3", "A1", "B1", "A2", "B2"]
    after = await _keys(db_session)
    p2 = set(BANDS[ProjectPriority.P2])
    assert {n: k for n, k in after.items() if n not in p2} == {
        n: k for n, k in before.items() if n not in p2
    }
    assert {n: after[n][0] for n in after} == {n: before[n][0] for n in before}
    await _assert_i37b(db_session)
    assert _six(listed["A3"])[:3] == (4, 4, 8)
    assert listed["A1"]["overall_rank"] == 5

    audit = (
        await db_session.execute(
            select(AuditLogEntry).where(
                AuditLogEntry.action == "project.band_rank_move",
                AuditLogEntry.entity_id == str(w.p["A3"].id),
            )
        )
    ).scalar_one()
    assert audit.after_state["requested_overall_rank"] == 4
    assert audit.after_state["requested_rank"] == 1
    assert audit.after_state["from_rank"] == 5 and audit.after_state["to_rank"] == 1


async def test_write_by_hub_overall_rank(db_session):
    w = await _world(db_session)
    await _act_as(db_session, RoleName.HUB_PLANNER, hub_ids=[w.hub_b.id])
    async with _client(db_session) as client:
        # B2's hub numbers in P2 are 2..3; 2 = the hub's first in P2.
        _, confirm = await _move(client, w.p["B2"].id, {"to_hub_overall_rank": 2})
    body = confirm.json()
    assert (body["band_rank"], body["hub_rank"]) == (2, 1)
    assert (body["overall_rank"], body["hub_overall_rank"]) == (5, 2)
    assert await _p2_names(db_session, w) == ["A1", "B2", "B1", "A2", "A3"]
    await _assert_i37b(db_session)


async def test_current_overall_number_is_unchanged(db_session):
    w = await _world(db_session)
    await _act_as(db_session, RoleName.PORTFOLIO_MANAGER)
    async with _client(db_session) as client:
        same = await client.post(
            f"/projects/{w.p['A2'].id}/band-rank/preview", json={"to_overall_rank": 6}
        )
        same_hub = await client.post(
            f"/projects/{w.p['A2'].id}/band-rank/preview", json={"to_hub_overall_rank": 4}
        )
    assert same.json()["result"] == "unchanged"
    assert same_hub.json()["result"] == "unchanged"


async def test_rank_outside_band_and_other_errors(db_session):
    w = await _world(db_session)
    await _act_as(db_session, RoleName.PORTFOLIO_MANAGER)
    before = await _keys(db_session)
    pid = w.p["A2"].id
    url = f"/projects/{pid}/band-rank/preview"
    async with _client(db_session) as client:
        low = await client.post(url, json={"to_overall_rank": 3})
        high = await client.post(url, json={"to_overall_rank": 9})
        zero = await client.post(url, json={"to_overall_rank": 0})
        hub_low = await client.post(url, json={"to_hub_overall_rank": 2})
        hub_high = await client.post(url, json={"to_hub_overall_rank": 6})
        # The preview bucket holds 6 per user; the rest is a new burst.
        projects_router.PRIORITY_PREVIEW_RATE_LIMIT.reset()
        two = await client.post(url, json={"to_overall_rank": 5, "to_rank": 1})
        two_overall = await client.post(
            url, json={"to_overall_rank": 5, "to_hub_overall_rank": 3}
        )
        with_hub = await client.post(url, json={"to_overall_rank": 5, "hub_rank": 1})
        anchor = await client.post(
            url, json={"to_overall_rank": 5, "before_project_id": str(w.p["A1"].id)}
        )
        as_string = await client.post(url, json={"to_overall_rank": "5"})
        held = await client.post(
            f"/projects/{w.held.id}/band-rank/preview", json={"to_overall_rank": 4}
        )
        confirm_out = await client.post(
            f"/projects/{pid}/band-rank", json={"to_overall_rank": 1, "preview_token": "x" * 64}
        )

    for resp in (low, high, zero, confirm_out):
        assert (resp.status_code, resp.json()["code"]) == (422, "RANK_OUTSIDE_BAND"), resp.text
        assert "P2 ranks are 4–8" in resp.json()["detail"]
    for resp in (hub_low, hub_high):
        assert (resp.status_code, resp.json()["code"]) == (422, "RANK_OUTSIDE_BAND")
        assert "P2 ranks in this hub are 3–5" in resp.json()["detail"]
    for resp in (two, two_overall, with_hub):
        assert (resp.status_code, resp.json()["code"]) == (422, "RANK_AND_HUB_RANK")
    assert (anchor.status_code, anchor.json()["code"]) == (422, "ANCHOR_AND_RANK")
    assert as_string.status_code == 422
    assert (held.status_code, held.json()["code"]) == (409, "NOT_RANKABLE")
    assert await _keys(db_session) == before


# --- export + scheduling key -----------------------------------------------------------------


async def test_register_export_carries_overall_numbers(db_session):
    await _world(db_session)
    await _act_as(db_session, RoleName.ADMIN)
    async with _client(db_session) as client:
        _, ws, headers = _sheet(await _export(client))
    rows = _rows_by_name(ws, headers)
    for name, six in EXPECTED.items():
        assert (rows[name]["Hub rank"], rows[name]["Global rank"]) == (six[3], six[0]), name


async def test_reads_never_change_a_scheduling_key(db_session):
    w = await _world(db_session)
    await _act_as(db_session, RoleName.ADMIN)
    before = await _keys(db_session)
    async with _client(db_session) as client:
        await client.get("/projects")
        await client.get("/dashboard/projects")
        await client.get("/priority-board")
        await client.get(f"/projects/{w.p['A1'].id}")
        await client.get(f"/projects/{w.p['A1'].id}/workspace")
    assert await _keys(db_session) == before
