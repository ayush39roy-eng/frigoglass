"""P67-69-R01 (workflow-auditor gate FAIL, MEMORY 2026-12-19): a project whose
current step is a project-only step `PS-<n>` (ADR 0078), Projects list
download -> What-if re-import.

Ported from the auditor's scratch repro: the unchanged re-import used to 500
(`stage_step_id 'PDD-1'`). Rules: R69-2 (every step-id pattern reads PS ids),
R69-10 as ruled (a file / replacement project has no PS steps; the merge
baseline keeps them).
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import select, update

from models.enums import RoleName, WorkflowStepStatus
from models.project import Project
from models.workflow import ProjectWorkflowStep
from services.register_export import parse_step
from services.whatif_import_register import first_open_global_step
from tests._plan_week import TEST_WEEK
from tests.test_p32_whatif_import_api import (  # noqa: F401
    XLSX,
    _cleanup,
    act_as,
    client_for,
    make_world,
    parse,
)
from tests.test_p58_projects_list_round_trip import (
    HEADER_ROW,
    _export,
    _rows_by_name,
    _save,
    _set,
    _sheet,
)

PS_NAME = "Own review"


# --- pure readers ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value,expected",
    [
        ("PS-1 · Own review", ("PS-1", True)),
        ("ps - 42", ("PS-42", True)),
        ("PS-9999999", ("PS-9999999", True)),
        ("PS-12345678", (None, False)),  # 8 digits: outside the R69-2 pattern
        ("PS-0", (None, False)),  # n >= 1
        ("PS-01", (None, False)),  # no leading zero
        ("PDD-C · Lab", ("PDD-C", True)),
        ("oem-b", ("OEM-B", True)),
        ("PDD-1", (None, False)),
        ("", (None, True)),
    ],
)
def test_parse_step_reads_project_only_ids(value: str, expected: tuple[str | None, bool]):
    assert parse_step(value) == expected


def test_first_open_global_step_skips_done_and_project_steps():
    class P:
        def __init__(self, step_id: str, status: str) -> None:
            self.step_id, self.status = step_id, status

    order = ["PDD-A", "PS-3", "PDD-B", "PDD-C"]
    assert first_open_global_step(order, [P("PDD-A", "Done")]) == "PDD-B"
    assert first_open_global_step(order, []) == "PDD-A"
    all_done = [P(s, "Done") for s in ("PDD-A", "PDD-B", "PDD-C")]
    assert first_open_global_step(order, all_done) is None


# --- the round trip ----------------------------------------------------------------------------


async def _alpha_on_ps_step(db_session: Any, c: Any) -> tuple[Project, str]:
    """Alpha Cooler: PS-n (elapsed, 3 weeks) added after its first step, and
    that first step Done, so the served current step is the PS step."""

    from services.project_steps import sync_project_steps

    alpha = (
        await db_session.execute(select(Project).where(Project.name == "Alpha Cooler"))
    ).scalar_one()
    await sync_project_steps(db_session, alpha, False)
    await db_session.flush()
    rows = (
        (
            await db_session.execute(
                select(ProjectWorkflowStep)
                .where(ProjectWorkflowStep.project_id == alpha.id)
                .order_by(ProjectWorkflowStep.sequence_order)
            )
        )
        .scalars()
        .all()
    )
    first = rows[0].step_template_id
    r = await c.post(
        f"/projects/{alpha.id}/steps",
        json={"name": PS_NAME, "kind": "elapsed", "insert_after_step_id": first, "weeks": 3},
    )
    assert r.status_code == 201, r.text
    ps_id = r.json()["step"]["step_id"]
    await db_session.execute(
        update(ProjectWorkflowStep)
        .where(
            ProjectWorkflowStep.project_id == alpha.id,
            ProjectWorkflowStep.step_template_id == first,
        )
        .values(
            status=WorkflowStepStatus.DONE,
            percent_complete=100,
            actual_start_week=TEST_WEEK - 6,
            actual_end_week=TEST_WEEK - 2,
        )
    )
    await db_session.flush()
    return alpha, ps_id


def _row(body: dict[str, Any], name: str) -> dict[str, Any]:
    return next(r for r in body["rows"] if r["name"] == name)


def _issues(body: dict[str, Any], row_key: str) -> list[dict[str, Any]]:
    return [i for i in body["issues"] if i["row_key"] == row_key]


async def test_unchanged_download_with_ps_current_step_reimports(db_session):
    await make_world(db_session)
    await act_as(db_session, RoleName.SUPER_ADMIN)
    async with client_for(db_session) as c:
        alpha, ps_id = await _alpha_on_ps_step(db_session, c)
        wb, ws, headers = _sheet(await _export(c))
        cell = _rows_by_name(ws, headers)["Alpha Cooler"]["Current step"]
        assert str(cell).startswith(f"{ps_id} ")
        resp = await parse(c, _save(wb), name="projects-list.xlsx", ctype=XLSX)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        row = _row(body, "Alpha Cooler")
        assert row["change_kind"] == "unchanged" and row["changes"] == []
        assert row["stage_step_id"] == ps_id
        assert {r["change_kind"] for r in body["rows"]} == {"unchanged"}
        # Merge: the plan project stays in the run (its PS step with it).
        sim = await c.post("/whatif/import/simulate", json={"rows": body["rows"]})
        assert sim.status_code == 200, sim.text
        assert sim.json()["kpis"]["file_projects"] == 0
        # File only: the row is a file project, which has no PS step; it
        # starts at the plan project's first workflow step not Done.
        sim = await c.post(
            "/whatif/import/simulate", json={"rows": body["rows"], "mode": "file_only"}
        )
        assert sim.status_code == 200, sim.text
        a = next(p for p in sim.json()["projects"] if p["name"] == "Alpha Cooler")
        assert a["source"] == "file"
        steps = {s["step_id"]: s for s in a["steps"]}
        assert steps and not any(sid.startswith("PS-") for sid in steps)
        assert steps["PDD-A"]["done_before_import"]
        assert not steps["PDD-B"]["done_before_import"]


async def test_unchanged_download_without_current_step_column_reimports(db_session):
    await make_world(db_session)
    await act_as(db_session, RoleName.SUPER_ADMIN)
    async with client_for(db_session) as c:
        _alpha, ps_id = await _alpha_on_ps_step(db_session, c)
        wb, ws, headers = _sheet(await _export(c))
        ws.delete_cols(headers.index("Current step") + 1)
        assert "Current step" not in [x.value for x in ws[HEADER_ROW] if x.value is not None]
        resp = await parse(c, _save(wb), name="projects-list.xlsx", ctype=XLSX)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        row = _row(body, "Alpha Cooler")
        assert row["change_kind"] == "unchanged"
        assert row["stage_step_id"] == ps_id
        sim = await c.post("/whatif/import/simulate", json={"rows": body["rows"]})
        assert sim.status_code == 200, sim.text


async def test_in_place_edit_keeps_the_ps_current_step(db_session):
    await make_world(db_session)
    await act_as(db_session, RoleName.SUPER_ADMIN)
    async with client_for(db_session) as c:
        _alpha, ps_id = await _alpha_on_ps_step(db_session, c)
        wb, ws, headers = _sheet(await _export(c))
        _set(ws, headers, "Alpha Cooler", "Priority", "P1")
        body = (await parse(c, _save(wb), name="projects-list.xlsx", ctype=XLSX)).json()
        row = _row(body, "Alpha Cooler")
        assert row["change_kind"] == "changed" and row["stage_step_id"] == ps_id
        codes = {i["code"]: i["severity"] for i in _issues(body, row["key"])}
        assert codes.get("STAGE_PROJECT_STEP") == "info"
        sim = await c.post("/whatif/import/simulate", json={"rows": body["rows"]})
        assert sim.status_code == 200, sim.text
        a = next(p for p in sim.json()["projects"] if p["name"] == "Alpha Cooler")
        assert a["source"] == "plan"


async def test_replacement_row_with_ps_stage_gets_a_warning_and_a_valid_step(db_session):
    await make_world(db_session)
    await act_as(db_session, RoleName.SUPER_ADMIN)
    async with client_for(db_session) as c:
        _alpha, ps_id = await _alpha_on_ps_step(db_session, c)
        wb, ws, headers = _sheet(await _export(c))
        # Gamma (same workflow) has no PS step: an edited Current step
        # rebuilds it as a file project (a replacement row).
        _set(ws, headers, "Gamma Cooler", "Current step", f"{ps_id} · {PS_NAME}")
        resp = await parse(c, _save(wb), name="projects-list.xlsx", ctype=XLSX)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        row = _row(body, "Gamma Cooler")
        assert row["change_kind"] == "changed"
        assert row["stage_step_id"] in (None, "PDD-A")
        warn = [i for i in _issues(body, row["key"]) if i["code"] == "STAGE_PROJECT_STEP"]
        assert warn and warn[0]["severity"] == "warning" and ps_id in warn[0]["message"]
        sim = await c.post("/whatif/import/simulate", json={"rows": body["rows"]})
        assert sim.status_code == 200, sim.text
        g = next(p for p in sim.json()["projects"] if p["name"] == "Gamma Cooler")
        assert g["source"] == "file"
        # Alpha (unchanged) keeps its plan project.
        a = next(p for p in sim.json()["projects"] if p["name"] == "Alpha Cooler")
        assert a["source"] == "plan"


async def test_ps_stage_sent_on_a_file_row_never_500s(db_session):
    """A client that sends a PS stage on a new file row (no plan project):
    the file project starts at the workflow's first step, never 500."""

    await make_world(db_session)
    await act_as(db_session, RoleName.SUPER_ADMIN)
    async with client_for(db_session) as c:
        _alpha, ps_id = await _alpha_on_ps_step(db_session, c)
        body = (await parse(c, await _export(c), name="projects-list.xlsx", ctype=XLSX)).json()
        rows = body["rows"]
        gamma = _row(body, "Gamma Cooler")
        gamma.update(
            stage_step_id=ps_id,
            matched_project_id=None,
            matched_project_name=None,
            match_by=None,
            change_kind="new",
        )
        sim = await c.post("/whatif/import/simulate", json={"rows": rows})
        assert sim.status_code == 200, sim.text
