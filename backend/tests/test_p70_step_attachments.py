"""P70-T02: files and links per project step (ADR 0079, DOMAIN_RULES R70-6 …
R70-10, I75).

- R70-7 URL rules (`validate_link_url`, and through the API): 422 `BAD_URL`
  for every non-http(s) scheme, userinfo, whitespace / control characters,
  no host, too long; title default and trim; `LINK_LIMIT` at 50 live links;
  soft remove (404 when already removed / other project / out of scope).
- R70-8: off-pattern step id -> plain 422 validation; on-pattern but not a
  live step (other workflow, unknown letter, removed or foreign `PS-n`) ->
  422 `STEP_NOT_IN_PROJECT`; a live `PS-n` works.
- R70-6: upload with `step_id`, PATCH attach / detach, `FileRead.step_id`.
- Permissions as files: Editor grant adds a link but cannot remove one,
  Admin grant can; Executive Viewer 403; another hub's planner 404.
- R70-10: audit rows carry host + title length, never the URL; file states
  carry `step_id`.
- I75: engine input byte-identical, `schedule_stale` never set.
- ADR 0079 §10: Gantt `file_count` / `link_count`.
- Migration p77a: additive up/down/up, the downgrade guard.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select

import api.routers.workspace as workspace_router
import services.priority_move as priority_move
import services.run_dispatch as run_dispatch
from api.db import get_db
from api.errors import CodedHTTPException
from api.main import app
from models.audit import AuditLogEntry
from models.enums import HubName, LabRegion, ProjectFileCategory, RoleName
from models.project import Project
from models.project_access import ProjectAccessGrant
from models.workspace import ProjectFile, ProjectStepLink
from services.schedule_persistence import build_schedule_input_from_db
from services.step_attachments import (
    MAX_LINKS_PER_STEP,
    attachment_counts,
    live_step_ids,
    validate_link_url,
)
from tests._plan_week import TEST_WEEK
from tests.auth_helpers import clear_current_principal_override
from tests.conftest import run_alembic
from tests.factories import make_engineer, make_hub, make_schedule_run, make_user
from tests.p12_helpers import act_as, add_outcome, client_for, plan_step, stepped_project
from workers.schedule_tasks import run_greedy_schedule

PDF = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\n%%EOF\n"
SECRET_URL = "https://docs.example.com/share/abc?token=SECRET-TOKEN-123"


@pytest.fixture(autouse=True)
def _cleanup():
    yield
    clear_current_principal_override()
    app.dependency_overrides.pop(get_db, None)


@pytest.fixture(autouse=True)
def _no_side_effects(monkeypatch):
    """No Celery, no Redis, no MinIO (uploads go to a recording fake)."""

    calls: list[Any] = []

    def _fake_delay(*args, **kwargs):
        calls.append((args, kwargs))
        return SimpleNamespace(id=f"celery-task-{len(calls)}")

    monkeypatch.setattr(run_greedy_schedule, "delay", _fake_delay)
    for module in (run_dispatch, priority_move, workspace_router):
        monkeypatch.setattr(module, "publish_progress", lambda *a, **k: None)

    puts: list[str] = []

    class _FakeMinio:
        def put_object(self, bucket, key, *args, **kwargs):
            puts.append(key)

        def remove_object(self, *args, **kwargs):
            return None

    monkeypatch.setattr(workspace_router, "get_minio_client", lambda: _FakeMinio())
    monkeypatch.setattr(workspace_router, "ensure_bucket", lambda *a, **k: None)
    monkeypatch.setattr(
        workspace_router,
        "get_minio_settings",
        lambda: SimpleNamespace(attachments_bucket="rpd-test-attachments"),
    )
    return SimpleNamespace(puts=puts, delays=calls)


async def _world(db) -> SimpleNamespace:
    greece = await make_hub(db, name=HubName.RD_GREECE, lab_region=LabRegion.GREECE)
    india = await make_hub(db, name=HubName.RD_INDIA, lab_region=LabRegion.INDIA)
    lead = await make_engineer(db, greece, name="Lead P70")
    project = await stepped_project(db, greece, name="Attach P70", leader=lead)
    other = await stepped_project(db, greece, name="Other P70", leader=lead)
    far = await stepped_project(db, india, name="India P70")
    await db.flush()
    return SimpleNamespace(
        greece=greece, india=india, lead=lead, project=project, other=other, far=far
    )


def _links(pid) -> str:
    return f"/projects/{pid}/step-links"


async def _audit(db, action: str) -> list[AuditLogEntry]:
    return list(
        (
            await db.execute(
                select(AuditLogEntry)
                .where(AuditLogEntry.action == action)
                .order_by(AuditLogEntry.occurred_at)
            )
        ).scalars()
    )


async def _stale(db, pid) -> bool:
    return (await db.get(Project, pid, populate_existing=True)).schedule_stale


async def _add_ps_step(client, pid, name="Customer review") -> str:
    r = await client.post(
        f"/projects/{pid}/steps",
        json={"name": name, "kind": "elapsed", "insert_after_step_id": "PDD-C"},
    )
    assert r.status_code == 201, r.text
    return r.json()["step"]["step_id"]


def _upload(step_id: str | None = None, name: str = "Evidence") -> dict[str, Any]:
    data = {"display_name": name, "category": "Certification"}
    if step_id is not None:
        data["step_id"] = step_id
    return {"files": {"file": ("evidence.pdf", PDF, "application/octet-stream")}, "data": data}


# --- R70-7 URL rules (pure) -------------------------------------------------------------


@pytest.mark.parametrize(
    "raw,url,host",
    [
        ("https://example.com", "https://example.com", "example.com"),
        (
            "  https://Docs.Example.com/a?b=c#d  ",
            "https://Docs.Example.com/a?b=c#d",
            "docs.example.com",
        ),
        ("HTTP://EXAMPLE.COM:8080/x", "HTTP://EXAMPLE.COM:8080/x", "example.com"),
        ("https://[2001:db8::1]/p", "https://[2001:db8::1]/p", "2001:db8::1"),
        (
            "https://sharepoint.example.com/sites/R%26D/Shared%20Documents",
            "https://sharepoint.example.com/sites/R%26D/Shared%20Documents",
            "sharepoint.example.com",
        ),
    ],
)
def test_valid_urls(raw: str, url: str, host: str) -> None:
    assert validate_link_url(raw) == (url, host)


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "javascript:alert(1)",
        "JavaScript:alert(document.cookie)",
        " javascript://example.com/%0aalert(1)",
        "data:text/html;base64,PHNjcmlwdD5hbGVydCgxKTwvc2NyaXB0Pg==",
        "vbscript:msgbox(1)",
        "file:///etc/passwd",
        "ftp://example.com/x",
        "mailto:a@example.com",
        "//example.com/no-scheme",
        "example.com",
        "https://user:pass@example.com/",
        "https://user@example.com/",
        "https://example.com@evil.example/",
        "https://exa mple.com/",
        "https://example.com/a b",
        "https://example.com/\x00",
        "https://example.com/\ttab",
        "https://example.com/\nnewline",
        "https://example.com/\x7f",
        "https://example.com/\u202egnp.exe",
        "https://example.com/\u200b",
        "http://",
        "https://",
        "https:///path-only",
        "http:example.com",
        "https:\\\\example.com\\x",
        "https://example.com:99999/",
        "https://[::1/",
        "https://example.com/" + "a" * 2048,
    ],
)
def test_bad_urls(raw: str) -> None:
    with pytest.raises(CodedHTTPException) as exc:
        validate_link_url(raw)
    assert exc.value.status_code == 422 and exc.value.code == "BAD_URL"


def test_url_at_the_length_limit_is_accepted() -> None:
    raw = "https://example.com/" + "a" * (2048 - len("https://example.com/"))
    assert len(raw) == 2048
    assert validate_link_url(raw)[0] == raw


# --- links via the API -------------------------------------------------------------------


async def test_add_link_shape_audit_and_workspace(db_session) -> None:
    w = await _world(db_session)
    me = await act_as(db_session, RoleName.ADMIN)
    async with client_for(db_session) as client:
        r = await client.post(
            _links(w.project.id), json={"step_id": "PDD-C", "url": SECRET_URL, "title": "  Spec "}
        )
        assert r.status_code == 201, r.text
        body = r.json()
        assert set(body) == {"id", "step_id", "url", "title", "created_by_name", "created_at"}
        assert body["step_id"] == "PDD-C"
        assert body["url"] == SECRET_URL
        assert body["title"] == "Spec"
        assert body["created_by_name"] == me.full_name

        # Title defaults to the host.
        r2 = await client.post(
            _links(w.project.id), json={"step_id": "PDD-A", "url": "https://Wiki.Example.org/x"}
        )
        assert r2.status_code == 201, r2.text
        assert r2.json()["title"] == "wiki.example.org"
        r3 = await client.post(
            _links(w.project.id),
            json={"step_id": "PDD-A", "url": "https://a.example/", "title": "   "},
        )
        assert r3.json()["title"] == "a.example"

        ws = (await client.get(f"/projects/{w.project.id}/workspace")).json()
    links = ws["step_links"]
    # Step order (created_at ties inside one test transaction).
    assert [k["step_id"] for k in links] == ["PDD-A", "PDD-A", "PDD-C"]
    assert {k["id"] for k in links[:2]} == {r2.json()["id"], r3.json()["id"]}
    assert links[2] == body

    # occurred_at ties inside one test transaction: pick the row by entity.
    adds = await _audit(db_session, "project_step_link.add")
    assert len(adds) == 3
    [entry] = [e for e in adds if e.entity_id == body["id"]]
    assert entry.entity_type == "ProjectStepLink" and entry.entity_id == body["id"]
    assert entry.hub_id == w.greece.id
    assert entry.before_state is None
    assert entry.after_state == {
        "project_id": str(w.project.id),
        "step_id": "PDD-C",
        "host": "docs.example.com",
        "title_length": 4,
    }
    assert "SECRET-TOKEN" not in str(entry.after_state)
    assert "/share/" not in str(entry.after_state)
    # Activity line names the host, not the URL.
    summaries = [a["summary"] for a in ws["activity"] if a["kind"] == "event"]
    assert "Link added to PDD-C (docs.example.com)" in summaries
    assert not await _stale(db_session, w.project.id)


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "data:text/html,<script>alert(1)</script>",
        "https://user:pass@example.com/",
        "https://example.com/\x01",
        "https://",
        "https://example.com/" + "a" * 2100,
    ],
)
async def test_bad_url_via_api_writes_nothing(db_session, url) -> None:
    w = await _world(db_session)
    await act_as(db_session, RoleName.ADMIN)
    async with client_for(db_session) as client:
        r = await client.post(_links(w.project.id), json={"step_id": "PDD-C", "url": url})
    assert r.status_code == 422, r.text
    assert r.json()["code"] == "BAD_URL"
    assert (await db_session.execute(select(ProjectStepLink))).first() is None
    assert await _audit(db_session, "project_step_link.add") == []


@pytest.mark.parametrize(
    "body",
    [
        {"step_id": "PDD-C", "url": "https://x.example", "extra": 1},
        {"step_id": "PDD-C"},
        {"step_id": "PDD-C", "url": 5},
        {"step_id": "PDD-C", "url": "https://x.example", "title": "t" * 201},
        {"step_id": "PDD-C", "url": "https://x.example", "title": "bad\x00title"},
        {"step_id": "pdd-c", "url": "https://x.example"},
        {"step_id": "PS-0", "url": "https://x.example"},
        {"step_id": "PS-12345678", "url": "https://x.example"},
        {"step_id": "PDD-AA", "url": "https://x.example"},
        {"step_id": "", "url": "https://x.example"},
    ],
)
async def test_strict_request_model(db_session, body) -> None:
    w = await _world(db_session)
    await act_as(db_session, RoleName.ADMIN)
    async with client_for(db_session) as client:
        r = await client.post(_links(w.project.id), json=body)
    assert r.status_code == 422, r.text
    assert r.json().get("code") not in ("STEP_NOT_IN_PROJECT", "BAD_URL")


@pytest.mark.parametrize("step_id", ["OEM-C", "PDD-Z", "PS-999"])
async def test_step_not_in_project(db_session, step_id) -> None:
    w = await _world(db_session)
    await act_as(db_session, RoleName.ADMIN)
    async with client_for(db_session) as client:
        r = await client.post(
            _links(w.project.id), json={"step_id": step_id, "url": "https://x.example"}
        )
    assert r.status_code == 422, r.text
    assert r.json()["code"] == "STEP_NOT_IN_PROJECT"


async def test_project_only_steps_live_removed_and_foreign(db_session, _no_side_effects) -> None:
    w = await _world(db_session)
    await act_as(db_session, RoleName.ADMIN)
    async with client_for(db_session) as client:
        ps = await _add_ps_step(client, w.project.id)
        foreign = await _add_ps_step(client, w.other.id, name="Other's step")
        assert ps in await live_step_ids(db_session, w.project)
        ok = await client.post(
            _links(w.project.id), json={"step_id": ps, "url": "https://x.example"}
        )
        assert ok.status_code == 201, ok.text
        up = await client.post(f"/projects/{w.project.id}/files", **_upload(ps))
        assert up.status_code == 201, up.text
        assert up.json()["step_id"] == ps

        # Another project's PS step is not this project's.
        r = await client.post(
            _links(w.project.id), json={"step_id": foreign, "url": "https://x.example"}
        )
        assert r.json()["code"] == "STEP_NOT_IN_PROJECT"

        # Removing the PS step writes nothing to its attachments (R70-9) ...
        assert (await client.delete(f"/projects/{w.project.id}/steps/{ps}")).status_code == 200
        ws = (await client.get(f"/projects/{w.project.id}/workspace")).json()
        assert [k["step_id"] for k in ws["step_links"]] == [ps]
        assert [f["step_id"] for f in ws["files"]] == [ps]
        # ... and the removed id is no longer writable.
        r = await client.post(
            _links(w.project.id), json={"step_id": ps, "url": "https://y.example"}
        )
        assert r.status_code == 422 and r.json()["code"] == "STEP_NOT_IN_PROJECT"
        fid = up.json()["id"]
        r = await client.patch(
            f"/projects/{w.project.id}/files/{fid}", json={"step_id": ps, "category": "Other"}
        )
        # Re-sending the stored (removed) step unchanged is not a write.
        assert r.status_code == 200, r.text
        assert r.json()["step_id"] == ps
        # Moving it to a live step works; the link can still be removed.
        r = await client.patch(f"/projects/{w.project.id}/files/{fid}", json={"step_id": "PDD-B"})
        assert r.status_code == 200 and r.json()["step_id"] == "PDD-B"
        r = await client.delete(f"{_links(w.project.id)}/{ok.json()['id']}")
        assert r.status_code == 204


async def test_link_limit(db_session) -> None:
    w = await _world(db_session)
    me = await act_as(db_session, RoleName.ADMIN)
    db_session.add_all(
        ProjectStepLink(
            project_id=w.project.id,
            step_id="PDD-C",
            url=f"https://x.example/{i}",
            title="x",
            created_by_user_id=me.id,
        )
        for i in range(MAX_LINKS_PER_STEP - 1)
    )
    # A removed link does not count; another step and another project do not either.
    db_session.add(
        ProjectStepLink(
            project_id=w.project.id,
            step_id="PDD-C",
            url="https://x.example/r",
            title="x",
            created_by_user_id=me.id,
            removed_at=datetime.now(UTC),
            removed_by_user_id=me.id,
        )
    )
    await db_session.flush()
    async with client_for(db_session) as client:
        r = await client.post(_links(w.project.id), json={"step_id": "PDD-C", "url": "https://a.b"})
        assert r.status_code == 201, r.text  # the 50th
        r = await client.post(_links(w.project.id), json={"step_id": "PDD-C", "url": "https://a.b"})
        assert r.status_code == 422 and r.json()["code"] == "LINK_LIMIT"
        r = await client.post(_links(w.project.id), json={"step_id": "PDD-D", "url": "https://a.b"})
        assert r.status_code == 201
        r = await client.post(_links(w.other.id), json={"step_id": "PDD-C", "url": "https://a.b"})
        assert r.status_code == 201


async def test_remove_link_soft_and_404s(db_session) -> None:
    w = await _world(db_session)
    me = await act_as(db_session, RoleName.ADMIN)
    async with client_for(db_session) as client:
        r = await client.post(_links(w.project.id), json={"step_id": "PDD-C", "url": SECRET_URL})
        lid = r.json()["id"]
        # Through another project's path: 404, nothing changed.
        assert (await client.delete(f"{_links(w.other.id)}/{lid}")).status_code == 404
        assert (await client.delete(f"{_links(w.project.id)}/{uuid.uuid4()}")).status_code == 404
        assert (await client.delete(f"{_links(w.project.id)}/{lid}")).status_code == 204
        assert (await client.delete(f"{_links(w.project.id)}/{lid}")).status_code == 404
        ws = (await client.get(f"/projects/{w.project.id}/workspace")).json()
    assert ws["step_links"] == []
    row = await db_session.get(ProjectStepLink, uuid.UUID(lid), populate_existing=True)
    assert row is not None and row.removed_at is not None and row.removed_by_user_id == me.id
    [entry] = await _audit(db_session, "project_step_link.remove")
    state = {
        "project_id": str(w.project.id),
        "step_id": "PDD-C",
        "host": "docs.example.com",
        "title_length": len("docs.example.com"),
    }
    assert entry.before_state == {**state, "removed": False}
    assert entry.after_state == {**state, "removed": True}
    assert "SECRET" not in str(entry.before_state) + str(entry.after_state)
    assert not await _stale(db_session, w.project.id)


# --- permissions and hub scope -----------------------------------------------------------


async def test_other_hub_planner_gets_404(db_session) -> None:
    w = await _world(db_session)
    me = await make_user(db_session, RoleName.SUPER_ADMIN, hub_scope_all=True)
    link = ProjectStepLink(
        project_id=w.far.id,
        step_id="PDD-C",
        url="https://x.example",
        title="x",
        created_by_user_id=me.id,
    )
    db_session.add(link)
    await db_session.flush()
    await act_as(db_session, RoleName.HUB_PLANNER, hub_ids=[w.greece.id])
    async with client_for(db_session) as client:
        r = await client.post(_links(w.far.id), json={"step_id": "PDD-C", "url": "https://x.y"})
        assert r.status_code == 404
        assert (await client.delete(f"{_links(w.far.id)}/{link.id}")).status_code == 404
        # The same link through the planner's own-hub project: 404 too.
        assert (await client.delete(f"{_links(w.project.id)}/{link.id}")).status_code == 404
        r = await client.patch(f"/projects/{w.far.id}/files/{uuid.uuid4()}", json={"step_id": None})
        assert r.status_code == 404
        # In-hub works.
        r = await client.post(_links(w.project.id), json={"step_id": "PDD-C", "url": "https://x.y"})
        assert r.status_code == 201
    assert (
        await db_session.get(ProjectStepLink, link.id, populate_existing=True)
    ).removed_at is None


@pytest.mark.parametrize("role", [RoleName.EXECUTIVE_VIEWER, RoleName.AUDITOR])
async def test_readers_cannot_write_but_see_links(db_session, role) -> None:
    w = await _world(db_session)
    me = await make_user(db_session, RoleName.SUPER_ADMIN, hub_scope_all=True)
    link = ProjectStepLink(
        project_id=w.project.id,
        step_id="PDD-C",
        url="https://x.example",
        title="x",
        created_by_user_id=me.id,
    )
    db_session.add(link)
    await db_session.flush()
    await act_as(db_session, role)
    async with client_for(db_session) as client:
        ws = await client.get(f"/projects/{w.project.id}/workspace")
        r = await client.post(_links(w.project.id), json={"step_id": "PDD-C", "url": "https://x.y"})
        d = await client.delete(f"{_links(w.project.id)}/{link.id}")
    if ws.status_code == 200:
        assert [k["id"] for k in ws.json()["step_links"]] == [str(link.id)]
    assert r.status_code in (403, 404) and d.status_code in (403, 404)
    if role is RoleName.EXECUTIVE_VIEWER:
        assert ws.status_code == 200 and r.status_code == 403 and d.status_code == 403


@pytest.mark.parametrize("grant_role", ["viewer", "editor", "admin"])
async def test_grant_levels(db_session, grant_role) -> None:
    w = await _world(db_session)
    granter = await make_user(db_session, RoleName.SUPER_ADMIN, hub_scope_all=True)
    seed = ProjectStepLink(
        project_id=w.far.id,
        step_id="PDD-C",
        url="https://x.example",
        title="x",
        created_by_user_id=granter.id,
    )
    f = ProjectFile(
        project_id=w.far.id,
        display_name="Doc",
        category=ProjectFileCategory.OTHER,
        uploaded_by_user_id=granter.id,
        size_bytes=1,
        content_type="application/pdf",
        version=1,
        minio_object_key=f"k/{uuid.uuid4().hex}",
    )
    db_session.add_all([seed, f])
    planner = await act_as(db_session, RoleName.HUB_PLANNER, hub_ids=[w.greece.id])
    db_session.add(
        ProjectAccessGrant(
            project_id=w.far.id,
            user_id=planner.id,
            project_role=grant_role,
            granted_by_user_id=granter.id,
        )
    )
    await db_session.flush()
    async with client_for(db_session) as client:
        add = await client.post(_links(w.far.id), json={"step_id": "PDD-C", "url": "https://x.y"})
        up = await client.post(f"/projects/{w.far.id}/files", **_upload("PDD-B"))
        mv = await client.patch(f"/projects/{w.far.id}/files/{f.id}", json={"step_id": "PDD-D"})
        rm = await client.delete(f"{_links(w.far.id)}/{seed.id}")
    expected_add = 201 if grant_role in ("editor", "admin") else 403
    expected_admin = {"admin": (200, 204)}.get(grant_role, (403, 403))
    assert add.status_code == expected_add, add.text
    assert up.status_code == expected_add, up.text
    assert (mv.status_code, rm.status_code) == expected_admin


# --- files per step ------------------------------------------------------------------------


async def test_upload_and_patch_step(db_session, _no_side_effects) -> None:
    w = await _world(db_session)
    await act_as(db_session, RoleName.ADMIN)
    async with client_for(db_session) as client:
        plain = await client.post(f"/projects/{w.project.id}/files", **_upload(None, "Plain"))
        assert plain.status_code == 201 and plain.json()["step_id"] is None
        up = await client.post(f"/projects/{w.project.id}/files", **_upload("PDD-C"))
        assert up.status_code == 201, up.text
        assert up.json()["step_id"] == "PDD-C"
        puts_before = len(_no_side_effects.puts)

        bad = await client.post(f"/projects/{w.project.id}/files", **_upload("OEM-C", "X"))
        assert bad.status_code == 422 and bad.json()["code"] == "STEP_NOT_IN_PROJECT"
        off = await client.post(f"/projects/{w.project.id}/files", **_upload("nope", "Y"))
        assert off.status_code == 422 and off.json().get("code") != "STEP_NOT_IN_PROJECT"
        assert len(_no_side_effects.puts) == puts_before  # nothing stored

        fid = up.json()["id"]
        url = f"/projects/{w.project.id}/files/{fid}"
        r = await client.patch(url, json={"step_id": "PDD-Z"})
        assert r.status_code == 422 and r.json()["code"] == "STEP_NOT_IN_PROJECT"
        r = await client.patch(url, json={"step_id": "PDD-E"})
        assert r.status_code == 200 and r.json()["step_id"] == "PDD-E"
        r = await client.patch(url, json={"step_id": None})
        assert r.status_code == 200 and r.json()["step_id"] is None
        r = await client.patch(url, json={"step_id": "bad id"})
        assert r.status_code == 422

        listed = (await client.get(f"/projects/{w.project.id}/files")).json()
        assert {x["display_name"]: x["step_id"] for x in listed} == {
            "Plain": None,
            "Evidence": None,
        }

    [upload_row] = [
        e
        for e in await _audit(db_session, "project_file.upload")
        if e.after_state["display_name"] == "Evidence"
    ]
    assert upload_row.after_state["step_id"] == "PDD-C"
    updates = await _audit(db_session, "project_file.update")
    assert {(e.before_state["step_id"], e.after_state["step_id"]) for e in updates} == {
        ("PDD-C", "PDD-E"),
        ("PDD-E", None),
    }
    assert not await _stale(db_session, w.project.id)


async def test_patch_step_base_conflict(db_session) -> None:
    """ADR 0059: a stale `base.step_id` is a 409 once someone else moved it."""

    w = await _world(db_session)
    await act_as(db_session, RoleName.ADMIN)
    async with client_for(db_session) as client:
        up = await client.post(f"/projects/{w.project.id}/files", **_upload("PDD-C"))
        url = f"/projects/{w.project.id}/files/{up.json()['id']}"
        await act_as(db_session, RoleName.ADMIN)  # another user moves it
        assert (await client.patch(url, json={"step_id": "PDD-D"})).status_code == 200
        await act_as(db_session, RoleName.ADMIN)
        r = await client.patch(url, json={"step_id": "PDD-E", "base": {"step_id": "PDD-C"}})
    assert r.status_code == 409, r.text


# --- I75 and the Gantt count ---------------------------------------------------------------


async def test_i75_engine_input_unchanged(db_session) -> None:
    w = await _world(db_session)
    before = await build_schedule_input_from_db(db_session, current_week=TEST_WEEK)
    await act_as(db_session, RoleName.ADMIN)
    async with client_for(db_session) as client:
        r = await client.post(_links(w.project.id), json={"step_id": "PDD-C", "url": SECRET_URL})
        await client.post(f"/projects/{w.project.id}/files", **_upload("PDD-C"))
        await client.delete(f"{_links(w.project.id)}/{r.json()['id']}")
    after = await build_schedule_input_from_db(db_session, current_week=TEST_WEEK)
    assert repr(after) == repr(before)
    for pid in (w.project.id, w.other.id, w.far.id):
        assert not await _stale(db_session, pid)


async def test_gantt_counts(db_session) -> None:
    w = await _world(db_session)
    run = await make_schedule_run(db_session, is_active=True)
    for p in (w.project, w.other):
        await plan_step(db_session, run, p, "PDD-A", 31, 33, engineer=w.lead)
        await plan_step(db_session, run, p, "PDD-C", 34, 36, engineer=w.lead)
        await add_outcome(db_session, run, p)
    await act_as(db_session, RoleName.ADMIN)
    async with client_for(db_session) as client:
        for _ in range(2):
            await client.post(_links(w.project.id), json={"step_id": "PDD-C", "url": "https://a.b"})
        gone = await client.post(
            _links(w.project.id), json={"step_id": "PDD-C", "url": "https://c.d"}
        )
        await client.delete(f"{_links(w.project.id)}/{gone.json()['id']}")
        await client.post(f"/projects/{w.project.id}/files", **_upload("PDD-C"))
        await client.post(f"/projects/{w.project.id}/files", **_upload("PDD-C"))  # v2
        await client.post(f"/projects/{w.project.id}/files", **_upload("PDD-B", "Unplaced"))
        resp = await client.get(
            "/gantt", params={"project_id": str(w.project.id), "include_unplaced": "true"}
        )
    assert resp.status_code == 200, resp.text
    (row,) = resp.json()["rows"]
    steps = {s["step_id"]: s for s in row["steps"]}
    # P70-R01: v1 + v2 of one display name is ONE file, as on the card.
    assert (steps["PDD-C"]["file_count"], steps["PDD-C"]["link_count"]) == (1, 2)
    assert (steps["PDD-A"]["file_count"], steps["PDD-A"]["link_count"]) == (0, 0)
    # An unplaced live row is counted too.
    assert (steps["PDD-B"]["file_count"], steps["PDD-B"]["link_count"]) == (1, 0)
    counts = await attachment_counts(db_session, [w.project.id, w.other.id])
    assert counts == {(w.project.id, "PDD-C"): (1, 2), (w.project.id, "PDD-B"): (1, 0)}
    assert await attachment_counts(db_session, []) == {}


async def test_gantt_counts_moved_file_counts_at_newest_step_only(db_session) -> None:
    """P70-R01: Move PATCHes only the newest version; older versions keep the
    old step but no longer count there (card: the group sits at PDD-E)."""

    w = await _world(db_session)
    run = await make_schedule_run(db_session, is_active=True)
    await plan_step(db_session, run, w.project, "PDD-C", 34, 36, engineer=w.lead)
    await plan_step(db_session, run, w.project, "PDD-E", 37, 39, engineer=w.lead)
    await add_outcome(db_session, run, w.project)
    await act_as(db_session, RoleName.ADMIN)
    async with client_for(db_session) as client:
        await client.post(f"/projects/{w.project.id}/files", **_upload("PDD-C"))
        v2 = await client.post(f"/projects/{w.project.id}/files", **_upload("PDD-C"))
        assert v2.status_code == 201, v2.text
        mv = await client.patch(
            f"/projects/{w.project.id}/files/{v2.json()['id']}",
            json={"step_id": "PDD-E", "base": {"step_id": "PDD-C"}},
        )
        assert mv.status_code == 200, mv.text
        resp = await client.get("/gantt", params={"project_id": str(w.project.id)})
    assert resp.status_code == 200, resp.text
    (row,) = resp.json()["rows"]
    steps = {s["step_id"]: s for s in row["steps"]}
    assert steps["PDD-C"]["file_count"] == 0
    assert steps["PDD-E"]["file_count"] == 1
    assert await attachment_counts(db_session, [w.project.id]) == {(w.project.id, "PDD-E"): (1, 0)}


async def test_gantt_counts_stepless_newest_version_counts_nowhere(db_session) -> None:
    """P70-R01: a new version uploaded from the Files panel (no step) takes the
    file off the step, as the card does; the older version's step is ignored."""

    w = await _world(db_session)
    run = await make_schedule_run(db_session, is_active=True)
    await plan_step(db_session, run, w.project, "PDD-C", 34, 36, engineer=w.lead)
    await add_outcome(db_session, run, w.project)
    await act_as(db_session, RoleName.ADMIN)
    async with client_for(db_session) as client:
        await client.post(f"/projects/{w.project.id}/files", **_upload("PDD-C"))
        v2 = await client.post(f"/projects/{w.project.id}/files", **_upload())
        assert v2.status_code == 201 and v2.json()["step_id"] is None, v2.text
        resp = await client.get("/gantt", params={"project_id": str(w.project.id)})
    assert resp.status_code == 200, resp.text
    (row,) = resp.json()["rows"]
    steps = {s["step_id"]: s for s in row["steps"]}
    assert steps["PDD-C"]["file_count"] == 0
    assert await attachment_counts(db_session, [w.project.id]) == {}


