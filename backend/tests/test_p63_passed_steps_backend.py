"""P63-T03 (ADR 0072 "Passed steps", R63-1 … R63-8, I68;
`docs/API_CONTRACT_P63.md`): the backend around the engine's passed steps.

PDD / B (DOMAIN_RULES "Lead times"): A1 B0 C0 D1 E4 F0 G0 H6 I0 J1 K2 L1 M1
N1. A project with A Done, D Not Started and E In Progress (since W25) has
moved beyond D: `off(E) > off(D)` in its own timeline, so D is passed.

Covered:
1. `services.passed_steps.live_passed_step_ids` on live rows (and the
   negatives: frozen, Commercialized, nothing started after);
2. run rows persist `passed` (duration 0, start = end = marker, no
   engineer / chamber / hold);
3. readers: `/gantt` (`passed`, held 0, current-step counts, active counts),
   `/projects/{id}/register-steps` and `/dashboard/projects` current step,
   `/projects/{id}/workspace` (remaining 0, progress counts it complete),
   tracking (never due), `current_length_weeks`, the Gantt CSV export
   ("Passed (not recorded)");
4. the OpenAPI field.
"""

from __future__ import annotations

import csv
import io
import uuid
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import openpyxl
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.db import get_db
from api.main import app
from models.enums import ProjectCategory, ProjectStatus, RoleName, SolverType, WorkflowStepStatus
from models.project import Project
from models.schedule import ScheduleRunProjectStep
from models.workflow import ProjectWorkflowStep, WorkflowStepTemplate
from scheduling import run_greedy_sgs
from scheduling.demand import live_passed_step_ids as demand_passed_ids
from scheduling.demand import live_step_remaining_weeks
from services.demand_load import load_live_project_rows
from services.passed_steps import (
    PASSED_STATUS_LABEL,
    live_passed_step_ids,
    run_row_books_nothing,
)
from services.schedule_persistence import build_schedule_input_from_db, persist_schedule_output
from services.tracking import due_stages_for
from tests._plan_week import TEST_WEEK
from tests.auth_helpers import clear_current_principal_override
from tests.factories import make_engineer, make_hub
from tests.p12_helpers import act_as, client_for, set_progress, stepped_project


@pytest.fixture(autouse=True)
def _cleanup() -> Iterator[None]:
    yield
    clear_current_principal_override()
    app.dependency_overrides.pop(get_db, None)


async def _project(db: AsyncSession, name: str = "P63", **kw: Any) -> Project:
    hub = kw.pop("hub", None) or await make_hub(db)
    leader = await make_engineer(db, hub, name=f"Lead {name}")
    kw.setdefault("status", ProjectStatus.IN_DEVELOPMENT)
    return await stepped_project(
        db, hub, name=name, leader=leader, category=ProjectCategory.B, **kw
    )


async def _moved_beyond_d(db: AsyncSession, project: Project) -> None:
    await set_progress(db, project, "PDD-A", WorkflowStepStatus.DONE, percent=100,
                       start=20, end=21)  # fmt: skip
    await set_progress(db, project, "PDD-E", WorkflowStepStatus.IN_PROGRESS, percent=25,
                       start=25)  # fmt: skip


async def _live(db: AsyncSession, project: Project) -> frozenset[str]:
    rows = list(
        (
            await db.execute(
                select(ProjectWorkflowStep)
                .execution_options(populate_existing=True)
                .where(ProjectWorkflowStep.project_id == project.id)
            )
        ).scalars()
    )
    templates = list(
        (
            await db.execute(
                select(WorkflowStepTemplate).where(WorkflowStepTemplate.workflow_id == "PDD")
            )
        ).scalars()
    )
    return live_passed_step_ids(
        project,
        rows,
        kinds={t.id: t.kind for t in templates},
        predecessors={t.id: tuple(t.predecessor_ids or ()) for t in templates},
    )


async def _run(db: AsyncSession) -> Any:
    si = await build_schedule_input_from_db(db, current_week=TEST_WEEK)
    run = await persist_schedule_output(
        db, si, run_greedy_sgs(si), solver_type=SolverType.GREEDY, trigger_reason="test",
        activate=True,
    )  # fmt: skip
    await db.flush()
    return run


async def _run_rows(
    db: AsyncSession, run_id: uuid.UUID, project: Project
) -> dict[str, ScheduleRunProjectStep]:
    rows = (
        await db.execute(
            select(ScheduleRunProjectStep).where(
                ScheduleRunProjectStep.schedule_run_id == run_id,
                ScheduleRunProjectStep.project_id == project.id,
            )
        )
    ).scalars()
    return {r.step_template_id: r for r in rows}


# --- 1. the live predicate -----------------------------------------------------------------------


async def test_live_passed_step_ids(db_session: AsyncSession) -> None:
    project = await _project(db_session)
    assert await _live(db_session, project) == frozenset()  # nothing started
    await _moved_beyond_d(db_session, project)
    assert await _live(db_session, project) == frozenset({"PDD-D"})
    # R63-4: once D leaves Not Started it is no longer passed.
    await set_progress(db_session, project, "PDD-D", WorkflowStepStatus.IN_PROGRESS,
                       percent=10, start=26)  # fmt: skip
    assert await _live(db_session, project) == frozenset()
    await set_progress(db_session, project, "PDD-D", WorkflowStepStatus.NOT_STARTED, percent=0)
    # R63-1: a frozen or Commercialized project has no passed step.
    project.frozen = True
    project.actual_start_week = 20
    assert await _live(db_session, project) == frozenset()
    project.frozen = False
    project.status = ProjectStatus.COMMERCIALIZED
    project.band_rank = None  # ck_projects_band_rank_membership
    assert await _live(db_session, project) == frozenset()


