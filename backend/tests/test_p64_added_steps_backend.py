"""P64-T03: a Super Admin adds a workflow step (ADR 0073; DOMAIN_RULES "Added
workflow steps" R64-1 … R64-8, I69).

- `POST /workflow-settings/steps/{workflow_id}`: the default precedence, the
  `sequence_order` shift (template and project copies), the 0-week copies
  on every existing project, the lead-time rows (weight 0), stale, audit,
  `added` on the settings payload;
- every 422 code, 404, 403 for an Admin;
- I69 at the service level: the scheduling input and the greedy schedule of
  every pre-existing step are unchanged by a default 0-week add;
- R64-8: an added step is outside the effort split (a typed figure never
  zeroes or resizes it; run input lead = its own length; I26 clean);
  registration, a category change and a template apply copy its weeks.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import DBAPIError

import domain_constants as dc
from api.db import get_db
from api.main import app
from models.audit import AuditLogEntry
from models.category import Category
from models.chamber import Chamber
from models.enums import (
    EngineerAllowedCategory,
    HubName,
    LabRegion,
    ProjectCategory,
    ProjectStatus,
    RoleName,
    WorkflowStepKind,
    WorkflowStepStatus,
)
from models.hub import HubWorkCalendar
from models.project import Project
from models.workflow import ProjectWorkflowStep, WorkflowLeadTime, WorkflowStepTemplate
from scheduling import check_i26_effort_split, run_greedy_sgs
from services.category_admin import add_category
from services.demand_load import load_live_project_rows
from services.project_effort import TRIGGER_FIGURE, rederive_project_effort
from services.project_steps import sync_project_steps
from services.schedule_persistence import build_schedule_input_from_db
from services.workflow_step_add import derive_code, lock_workflow_categories, next_step_id
from services.workspace import row_effective_weeks, row_is_skipped
from tests._plan_week import TEST_WEEK
from tests.auth_helpers import clear_current_principal_override
from tests.factories import make_engineer, make_hub
from tests.p12_helpers import act_as, client_for, stepped_project
from tests.p62_audit import P71A_TEMPLATE_VERSION as V0  # noqa: N814
from workers.schedule_tasks import run_greedy_schedule

URL = "/workflow-settings/steps/PDD"
PDD_SEEDED = [f"PDD-{c}" for c in dc.SEEDED_STEP_LETTERS]
_FINANCIAL = ("customer_name", "tcogs_eur", "selling_price_eur", "gross_margin_pct")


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
    return calls


async def _world(db) -> SimpleNamespace:
    greece = await make_hub(db, name=HubName.RD_GREECE, lab_region=LabRegion.GREECE)
    seitek = await make_hub(
        db, name=HubName.OEM_SEITEK, lab_region=LabRegion.GREECE, is_oem=True, capacity_hub=greece
    )
    db.add(
        HubWorkCalendar(
            hub_id=greece.id,
            weekdays_per_week=5,
            national_holiday_days=12,
            medical_leave_days=0,
            casual_leave_days=0,
            annual_leave_days=25,
        )
    )
    cats = [EngineerAllowedCategory(c) for c in ("A+", "A", "B", "C", "A-OEM", "B-OEM", "C-OEM")]
    gr = await make_engineer(db, greece, name="Lead GR", allowed_categories=cats)
    gr2 = await make_engineer(db, greece, name="Lead GR2", allowed_categories=cats)
    db.add(
        Chamber(
            code="GR-CH-P64",
            lab_region=LabRegion.GREECE,
            max_concurrent=2,
            platforms=2,
            efficiency=1.0,
            maintenance_weeks=0,
            breakdown_weeks=0,
            calibration_weeks=0,
            allowed_stages=["PDD-F", "PDD-H", "OEM-E", "OEM-H"],
        )
    )
    await db.flush()
    return SimpleNamespace(greece=greece, seitek=seitek, gr=gr, gr2=gr2)


async def _rows(db, project: Project) -> dict[str, ProjectWorkflowStep]:
    rows = (
        await db.execute(
            select(ProjectWorkflowStep)
            .where(ProjectWorkflowStep.project_id == project.id)
            .execution_options(populate_existing=True)
        )
    ).scalars()
    return {r.step_template_id: r for r in rows}


def _row_state(r: ProjectWorkflowStep) -> tuple:
    """Every field of a row R64-7 forbids writing (all but sequence_order)."""
    return (
        r.status, r.percent_complete, r.actual_start_week, r.actual_end_week,
        r.remaining_weeks_override, r.blocked_reason, r.plan_weeks, r.plan_gap_weeks,
        r.plan_lab_hold_weeks, r.duration_weeks, r.effort_weeks, r.excluded,
        r.manual_start_week, r.manual_end_week, r.planned_start_week, r.planned_end_week,
        r.assigned_engineer_id, r.assigned_chamber_id,
    )  # fmt: skip


async def _post(db, body: dict, *, url: str = URL, role: RoleName = RoleName.SUPER_ADMIN):
    await act_as(db, role)
    async with client_for(db) as client:
        return await client.post(url, json=body)


async def _templates(db, workflow_id: str = "PDD") -> dict[str, WorkflowStepTemplate]:
    rows = (
        await db.execute(
            select(WorkflowStepTemplate)
            .where(WorkflowStepTemplate.workflow_id == workflow_id)
            .execution_options(populate_existing=True)
        )
    ).scalars()
    return {t.id: t for t in rows}


# --- pure helpers ----------------------------------------------------------------------


def test_next_step_id_and_code() -> None:
    assert next_step_id("PDD", PDD_SEEDED) == "PDD-O"
    assert next_step_id("PDD", [*PDD_SEEDED, "PDD-O", "PDD-P"]) == "PDD-Q"
    assert next_step_id("PDD", [f"PDD-{c}" for c in dc.STEP_ID_LETTERS]) is None
    assert derive_code("Tooling review (2nd)") == "TOOLING_REVIEW_2ND"
    assert derive_code("3D print") == "S_3D_PRINT"
    assert derive_code("éé") == "STEP"
    assert dc.is_added_step_id("PDD-O") and dc.is_added_step_id("OEM-Z")
    assert not dc.is_added_step_id("PDD-N") and not dc.is_added_step_id("PDD-A")


# --- happy path ------------------------------------------------------------------------


async def test_add_step_defaults_shift_copies_stale_audit(db_session) -> None:
    w = await _world(db_session)
    live = await stepped_project(db_session, w.greece, name="Live", leader=w.gr,
                                 category=ProjectCategory.B)  # fmt: skip
    done = await stepped_project(db_session, w.greece, name="Closed", leader=w.gr,
                                 category=ProjectCategory.B,
                                 status=ProjectStatus.CANCELLED)  # fmt: skip
    oem = await stepped_project(db_session, w.seitek, name="OEM one", leader=w.gr,
                                category=ProjectCategory.B_OEM)  # fmt: skip
    # Progress on the live project: A Done, B In Progress.
    rows = await _rows(db_session, live)
    rows["PDD-A"].status, rows["PDD-A"].percent_complete = WorkflowStepStatus.DONE, 100
    rows["PDD-A"].actual_start_week, rows["PDD-A"].actual_end_week = 20, 21
    rows["PDD-B"].status, rows["PDD-B"].percent_complete = WorkflowStepStatus.IN_PROGRESS, 40
    rows["PDD-B"].actual_start_week = 22
    await db_session.flush()
    before_rows = {p.id: {k: _row_state(r) for k, r in (await _rows(db_session, p)).items()}
                   for p in (live, done, oem)}  # fmt: skip
    before_seq = {k: r.sequence_order for k, r in (await _rows(db_session, live)).items()}
    for p in (live, done, oem):
        p.schedule_stale = False
    await db_session.flush()

    resp = await _post(
        db_session,
        {"name": "  Tooling review  ", "kind": "design", "insert_after_step_id": "PDD-E"},
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["step_id"] == "PDD-O"
    assert body["projects_updated"] == 2
    assert resp.headers["X-Schedule-Stale-Count"] == "1"

    pdd = next(wf for wf in body["settings"]["workflows"] if wf["id"] == "PDD")
    by_id = {s["step_id"]: s for s in pdd["steps"]}
    assert [s["step_id"] for s in pdd["steps"]] == [
        *PDD_SEEDED[:5], "PDD-O", *PDD_SEEDED[5:]
    ]
    assert [s["sequence_order"] for s in pdd["steps"]] == list(range(1, 16))
    assert by_id["PDD-O"] == {
        "step_id": "PDD-O", "code": "TOOLING_REVIEW", "name": "Tooling review",
        "kind": "design", "sequence_order": 6, "predecessor_ids": ["PDD-E"], "added": True,
    }  # fmt: skip
    # Default successors (every step waiting for E) keep their predecessors
    # and gain the new step.
    assert by_id["PDD-F"]["predecessor_ids"] == ["PDD-E", "PDD-O"]
    assert by_id["PDD-E"]["predecessor_ids"] == ["PDD-D"]
    assert all(not s["added"] for sid, s in by_id.items() if sid != "PDD-O")
    oem_wf = next(wf for wf in body["settings"]["workflows"] if wf["id"] == "OEM")
    assert len(oem_wf["steps"]) == 14
    # Lead-time rows: one per PDD category, 0 weeks, gap 0, weight 0.
    lts = [lt for lt in body["settings"]["lead_times"] if lt["step_id"] == "PDD-O"]
    assert sorted(lt["category"] for lt in lts) == ["A", "A+", "B", "C"]
    assert all(
        (lt["weeks"], lt["gap_weeks"], lt["effort_weight_weeks"], lt["lab_hold_weeks"])
        == (0, 0, 0, None)
        for lt in lts
    )

    # Every PDD project got its 0-week copy (any status); OEM untouched.
    for p in (live, done):
        rows = await _rows(db_session, p)
        new = rows["PDD-O"]
        assert (new.sequence_order, new.status, new.percent_complete, new.plan_weeks,
                new.plan_gap_weeks, new.duration_weeks, new.plan_lab_hold_weeks,
                new.excluded, new.actual_start_week, new.effort_weeks) == (
            6, WorkflowStepStatus.NOT_STARTED, 0, 0, 0, 0, None, False, None, None
        )  # fmt: skip
        # R64-7: nothing of an existing row but its sequence_order changed.
        assert {k: _row_state(r) for k, r in rows.items() if k != "PDD-O"} == before_rows[p.id]
    shifted = {k: r.sequence_order for k, r in (await _rows(db_session, live)).items()}
    assert shifted == {
        **{k: (v + 1 if v >= 6 else v) for k, v in before_seq.items()}, "PDD-O": 6
    }
    oem_rows = await _rows(db_session, oem)
    assert set(oem_rows) == {f"OEM-{c}" for c in dc.SEEDED_STEP_LETTERS}
    assert {k: _row_state(r) for k, r in oem_rows.items()} == before_rows[oem.id]

    # Stale: the schedulable PDD project only.
    for p in (live, done, oem):
        await db_session.refresh(p)
    assert (live.schedule_stale, done.schedule_stale, oem.schedule_stale) == (True, False, False)

    (audit,) = (
        await db_session.execute(
            select(AuditLogEntry).where(AuditLogEntry.action == "workflow_step.add")
        )
    ).scalars().all()
    assert (audit.entity_type, audit.entity_id) == ("Workflow", "PDD")
    assert audit.after_state["step"]["step_id"] == "PDD-O"
    assert audit.after_state["step"]["successor_ids"] == ["PDD-F"]
    assert audit.after_state["projects_updated"] == 2
    assert audit.after_state["schedule_stale_count"] == 1
    assert audit.before_state["steps"]["PDD-F"] == {
        "sequence_order": 6, "predecessor_ids": ["PDD-E"]
    }
    text = str(audit.before_state) + str(audit.after_state)
    assert not any(f in text for f in _FINANCIAL)

    # A second add takes the next letter.
    resp = await _post(
        db_session,
        {"name": "Room soak", "code": "SOAK", "kind": "lab", "insert_after_step_id": "PDD-N",
         "weeks_by_category": {"B": 3, "A": 2}, "lab_hold_weeks_by_category": {"B": 2}},
    )  # fmt: skip
    assert resp.status_code == 201, resp.text
    assert resp.json()["step_id"] == "PDD-P"
    tpl = await _templates(db_session)
    assert (tpl["PDD-P"].sequence_order, tpl["PDD-P"].predecessor_ids) == (16, ["PDD-N"])
    lt = {
        r.category: (r.weeks, r.effort_weight_weeks, r.lab_hold_weeks)
        for r in (
            await db_session.execute(
                select(WorkflowLeadTime).where(WorkflowLeadTime.step_id == "PDD-P")
            )
        ).scalars()
    }
    assert lt == {"A+": (0, 0, None), "A": (2, 0, None), "B": (3, 0, 2), "C": (0, 0, None)}
    # Existing projects still get 0 weeks (R64-7), not the category weeks.
    assert (await _rows(db_session, live))["PDD-P"].plan_weeks == 0


async def test_settings_get_flags_added_steps(db_session) -> None:
    await _world(db_session)
    resp = await _post(
        db_session, {"name": "X", "kind": "elapsed", "insert_after_step_id": "PDD-A"}
    )
    assert resp.status_code == 201, resp.text
    await act_as(db_session, RoleName.ADMIN)
    async with client_for(db_session) as client:
        got = (await client.get("/workflow-settings")).json()
    pdd = next(wf for wf in got["workflows"] if wf["id"] == "PDD")
    assert [s["step_id"] for s in pdd["steps"] if s["added"]] == ["PDD-O"]


async def test_steps_put_accepts_the_new_set(db_session) -> None:
    """BAD_STEP_SET follows the stored set: 15 steps after an add."""
    await _world(db_session)
    assert (await _post(db_session, {"name": "X", "kind": "design",
                                     "insert_after_step_id": "PDD-E"})).status_code == 201
    tpl = await _templates(db_session)
    steps = [
        {"step_id": t.id, "kind": t.kind.value, "predecessor_ids": list(t.predecessor_ids)}
        for t in sorted(tpl.values(), key=lambda t: t.sequence_order)
    ]
    await act_as(db_session, RoleName.SUPER_ADMIN)
    async with client_for(db_session) as client:
        ok = await client.put("/workflow-settings/steps/PDD", json={"steps": steps})
        assert ok.status_code == 200, ok.text
        stale = await client.put("/workflow-settings/steps/PDD", json={"steps": steps[:-1]})
    assert stale.status_code == 422 and stale.json()["code"] == "BAD_STEP_SET"


# --- errors ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body,code",
    [
        ({"name": "marketing BRIEF", "kind": "design", "insert_after_step_id": "PDD-E"},
         "DUPLICATE_STEP_NAME"),
        ({"name": "X", "code": "bad-code", "kind": "design", "insert_after_step_id": "PDD-E"},
         "BAD_CODE"),
        ({"name": "X", "code": "_X", "kind": "design", "insert_after_step_id": "PDD-E"},
         "BAD_CODE"),
        ({"name": "X", "kind": "design", "insert_after_step_id": "OEM-A"}, "BAD_PREDECESSOR"),
        ({"name": "X", "kind": "design", "insert_after_step_id": "PDD-E",
          "predecessor_ids": ["PDD-Q"]}, "BAD_PREDECESSOR"),
        ({"name": "X", "kind": "design", "insert_after_step_id": "PDD-E",
          "predecessor_ids": ["OEM-E"]}, "BAD_PREDECESSOR"),
        ({"name": "X", "kind": "design", "insert_after_step_id": "PDD-E",
          "predecessor_ids": ["PDD-E", "PDD-E"]}, "BAD_PREDECESSOR"),
        ({"name": "X", "kind": "design", "insert_after_step_id": "PDD-E",
          "predecessor_ids": []}, "BAD_PREDECESSOR"),
        ({"name": "X", "kind": "design", "insert_after_step_id": "PDD-E",
          "successor_ids": ["OEM-F"]}, "BAD_PREDECESSOR"),
        ({"name": "X", "kind": "design", "insert_after_step_id": "PDD-E",
          "predecessor_ids": ["PDD-O"]}, "SELF_REFERENCE"),
        ({"name": "X", "kind": "design", "insert_after_step_id": "PDD-E",
          "successor_ids": ["PDD-O"]}, "SELF_REFERENCE"),
        # F would wait for the step that waits for F.
        ({"name": "X", "kind": "design", "insert_after_step_id": "PDD-E",
          "predecessor_ids": ["PDD-F"]}, "CYCLE"),
        # Transitive: after H, before F (H waits for F).
        ({"name": "X", "kind": "design", "insert_after_step_id": "PDD-E",
          "predecessor_ids": ["PDD-H"], "successor_ids": ["PDD-F"]}, "CYCLE"),
        ({"name": "X", "kind": "design", "insert_after_step_id": "PDD-E",
          "weeks_by_category": {"A-OEM": 1}}, "UNKNOWN_CATEGORY"),
        ({"name": "X", "kind": "lab", "insert_after_step_id": "PDD-E",
          "lab_hold_weeks_by_category": {"ZZ": 1}}, "UNKNOWN_CATEGORY"),
        ({"name": "X", "kind": "design", "insert_after_step_id": "PDD-E",
          "weeks_by_category": {"B": 105}}, "BAD_WEEKS"),
        ({"name": "X", "kind": "design", "insert_after_step_id": "PDD-E",
          "weeks_by_category": {"B": -1}}, "BAD_WEEKS"),
        ({"name": "X", "kind": "design", "insert_after_step_id": "PDD-E",
          "weeks_by_category": {"B": 2}, "lab_hold_weeks_by_category": {"B": 1}},
         "LAB_HOLD_NOT_LAB"),
        ({"name": "X", "kind": "lab", "insert_after_step_id": "PDD-E",
          "weeks_by_category": {"B": 2}, "lab_hold_weeks_by_category": {"B": 3}},
         "LAB_HOLD_RANGE"),
        ({"name": "X", "kind": "lab", "insert_after_step_id": "PDD-E",
          "lab_hold_weeks_by_category": {"A": 1}}, "LAB_HOLD_RANGE"),
    ],
)  # fmt: skip
async def test_add_step_422_codes_write_nothing(db_session, body, code) -> None:
    await _world(db_session)
    resp = await _post(db_session, body)
    assert resp.status_code == 422, resp.text
    assert resp.json()["code"] == code
    assert "PDD-O" not in await _templates(db_session)


async def test_step_limit_after_z(db_session) -> None:
    await _world(db_session)
    for i, letter in enumerate(dc.STEP_ID_LETTERS[14:]):
        resp = await _post(db_session, {"name": f"Extra {i}", "kind": "elapsed",
                                        "insert_after_step_id": "PDD-N"})  # fmt: skip
        assert resp.status_code == 201, resp.text
        assert resp.json()["step_id"] == f"PDD-{letter}"
    tpl = await _templates(db_session)
    assert len(tpl) == 26 and max(t.sequence_order for t in tpl.values()) == 26
    resp = await _post(db_session, {"name": "One more", "kind": "elapsed",
                                    "insert_after_step_id": "PDD-A"})  # fmt: skip
    assert resp.status_code == 422 and resp.json()["code"] == "STEP_LIMIT"


async def test_add_step_404_403_and_schema_422(db_session) -> None:
    await _world(db_session)
    body = {"name": "X", "kind": "design", "insert_after_step_id": "PDD-E"}
    assert (await _post(db_session, body, url="/workflow-settings/steps/XYZ")).status_code == 404
    for role in (RoleName.ADMIN, RoleName.HUB_PLANNER):
        assert (await _post(db_session, body, role=role)).status_code == 403
    assert (await _post(db_session, {**body, "name": "   "})).status_code == 422
    assert (await _post(db_session, {**body, "kind": "other"})).status_code == 422
    assert (await _post(db_session, {**body, "extra": 1})).status_code == 422
    assert "PDD-O" not in await _templates(db_session)


# --- I69: default add leaves every existing schedule unchanged ----------------------------


def _step_view(output: Any, new_ids: set[str]) -> dict[str, Any]:
    out = {}
    for o in output.project_outcomes:
        out[o.project_id] = (
            o.start_week, o.end_week, o.within_year, o.left_out, o.spillover,
            tuple(
                (s.step_id, s.start_week, s.end_week, s.duration_weeks, s.skipped,
                 s.assigned_engineer_id, s.assigned_chamber_id)
                for s in sorted(o.steps, key=lambda s: s.step_id)
                if s.step_id not in new_ids
            ),
        )  # fmt: skip
    return out


async def test_i69_default_add_keeps_every_schedule(db_session) -> None:
    w = await _world(db_session)
    projects = [
        await stepped_project(db_session, w.greece, name=f"P{i}", leader=leader,
                              category=cat)  # fmt: skip
        for i, (leader, cat) in enumerate(
            [(w.gr, ProjectCategory.B), (w.gr, ProjectCategory.A), (w.gr2, ProjectCategory.A_PLUS),
             (w.gr2, ProjectCategory.C)]
        )
    ]  # fmt: skip
    await stepped_project(db_session, w.seitek, name="OEM", leader=w.gr,
                          category=ProjectCategory.B_OEM)  # fmt: skip
    # One with a typed design figure, one with progress.
    projects[1].design_effort_weeks = Decimal("9")
    await db_session.flush()
    await rederive_project_effort(db_session, projects[1], trigger=TRIGGER_FIGURE,
                                  actor_user_id=None)  # fmt: skip
    rows = await _rows(db_session, projects[0])
    rows["PDD-A"].status, rows["PDD-A"].percent_complete = WorkflowStepStatus.DONE, 100
    rows["PDD-A"].actual_start_week, rows["PDD-A"].actual_end_week = TEST_WEEK - 3, TEST_WEEK - 2
    await db_session.flush()

    before_in = await build_schedule_input_from_db(db_session, current_week=TEST_WEEK)
    before = _step_view(run_greedy_sgs(before_in), set())

    for after_id, kind in (("PDD-E", "design"), ("PDD-G", "lab"), ("PDD-B", "elapsed")):
        resp = await _post(db_session, {"name": f"New {after_id}", "kind": kind,
                                        "insert_after_step_id": after_id})  # fmt: skip
        assert resp.status_code == 201, resp.text
    added = {"PDD-O", "PDD-P", "PDD-Q"}

    after_in = await build_schedule_input_from_db(db_session, current_week=TEST_WEEK)
    # The input of every pre-existing step is unchanged.
    after_by_id = {p.project_id: p for p in after_in.projects}
    assert set(after_by_id) == {p.project_id for p in before_in.projects}
    for a in before_in.projects:
        b = after_by_id[a.project_id]
        assert [t for t in b.step_timing if t.step_id not in added] == list(a.step_timing)
        assert [s for s in b.step_progress if s.step_id not in added] == list(a.step_progress)
    after_out = run_greedy_sgs(after_in)
    assert _step_view(after_out, added) == before
    for o in after_out.project_outcomes:
        for s in o.steps:
            if s.step_id in added:
                assert s.skipped and s.duration_weeks == 0
    assert check_i26_effort_split((await load_live_project_rows(db_session))[0]) == ()


# --- R64-8: outside the effort split; copies ----------------------------------------------


async def test_added_step_outside_split_with_a_typed_figure(db_session) -> None:
    w = await _world(db_session)
    old = await stepped_project(
        db_session, w.greece, name="Old", leader=w.gr, category=ProjectCategory.B,
        design_effort_weeks=Decimal("10"),
    )  # fmt: skip
    await rederive_project_effort(db_session, old, trigger=TRIGGER_FIGURE, actor_user_id=None)
    split_before = {k: r.effort_weeks for k, r in (await _rows(db_session, old)).items()}

    resp = await _post(db_session, {"name": "Extra design", "kind": "design",
                                    "insert_after_step_id": "PDD-E",
                                    "weeks_by_category": {"B": 3}})  # fmt: skip
    assert resp.status_code == 201, resp.text
    rows = await _rows(db_session, old)
    assert rows["PDD-O"].plan_weeks == 0  # existing project: 0 weeks (R64-7)
    # A person gives the old project's copy 3 weeks; a re-derivation keeps
    # the A–N split and never touches the added step.
    rows["PDD-O"].plan_weeks = 3
    await db_session.flush()
    await rederive_project_effort(db_session, old, trigger=TRIGGER_FIGURE, actor_user_id=None)

    new = await stepped_project(
        db_session, w.greece, name="New", leader=w.gr, category=ProjectCategory.B,
        design_effort_weeks=Decimal("10"),
    )  # fmt: skip
    await rederive_project_effort(db_session, new, trigger=TRIGGER_FIGURE, actor_user_id=None)

    for p in (old, new):
        rows = await _rows(db_session, p)
        split = {k: r.effort_weeks for k, r in rows.items() if k != "PDD-O"}
        assert split == split_before  # the A–N split is unchanged
        o = rows["PDD-O"]
        assert (o.plan_weeks, o.effort_weeks) == (3, None)
        # Live eff: own length, though the design kind follows the figure.
        assert row_effective_weeks(o, WorkflowStepKind.DESIGN, True, own_effort=True) == 3
        assert not row_is_skipped(o, WorkflowStepKind.DESIGN, True, own_effort=True)

    si = await build_schedule_input_from_db(db_session, current_week=TEST_WEEK)
    for p in (old, new):
        pi = next(x for x in si.projects if x.project_id == str(p.id))
        timing = {t.step_id: t for t in pi.step_timing}
        # Lead = the copy (3) or the table (3, so None), never an override.
        t = timing.get("PDD-O")
        assert t is None or (t.lead_weeks in (None, 3) and t.duration_override_weeks is None)
    out = run_greedy_sgs(si)
    for p in (old, new):
        outcome = next(x for x in out.project_outcomes if x.project_id == str(p.id))
        step = next(s for s in outcome.steps if s.step_id == "PDD-O")
        assert (step.skipped, step.duration_weeks) == (False, 3)
    assert check_i26_effort_split((await load_live_project_rows(db_session))[0]) == ()


async def test_category_change_and_apply_copy_the_added_step(db_session, dispatch) -> None:
    w = await _world(db_session)
    p = await stepped_project(db_session, w.greece, name="Cat", leader=w.gr,
                              category=ProjectCategory.B)  # fmt: skip
    resp = await _post(db_session, {"name": "Extra", "kind": "design",
                                    "insert_after_step_id": "PDD-E",
                                    "weeks_by_category": {"B": 3, "A": 5}})  # fmt: skip
    assert resp.status_code == 201, resp.text
    assert (await _rows(db_session, p))["PDD-O"].plan_weeks == 0
    # Category change: not-reached steps are re-copied (R64-8).
    p.category = ProjectCategory.A
    await db_session.flush()
    await sync_project_steps(db_session, p, False, recopy_template=True)
    assert (await _rows(db_session, p))["PDD-O"].plan_weeks == 5

    # A template apply reaches the added step's copy on an own-figure project
    # too (the figure does not govern it), and never revives its weight.
    figure = await stepped_project(db_session, w.greece, name="Fig", leader=w.gr,
                                   category=ProjectCategory.B,
                                   design_effort_weeks=Decimal("6"))  # fmt: skip
    await rederive_project_effort(db_session, figure, trigger=TRIGGER_FIGURE, actor_user_id=None)
    split_before = {k: r.effort_weeks for k, r in (await _rows(db_session, figure)).items()}
    await act_as(db_session, RoleName.SUPER_ADMIN)
    async with client_for(db_session) as client:
        resp = await client.post(
            "/workflow-templates/apply",
            json={
                "changes": [{"workflow_id": "PDD", "category": "B", "base_version": V0,
                             "steps": [{"step_id": "PDD-O", "weeks": 4}]}],
                "selection": {"mode": "all_not_reached"},
            },
        )  # fmt: skip
    assert resp.status_code == 200, resp.text
    rows = await _rows(db_session, figure)
    assert rows["PDD-O"].plan_weeks == 4
    assert {k: r.effort_weeks for k, r in rows.items()} == split_before
    weight = (
        await db_session.execute(
            select(WorkflowLeadTime.effort_weight_weeks).where(
                WorkflowLeadTime.step_id == "PDD-O", WorkflowLeadTime.category == "B"
            )
        )
    ).scalar_one()
    assert weight == 0


async def test_db_refuses_reviving_an_added_steps_weight(db_session) -> None:
    await _world(db_session)
    body = {"name": "X", "kind": "design", "insert_after_step_id": "PDD-E",
            "weeks_by_category": {"B": 3}}  # fmt: skip
    assert (await _post(db_session, body)).status_code == 201
    with pytest.raises(DBAPIError):
        async with db_session.begin_nested():
            await db_session.execute(
                update(WorkflowLeadTime)
                .where(WorkflowLeadTime.step_id == "PDD-O", WorkflowLeadTime.category == "B")
                .values(effort_weight_weeks=3)
            )


# --- S64-1: every category of the workflow gets a lead-time row -----------------------------


class _FakeResult:
    def __init__(self, items: list[Any]) -> None:
        self._items = items

    def scalars(self) -> list[Any]:
        return list(self._items)


class _FakeDb:
    """Records each statement; answers the scripted results in order."""

    def __init__(self, script: list[list[Any]]) -> None:
        self.script = script
        self.statements: list[Any] = []

    async def execute(self, stmt: Any) -> _FakeResult:
        self.statements.append(stmt)
        return _FakeResult(self.script[len(self.statements) - 1])


async def test_category_lock_is_taken_before_the_codes_are_read() -> None:
    """S64-1: lock, then re-read; a category committed between the first lock
    and the read (an add-category that finished first) is locked too."""

    def cat(code: str) -> SimpleNamespace:
        return SimpleNamespace(code=code)

    db = _FakeDb([
        [cat("A"), cat("B")],            # 1. lock (the rows that existed)
        ["A", "B", "NEW"],               # 2. re-read: NEW committed meanwhile
        [cat("A"), cat("B"), cat("NEW")],  # 3. lock again
        ["A", "B", "NEW"],               # 4. re-read: stable
    ])  # fmt: skip
    locked = await lock_workflow_categories(db, "PDD")  # type: ignore[arg-type]
    assert sorted(locked) == ["A", "B", "NEW"]
    assert len(db.statements) == 4
    is_lock = [s._for_update_arg is not None for s in db.statements]
    assert is_lock == [True, False, True, False]


async def test_every_category_gets_a_row_including_a_new_one(db_session) -> None:
    await _world(db_session)
    await add_category(
        db_session, code="B2", label=None, workflow_id="PDD", copy_from="B",
        insert_after="B", actor_user_id=None,
    )  # fmt: skip
    body = {"name": "X", "kind": "design", "insert_after_step_id": "PDD-E",
            "weeks_by_category": {"B2": 4}}  # fmt: skip
    resp = await _post(db_session, body)
    assert resp.status_code == 201, resp.text
    pdd_cats = set(
        (
            await db_session.execute(select(Category.code).where(Category.workflow_id == "PDD"))
        ).scalars()
    )
    rows = {
        r.category: r.weeks
        for r in (
            await db_session.execute(
                select(WorkflowLeadTime).where(WorkflowLeadTime.step_id == "PDD-O")
            )
        ).scalars()
    }
    assert set(rows) == pdd_cats and "B2" in pdd_cats
    assert rows["B2"] == 4
