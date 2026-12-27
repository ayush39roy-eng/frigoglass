"""P70-T04 (qa-inspector gate): gap tests for ADR 0079 / DOMAIN_RULES R70-7,
R70-9 and I75 that the P70-T02 suite did not pin.

- I75 for a file MOVE and DETACH (PATCH `step_id`): the engine input is
  byte-identical and `schedule_stale` is never set. T02 pinned add / upload /
  remove only; the rule names "adding, moving or removing".
- R70-7 title bounds: exactly 200 characters accepted, and a blank title on a
  URL whose host is longer than 200 characters defaults to the host cut to
  200 (the DB CHECK `char_length(title) BETWEEN 1 AND 200` is never hit, so
  no 500).
- R70-7 read: a removed link is gone from `WorkspaceRead.step_links` and the
  Gantt `link_count`, while the row stays in the table (soft remove).
- R70-9: a file under a removed project-only step can be detached (`null`).
"""

from __future__ import annotations

from sqlalchemy import select

from models.enums import RoleName
from models.workspace import ProjectStepLink
from services.schedule_persistence import build_schedule_input_from_db
from services.step_attachments import attachment_counts
from tests._plan_week import TEST_WEEK
from tests.p12_helpers import act_as, client_for
from tests.test_p70_step_attachments import (  # noqa: F401 - fixtures used by name
    _add_ps_step,
    _cleanup,
    _links,
    _no_side_effects,
    _stale,
    _upload,
    _world,
)


async def test_i75_file_move_and_detach_engine_neutral(db_session) -> None:
    w = await _world(db_session)
    await act_as(db_session, RoleName.ADMIN)
    async with client_for(db_session) as client:
        up = await client.post(f"/projects/{w.project.id}/files", **_upload("PDD-C"))
        assert up.status_code == 201, up.text
        before = await build_schedule_input_from_db(db_session, current_week=TEST_WEEK)
        url = f"/projects/{w.project.id}/files/{up.json()['id']}"
        moved = await client.patch(url, json={"step_id": "PDD-E", "base": {"step_id": "PDD-C"}})
        assert moved.status_code == 200, moved.text
        assert not await _stale(db_session, w.project.id)
        detached = await client.patch(url, json={"step_id": None, "base": {"step_id": "PDD-E"}})
        assert detached.status_code == 200, detached.text
        assert detached.json()["step_id"] is None
    after = await build_schedule_input_from_db(db_session, current_week=TEST_WEEK)
    assert repr(after) == repr(before)
    for pid in (w.project.id, w.other.id, w.far.id):
        assert not await _stale(db_session, pid)


async def test_title_exactly_200_is_accepted(db_session) -> None:
    w = await _world(db_session)
    await act_as(db_session, RoleName.ADMIN)
    async with client_for(db_session) as client:
        r = await client.post(
            _links(w.project.id),
            json={"step_id": "PDD-C", "url": "https://x.example/", "title": "t" * 200},
        )
    assert r.status_code == 201, r.text
    assert r.json()["title"] == "t" * 200


async def test_blank_title_with_a_host_over_200_chars_is_cut_not_500(db_session) -> None:
    w = await _world(db_session)
    host = ("a" * 60 + ".") * 4 + "example"  # 251 characters
    assert len(host) > 200
    await act_as(db_session, RoleName.ADMIN)
    async with client_for(db_session) as client:
        r = await client.post(
            _links(w.project.id), json={"step_id": "PDD-C", "url": f"https://{host}/x"}
        )
    assert r.status_code == 201, r.text
    assert r.json()["title"] == host[:200]


async def test_removed_link_leaves_reads_but_row_stays(db_session) -> None:
    w = await _world(db_session)
    await act_as(db_session, RoleName.ADMIN)
    async with client_for(db_session) as client:
        a = await client.post(
            _links(w.project.id), json={"step_id": "PDD-C", "url": "https://a.example/"}
        )
        b = await client.post(
            _links(w.project.id), json={"step_id": "PDD-C", "url": "https://b.example/"}
        )
        assert a.status_code == b.status_code == 201
        assert (await attachment_counts(db_session, [w.project.id]))[(w.project.id, "PDD-C")] == (
            0,
            2,
        )
        rm = await client.delete(f"{_links(w.project.id)}/{a.json()['id']}")
        assert rm.status_code == 204, rm.text
        ws = (await client.get(f"/projects/{w.project.id}/workspace")).json()
    assert [k["id"] for k in ws["step_links"]] == [b.json()["id"]]
    assert (await attachment_counts(db_session, [w.project.id]))[(w.project.id, "PDD-C")] == (
        0,
        1,
    )
    rows = (
        (
            await db_session.execute(
                select(ProjectStepLink).where(ProjectStepLink.project_id == w.project.id)
            )
        )
        .scalars()
        .all()
    )
    assert len(rows) == 2
    removed = next(x for x in rows if str(x.id) == a.json()["id"])
    assert removed.removed_at is not None and removed.removed_by_user_id is not None


async def test_file_under_removed_step_can_be_detached(db_session) -> None:
    w = await _world(db_session)
    await act_as(db_session, RoleName.ADMIN)
    async with client_for(db_session) as client:
        ps = await _add_ps_step(client, w.project.id)
        up = await client.post(f"/projects/{w.project.id}/files", **_upload(ps))
        assert up.status_code == 201, up.text
        assert (await client.delete(f"/projects/{w.project.id}/steps/{ps}")).status_code == 200
        r = await client.patch(
            f"/projects/{w.project.id}/files/{up.json()['id']}",
            json={"step_id": None, "base": {"step_id": ps}},
        )
    assert r.status_code == 200, r.text
    assert r.json()["step_id"] is None


async def test_activity_lines_for_file_move_detach_and_link_remove(db_session) -> None:
    """R70-6 / R70-10 activity summaries (`services/workspace.event_summary`):
    a file attached to a step, moved to the project level, and a link removed.
    The line names the host, never the URL."""

    w = await _world(db_session)
    await act_as(db_session, RoleName.ADMIN)
    async with client_for(db_session) as client:
        up = await client.post(f"/projects/{w.project.id}/files", **_upload(None, "Spec"))
        url = f"/projects/{w.project.id}/files/{up.json()['id']}"
        assert (await client.patch(url, json={"step_id": "PDD-E"})).status_code == 200
        assert (await client.patch(url, json={"step_id": None})).status_code == 200
        link = await client.post(
            _links(w.project.id),
            json={"step_id": "PDD-C", "url": "https://docs.example.com/x?token=SECRET"},
        )
        rm = await client.delete(f"{_links(w.project.id)}/{link.json()['id']}")
        assert rm.status_code == 204
        ws = (await client.get(f"/projects/{w.project.id}/workspace")).json()
    summaries = [a["summary"] for a in ws["activity"] if a["kind"] == "event"]
    assert "Spec attached to PDD-E" in summaries
    assert "Spec moved to the project level" in summaries
    assert "Link removed from PDD-C (docs.example.com)" in summaries
    assert not any("SECRET" in s for s in summaries)