# --- migration p77a ------------------------------------------------------------------------


def _q(url: str, sql: str, *args: Any, fetch: str = "val") -> Any:
    import asyncpg

    async def _run() -> Any:
        conn = await asyncpg.connect(url.replace("postgresql+asyncpg", "postgresql"))
        try:
            if fetch == "exec":
                return await conn.execute(sql, *args)
            return await conn.fetchval(sql, *args)
        finally:
            await conn.close()

    return asyncio.run(_run())


def test_p77a_up_down_up_and_downgrade_guard() -> None:
    from testcontainers.postgres import PostgresContainer

    has_col = (
        "SELECT count(*) FROM information_schema.columns "
        "WHERE table_name = 'project_files' AND column_name = 'step_id'"
    )
    with PostgresContainer("postgres:17", driver="asyncpg") as pg:
        url = pg.get_connection_url()
        r = run_alembic(["upgrade", "p76a_helpers_project_steps"], url)
        assert r.returncode == 0, r.stderr
        hub, user, proj = (uuid.uuid4() for _ in range(3))
        _q(
            url,
            "INSERT INTO hubs (id, name, lab_region, is_oem) "
            "VALUES ($1, 'R&D-Greece', 'Greece', false)",
            hub,
            fetch="exec",
        )
        _q(
            url,
            "INSERT INTO users (id, email, full_name, is_active, hub_scope_all) "
            "VALUES ($1, 'p77a@example.com', 'P77a', true, true)",
            user,
            fetch="exec",
        )
        _q(
            url,
            "INSERT INTO projects (id, name, hub_id, status, schedule_stale, frozen, "
            "delay_weeks, carry_over) VALUES ($1, 'Mig', $2, 'In Queue', false, false, 0, "
            "false)",
            proj,
            hub,
            fetch="exec",
        )
        _q(
            url,
            "INSERT INTO project_files (id, project_id, display_name, category, "
            "uploaded_by_user_id, size_bytes, content_type, version, minio_object_key) "
            "VALUES ($1, $2, 'Doc', 'Other', $3, 1, 'application/pdf', 1, 'k/1')",
            uuid.uuid4(),
            proj,
            user,
            fetch="exec",
        )
        files_before = _q(url, "SELECT md5(string_agg(t::text, ',')) FROM project_files t")

        r = run_alembic(["upgrade", "head"], url)
        assert r.returncode == 0, r.stderr
        assert _q(url, "SELECT version_num FROM alembic_version") == "p77a_step_attachments"
        assert _q(url, has_col) == 1
        assert _q(url, "SELECT to_regclass('project_step_links') IS NOT NULL")
        assert _q(url, "SELECT count(*) FROM project_files WHERE step_id IS NOT NULL") == 0
        assert (
            _q(
                url,
                "SELECT count(*) FROM pg_indexes WHERE indexname IN "
                "('ix_project_files_project_id_step_id', "
                "'ix_project_step_links_project_id_step_id')",
            )
            == 2
        )

        r = run_alembic(["downgrade", "-1"], url)
        assert r.returncode == 0, r.stderr
        assert _q(url, has_col) == 0
        assert _q(url, "SELECT to_regclass('project_step_links') IS NULL")
        assert _q(url, "SELECT md5(string_agg(t::text, ',')) FROM project_files t") == files_before
        r = run_alembic(["upgrade", "head"], url)
        assert r.returncode == 0, r.stderr

        # Guard 1: a link row.
        _q(
            url,
            "INSERT INTO project_step_links (id, project_id, step_id, url, title, "
            "created_by_user_id) VALUES ($1, $2, 'PDD-C', 'https://x.example', 'x', $3)",
            uuid.uuid4(),
            proj,
            user,
            fetch="exec",
        )
        r = run_alembic(["downgrade", "-1"], url)
        assert r.returncode != 0
        assert "step links exist" in (r.stderr + r.stdout)
        assert _q(url, "SELECT version_num FROM alembic_version") == "p77a_step_attachments"
        _q(url, "DELETE FROM project_step_links", fetch="exec")  # test-only cleanup

        # Guard 2: a file on a step.
        _q(url, "UPDATE project_files SET step_id = 'PDD-C'", fetch="exec")
        r = run_alembic(["downgrade", "-1"], url)
        assert r.returncode != 0
        assert "files are attached to steps" in (r.stderr + r.stdout)
        assert _q(url, "SELECT count(*) FROM project_files WHERE step_id = 'PDD-C'") == 1
        _q(url, "UPDATE project_files SET step_id = NULL", fetch="exec")  # test-only cleanup

        r = run_alembic(["downgrade", "-1"], url)
        assert r.returncode == 0, r.stderr
        assert _q(url, "SELECT version_num FROM alembic_version") == "p76a_helpers_project_steps"