def test_run_row_books_nothing() -> None:
    assert run_row_books_nothing(SimpleNamespace(skipped=False, passed=True))
    assert run_row_books_nothing(SimpleNamespace(skipped=True, passed=False))
    assert not run_row_books_nothing(SimpleNamespace(skipped=False, passed=False))


# --- 2 + 3. run rows and readers -----------------------------------------------------------------


async def test_passed_row_persisted_and_read(db_session: AsyncSession) -> None:
    project = await _project(db_session)
    await _moved_beyond_d(db_session, project)
    run = await _run(db_session)
    pid = project.id

    rows = await _run_rows(db_session, run.id, project)
    d = rows["PDD-D"]
    assert d.passed is True and d.skipped is False
    assert (d.duration_weeks, d.start_week, d.end_week) == (0, 25, 25)
    assert d.assigned_engineer_id is None and d.assigned_chamber_id is None
    assert d.lab_hold_weeks is None
    assert [s for s, r in rows.items() if r.passed] == ["PDD-D"]

    await act_as(db_session, RoleName.ADMIN)
    async with client_for(db_session) as client:
        gantt = (await client.get("/gantt", params={"project_id": str(pid)})).json()
        register = (await client.get(f"/projects/{pid}/register-steps")).json()
        dashboard = (await client.get("/dashboard/projects")).json()["rows"]
        workspace = (await client.get(f"/projects/{pid}/workspace")).json()
        export = await client.get("/exports/gantt", params={"format": "csv"})
        xlsx = await client.get("/exports/gantt", params={"format": "xlsx"})

    (g_row,) = [r for r in gantt["rows"] if r["project_id"] == str(pid)]
    by = {s["step_id"]: s for s in g_row["steps"]}
    assert by["PDD-D"]["passed"] is True
    assert by["PDD-D"]["status"] == "Not Started"  # R63-4: nothing written
    assert by["PDD-D"]["duration_weeks"] == 0
    assert by["PDD-D"]["planned_start_week"] == by["PDD-D"]["planned_end_week"] == 25
    assert by["PDD-D"]["assigned_chamber_code"] is None
    # The marker window is not a length: the step's own length (eff 1).
    assert by["PDD-D"]["current_length_weeks"] == 1
    assert not any(s["passed"] for sid, s in by.items() if sid != "PDD-D")
    # Active-step counts never count the passed marker week for D.
    for c in gantt["weekly_active_counts"]:
        assert "PDD-D" not in c["by_step"], c

    assert register["current_step_code"] == "PDD-E"
    (d_row,) = [r for r in dashboard if r["project_id"] == str(pid)]
    assert d_row["current_step_code"] == "PDD-E"

    stages = {s["step_id"]: s for s in workspace["stages"]}
    assert stages["PDD-D"]["remaining_weeks"] == 0
    # I12: A (1 wk, 100 %) + D (1 wk, passed → complete) + E (4 wk, 25 %)
    # + H 6 + J 1 + K 2 + L 1 + M 1 + N 1 at 0 % → (1 + 1 + 1) / 18.
    assert workspace["progress_pct"] == pytest.approx(round(3 / 18 * 100, 2), abs=1)

    assert export.status_code == 200, export.text
    data = list(csv.DictReader(io.StringIO(export.text.lstrip("﻿"))))
    mine = {r["Step code"]: r for r in data if r["Project ID"] == str(pid)}
    assert mine["PDD-D"]["Step status"] == PASSED_STATUS_LABEL
    assert mine["PDD-E"]["Step status"] == "In Progress"
    # The drawn sheet: the passed step has a label, no bar, blank weeks.
    assert xlsx.status_code == 200, xlsx.text
    book = openpyxl.load_workbook(io.BytesIO(xlsx.content), read_only=True)
    labels = [str(row[0]) for row in book["Gantt"].iter_rows(values_only=True) if row and row[0]]
    assert any(label.endswith(f"({PASSED_STATUS_LABEL})") for label in labels), labels

    # I25: the demand loader feeds the predicate, so D's remaining is 0.
    (live_row,), _ = await load_live_project_rows(db_session, [pid])
    assert demand_passed_ids(live_row) == frozenset({"PDD-D"})
    d_live = next(s for s in live_row.steps if s.step_id == "PDD-D")
    assert live_step_remaining_weeks(live_row, d_live) == 0

    # Tracking: a passed step is never due.
    due = await due_stages_for(db_session, [pid], active_run=run, current_week=TEST_WEEK)
    assert "PDD-D" not in {s.step_id for s in due[pid]}


def test_openapi_gantt_step_row_passed() -> None:
    schema = app.openapi()["components"]["schemas"]["GanttStepRow"]
    assert schema["properties"]["passed"]["type"] == "boolean"
    assert schema["properties"]["passed"]["default"] is False
