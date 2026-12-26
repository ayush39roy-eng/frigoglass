"""P69 (ADR 0078, DOMAIN_RULES "Project-only steps" R69-1 … R69-10 and I74,
as ruled in MEMORY "P68-T02"): add, edit and remove a step on ONE project.

Storage (R69-2): a `workflow_step_templates` row with `project_id` set,
`workflow_id` = the project's workflow, id `PS-<n>` from the database
sequence `project_step_id_seq` (never reused), plus the project's own
`project_workflow_steps` row (so pins, timing, progress and exclusion work
on it unchanged). `successor_ids` adds the step to those steps'
predecessors in this project only (R69-6); `chamber_ids` lists the chambers
a lab step may book (R69-3 / R69-7 as ruled).

Every write runs in the caller's transaction:

1. **Locks.** The workflow row `FOR SHARE` (a workflow-wide add / steps PUT
   holds it `FOR UPDATE`, so the two serialise and each re-reads the
   other's committed rows), then the project row `FOR UPDATE`
   (`template_apply.lock_projects`, the R33-10 lock).
2. **Validation** (422 codes): `PROJECT_STEP_LIMIT`, `DUPLICATE_STEP_NAME`,
   `BAD_CODE`, `BAD_PREDECESSOR` (an unknown / repeated id or "after"
   step), `EMPTY_PREDECESSORS`, `SELF_REFERENCE`, `CYCLE` (a successor that
   is also a predecessor, or any cycle the engine's `project_workflow` finds
   over the project's DAG), `BAD_WEEKS`, `LAB_HOLD_NOT_LAB`,
   `LAB_HOLD_RANGE`, `CHAMBERS_NOT_LAB`, `CHAMBER_NOT_IN_REGION`,
   `PROJECT_STEP_NO_CHAMBER`, and on edit `PROJECT_STEP_HAS_PROGRESS` /
   `PROJECT_STEP_HAS_HELPERS`. 404 `PROJECT_STEP_NOT_FOUND` for an id that
   is not a live project-only step of the project.
3. **Writes** (R69-5 / R69-9): the project's later rows shift ±1 (one
   statement per slot, so UNIQUE `(project_id, sequence_order)` never
   breaks); no other field of any other row is written on an add.
4. **Stale and audit**: `schedule_stale` for a schedulable project; one
   `project_step.add` / `.update` / `.remove` audit row (entity `Project`,
   the project's hub). The router then recalculates (ADR 0015 lifecycle).

The engine input (`services.schedule_persistence.project_extras`) carries
the live project-only steps as `ProjectInput.extra_steps` with the
project's row order; the lead-time table is never read for them.

No financial field is read or written here.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from fastapi import status
from sqlalchemy import any_, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from api.errors import HTTP_422, CodedHTTPException
from models.audit import AuditLogEntry
from models.chamber import Chamber
from models.enums import NON_SCHEDULABLE_STATUSES, WorkflowStepKind, WorkflowStepStatus
from models.hub import Hub
from models.project import Project, workflow_id_for_hub
from models.project_step_helper import ProjectStepHelper
from models.workflow import (
    GLOBAL_TEMPLATE,
    ProjectWorkflowStep,
    Workflow,
    WorkflowStepTemplate,
)
from scheduling.project_steps import MAX_PROJECT_STEPS, project_workflow
from scheduling.types import ProjectInput, ProjectStepInput
from scheduling.types import WorkflowStepTemplate as SchedTemplate
from scheduling.workflow import build_workflows
from schemas.project_only_steps import (
    ProjectStepCreate,
    ProjectStepRead,
    ProjectStepsRead,
    ProjectStepUpdate,
)
from schemas.workflow_templates import WEEKS_MAX, WEEKS_MIN
from services.passed_steps import live_passed_step_ids
from services.project_step_helpers import delete_step_helpers
from services.template_apply import lock_projects
from services.workflow_step_add import CODE_PATTERN, derive_code

AUDIT_ADD = "project_step.add"
AUDIT_UPDATE = "project_step.update"
AUDIT_REMOVE = "project_step.remove"

PROJECT_STEP_LIMIT = "PROJECT_STEP_LIMIT"
PROJECT_STEP_NOT_FOUND = "PROJECT_STEP_NOT_FOUND"
DUPLICATE_STEP_NAME = "DUPLICATE_STEP_NAME"
BAD_CODE = "BAD_CODE"
BAD_PREDECESSOR = "BAD_PREDECESSOR"
EMPTY_PREDECESSORS = "EMPTY_PREDECESSORS"
SELF_REFERENCE = "SELF_REFERENCE"
CYCLE = "CYCLE"
BAD_WEEKS = "BAD_WEEKS"
LAB_HOLD_NOT_LAB = "LAB_HOLD_NOT_LAB"
LAB_HOLD_RANGE = "LAB_HOLD_RANGE"
CHAMBERS_NOT_LAB = "CHAMBERS_NOT_LAB"
CHAMBER_NOT_IN_REGION = "CHAMBER_NOT_IN_REGION"
PROJECT_STEP_NO_CHAMBER = "PROJECT_STEP_NO_CHAMBER"
PROJECT_STEP_HAS_PROGRESS = "PROJECT_STEP_HAS_PROGRESS"
PROJECT_STEP_HAS_HELPERS = "PROJECT_STEP_HAS_HELPERS"
PROJECT_STEPS_PRESENT = "PROJECT_STEPS_PRESENT"

WARN_WILL_BE_PASSED = "will_be_passed"
WARN_SKIPPED_CERT_OFF = "skipped_certification_off"
WARN_MOVES_PLAN = "moves_plan"

#: A stand-in id for the DAG check before the sequence is read (a real id is
#: only taken once every check passed, so a refused add burns none).
_CHECK_ID = "PS-9999999"


def _error(code: str, detail: str) -> CodedHTTPException:
    return CodedHTTPException(HTTP_422, code, detail)


def not_found() -> CodedHTTPException:
    return CodedHTTPException(
        status.HTTP_404_NOT_FOUND,
        PROJECT_STEP_NOT_FOUND,
        "This is not a project-only step of the project.",
    )


# --- Reads ------------------------------------------------------------------------------


def live_ps_filter(project_id: uuid.UUID) -> Any:
    return (
        WorkflowStepTemplate.project_id == project_id,
        WorkflowStepTemplate.removed_at.is_(None),
    )


async def live_project_step_count(db: AsyncSession, project_id: uuid.UUID) -> int:
    """R69-10: the project's live project-only steps."""

    return int(
        (
            await db.execute(
                select(func.count())
                .select_from(WorkflowStepTemplate)
                .where(*live_ps_filter(project_id))
            )
        ).scalar_one()
    )


@dataclass
class ProjectGraph:
    """One project's steps: the workflow's templates, its live project-only
    templates and its live rows."""

    project: Project
    workflow_id: str
    lab_region: Any
    globals: dict[str, WorkflowStepTemplate]
    own: dict[str, WorkflowStepTemplate]
    rows: dict[str, ProjectWorkflowStep]

    @property
    def step_ids(self) -> set[str]:
        return set(self.globals) | set(self.own)

    def template(self, step_id: str) -> WorkflowStepTemplate:
        return self.own.get(step_id) or self.globals[step_id]

    def ordered_ids(self) -> list[str]:
        """Every step of the project in its row order."""

        return [
            r.step_template_id
            for r in sorted(self.rows.values(), key=lambda r: (r.sequence_order, str(r.id)))
            if r.step_template_id in self.step_ids
        ]

    def project_predecessors(self) -> dict[str, list[str]]:
        """R69-6: the project's DAG, predecessors by step id."""

        out = {sid: list(t.predecessor_ids or []) for sid, t in self.globals.items()}
        for sid, t in self.own.items():
            out[sid] = list(t.predecessor_ids or [])
        for sid, t in sorted(self.own.items()):
            for q in t.successor_ids or []:
                if q in out and sid not in out[q]:
                    out[q].append(sid)
        return out

    def project_successors(self, step_id: str) -> list[str]:
        """R69-6: the steps of the project that wait for the project-only
        step `step_id` (P67-69-R02): its own `successor_ids`, then every
        other project-only step whose own `predecessor_ids` name it, in row
        order. A global step never names a project-only step."""

        t = self.own[step_id]
        out = list(t.successor_ids or [])
        for sid in self.ordered_ids():
            other = self.own.get(sid)
            if (
                other is not None
                and sid != step_id
                and step_id in (other.predecessor_ids or [])
                and sid not in out
            ):
                out.append(sid)
        return out


async def load_graph(db: AsyncSession, project: Project) -> ProjectGraph:
    hub = (await db.execute(select(Hub).where(Hub.id == project.hub_id))).scalar_one()
    workflow_id = workflow_id_for_hub(hub.is_oem)
    globals_ = {
        t.id: t
        for t in (
            await db.execute(
                select(WorkflowStepTemplate)
                .where(WorkflowStepTemplate.workflow_id == workflow_id, GLOBAL_TEMPLATE)
                .execution_options(populate_existing=True)
            )
        ).scalars()
    }
    own = {
        t.id: t
        for t in (
            await db.execute(
                select(WorkflowStepTemplate)
                .where(*live_ps_filter(project.id))
                .execution_options(populate_existing=True)
            )
        ).scalars()
    }
    rows = {
        r.step_template_id: r
        for r in (
            await db.execute(
                select(ProjectWorkflowStep)
                .where(ProjectWorkflowStep.project_id == project.id)
                .execution_options(populate_existing=True)
            )
        ).scalars()
    }
    return ProjectGraph(
        project=project,
        workflow_id=workflow_id,
        lab_region=hub.lab_region,
        globals=globals_,
        own=own,
        rows=rows,
    )


def _sched_template(t: WorkflowStepTemplate, **overrides: Any) -> SchedTemplate:
    data: dict[str, Any] = {
        "workflow_id": t.workflow_id,
        "step_id": t.id,
        "code": t.code,
        "name": t.name,
        "kind": t.kind.value,
        "sequence_order": t.sequence_order,
        "predecessor_ids": tuple(t.predecessor_ids or ()),
    }
    data.update(overrides)
    return SchedTemplate(**data)


def dag_error(
    workflow_id: str,
    global_templates: Sequence[SchedTemplate],
    own: Iterable[ProjectStepInput],
    order: Sequence[str],
) -> str | None:
    """The engine's own check of one project's DAG and row order
    (`scheduling.project_steps.project_workflow`): None when valid, else the
    message. A global DAG that does not build is reported as is."""

    extra = tuple(sorted(own, key=lambda s: s.step_id))
    if not extra:
        return None
    try:
        workflow = build_workflows(tuple(global_templates))[workflow_id]
    except (ValueError, KeyError) as exc:
        return str(exc)
    probe = ProjectInput(
        project_id="",
        name="",
        hub="",
        status="In Queue",
        category=None,
        priority=None,
        frozen=False,
        leader_engineer_id=None,
        workflow_id=workflow_id,
        extra_steps=extra,
        step_order=tuple(order),
    )
    _wf, error = project_workflow(probe, workflow)
    return error


def own_input(t: WorkflowStepTemplate, **overrides: Any) -> ProjectStepInput:
    data: dict[str, Any] = {
        "step_id": t.id,
        "code": t.code,
        "kind": t.kind.value,
        "predecessor_ids": tuple(t.predecessor_ids or ()),
        "successor_ids": tuple(t.successor_ids or ()),
        "chamber_ids": tuple(str(c) for c in (t.chamber_ids or ())),
    }
    data.update(overrides)
    return ProjectStepInput(**data)


def step_read(graph: ProjectGraph, step_id: str) -> ProjectStepRead:
    t = graph.template(step_id)
    row = graph.rows.get(step_id)
    own = step_id in graph.own
    preds = graph.project_predecessors().get(step_id, [])
    return ProjectStepRead(
        step_id=step_id,
        code=t.code,
        name=t.name,
        kind=t.kind,
        sequence_order=row.sequence_order if row is not None else t.sequence_order,
        is_project_step=own,
        predecessor_ids=list(preds),
        successor_ids=graph.project_successors(step_id) if own else [],
        chamber_ids=[uuid.UUID(str(c)) for c in (t.chamber_ids or [])] if own else [],
        weeks=row.plan_weeks if row is not None else 0,
        lab_hold_weeks=row.plan_lab_hold_weeks if row is not None else None,
        status=row.status.value if row is not None else WorkflowStepStatus.NOT_STARTED.value,
        step_excluded=bool(row.excluded) if row is not None else False,
    )


def steps_read(graph: ProjectGraph) -> ProjectStepsRead:
    return ProjectStepsRead(
        project_id=graph.project.id,
        workflow_id=graph.workflow_id,
        steps=[step_read(graph, sid) for sid in graph.ordered_ids()],
        project_step_count=len(graph.own),
        project_step_limit=MAX_PROJECT_STEPS,
    )


# --- Shared checks ----------------------------------------------------------------------


def _check_name(graph: ProjectGraph, name: str, *, self_id: str | None) -> None:
    taken = {
        t.name.strip().casefold()
        for sid, t in (*graph.globals.items(), *graph.own.items())
        if sid != self_id
    }
    if name.casefold() in taken:
        raise _error(DUPLICATE_STEP_NAME, f"This project already has a step named {name!r}.")


def _check_code(code: str) -> None:
    if not CODE_PATTERN.match(code):
        raise _error(
            BAD_CODE,
            "code must be an upper-case letter followed by up to 29 upper-case letters, "
            "digits or underscores",
        )


def _check_refs(graph: ProjectGraph, refs: Sequence[str], what: str, self_id: str) -> None:
    if self_id in refs:
        raise _error(SELF_REFERENCE, f"step {self_id!r} would reference itself")
    if len(refs) != len(set(refs)):
        raise _error(BAD_PREDECESSOR, f"{what} repeat a step")
    unknown = [r for r in refs if r not in graph.step_ids]
    if unknown:
        raise _error(BAD_PREDECESSOR, f"{what} {unknown} are not steps of this project")


def _check_weeks(
    kind: str, weeks: int, hold: int | None, chamber_ids: Sequence[uuid.UUID]
) -> None:
    if not WEEKS_MIN <= weeks <= WEEKS_MAX:
        raise _error(BAD_WEEKS, f"weeks must be {WEEKS_MIN}..{WEEKS_MAX}")
    if hold is not None and kind != "lab":
        raise _error(LAB_HOLD_NOT_LAB, "room weeks can only be given for a lab step")
    if hold is not None and not 0 <= hold <= weeks:
        raise _error(LAB_HOLD_RANGE, "room weeks must be 0..the step's weeks")
    if chamber_ids and kind != "lab":
        raise _error(CHAMBERS_NOT_LAB, "chambers can only be given for a lab step")
    if kind == "lab" and weeks > 0 and hold != 0 and not chamber_ids:
        raise _error(
            PROJECT_STEP_NO_CHAMBER,
            "A lab step with weeks needs at least one chamber of the project's lab region.",
        )


async def _check_chambers(
    db: AsyncSession, graph: ProjectGraph, chamber_ids: Sequence[uuid.UUID]
) -> None:
    if not chamber_ids:
        return
    if len(set(chamber_ids)) != len(chamber_ids):
        raise _error(CHAMBER_NOT_IN_REGION, "chamber_ids repeat a chamber")
    found = {
        cid: region
        for cid, region in (
            await db.execute(
                select(Chamber.id, Chamber.lab_region).where(Chamber.id.in_(list(chamber_ids)))
            )
        ).all()
    }
    bad = [str(c) for c in chamber_ids if found.get(c) != graph.lab_region]
    if bad:
        raise _error(
            CHAMBER_NOT_IN_REGION,
            f"chambers {bad} are not chambers of the project's lab region",
        )


def _check_dag(
    graph: ProjectGraph,
    own: Mapping[str, ProjectStepInput],
    order: Sequence[str],
) -> None:
    error = dag_error(
        graph.workflow_id,
        [_sched_template(t) for t in graph.globals.values()],
        own.values(),
        order,
    )
    if error is not None:
        raise _error(CYCLE, error)


def _warnings(
    graph: ProjectGraph, step_id: str, *, default_precedence: bool
) -> list[str]:
    """R69-3 (as ruled): `will_be_passed` (R63-1 on the current input),
    `skipped_certification_off` (R62-2), `moves_plan` (weeks > 0 or a
    non-default precedence)."""

    out: list[str] = []
    row = graph.rows.get(step_id)
    t = graph.own[step_id]
    if row is None:
        return out
    kinds = {sid: graph.template(sid).kind for sid in graph.step_ids}
    passed = live_passed_step_ids(
        graph.project,
        [r for r in graph.rows.values() if r.step_template_id in graph.step_ids],
        kinds=kinds,
        predecessors=graph.project_predecessors(),
    )
    if step_id in passed:
        out.append(WARN_WILL_BE_PASSED)
    if (
        t.kind == WorkflowStepKind.LAB
        and not graph.project.certification_testing_required
        and row.plan_lab_hold_weeks is None
        and row.plan_weeks > 0
    ):
        out.append(WARN_SKIPPED_CERT_OFF)
    if row.plan_weeks > 0 or not default_precedence:
        out.append(WARN_MOVES_PLAN)
    return out


async def _shift_rows(
    db: AsyncSession, project_id: uuid.UUID, *, from_seq: int, delta: int, max_seq: int
) -> None:
    """Shift the project's rows with `sequence_order >= from_seq` by `delta`
    (±1), one slot per statement, in the order that never collides."""

    seqs = range(max_seq, from_seq - 1, -1) if delta > 0 else range(from_seq, max_seq + 1)
    for k in seqs:
        await db.execute(
            update(ProjectWorkflowStep)
            .where(
                ProjectWorkflowStep.project_id == project_id,
                ProjectWorkflowStep.sequence_order == k,
            )
            .values(sequence_order=k + delta)
            .execution_options(synchronize_session=False)
        )


async def _lock(db: AsyncSession, project: Project) -> ProjectGraph:
    """Workflow row `FOR SHARE`, then the project row `FOR UPDATE`, then a
    fresh read of the graph."""

    hub_is_oem = (
        await db.execute(select(Hub.is_oem).where(Hub.id == project.hub_id))
    ).scalar_one()
    await db.execute(
        select(Workflow.id)
        .where(Workflow.id == workflow_id_for_hub(hub_is_oem))
        .with_for_update(read=True)
    )
    await lock_projects(db, [project.id])
    await db.refresh(project)
    return await load_graph(db, project)


def _mark_stale(project: Project) -> None:
    if project.status not in NON_SCHEDULABLE_STATUSES:
        project.schedule_stale = True


def _audit_step(graph: ProjectGraph, step_id: str) -> dict[str, Any]:
    r = step_read(graph, step_id)
    return {
        "step_id": r.step_id,
        "code": r.code,
        "name": r.name,
        "kind": r.kind.value,
        "sequence_order": r.sequence_order,
        "predecessor_ids": r.predecessor_ids,
        "successor_ids": r.successor_ids,
        "chamber_ids": [str(c) for c in r.chamber_ids],
        "weeks": r.weeks,
        "lab_hold_weeks": r.lab_hold_weeks,
    }


def _audit(
    db: AsyncSession,
    project: Project,
    action: str,
    actor: uuid.UUID | None,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
) -> None:
    db.add(
        AuditLogEntry(
            actor_user_id=actor,
            action=action,
            entity_type="Project",
            entity_id=str(project.id),
            hub_id=project.hub_id,
            before_state=before,
            after_state=after,
        )
    )


@dataclass(frozen=True)
class StepWriteResult:
    graph: ProjectGraph
    step_id: str | None
    warnings: list[str]


# --- Add (R69-1 … R69-7) ----------------------------------------------------------------


async def add_project_step(
    db: AsyncSession, project: Project, body: ProjectStepCreate, *, actor: uuid.UUID | None
) -> StepWriteResult:
    graph = await _lock(db, project)

    if len(graph.own) >= MAX_PROJECT_STEPS:
        raise _error(
            PROJECT_STEP_LIMIT,
            f"A project can have at most {MAX_PROJECT_STEPS} project-only steps.",
        )
    name = body.name
    _check_name(graph, name, self_id=None)
    code = derive_code(name) if body.code is None else body.code
    _check_code(code)
    after_id = body.insert_after_step_id
    after_row = graph.rows.get(after_id)
    if after_id not in graph.step_ids or after_row is None:
        raise _error(
            BAD_PREDECESSOR,
            f"insert_after_step_id {after_id!r} is not a step of this project",
        )
    project_preds = graph.project_predecessors()
    default_preds = [after_id]
    default_succs = [
        sid for sid in graph.ordered_ids() if after_id in project_preds.get(sid, [])
    ]
    preds = list(body.predecessor_ids) if body.predecessor_ids is not None else default_preds
    succs = list(body.successor_ids) if body.successor_ids is not None else default_succs
    if not preds:
        raise _error(EMPTY_PREDECESSORS, "predecessor_ids may not be empty")
    _check_refs(graph, preds, "predecessor_ids", _CHECK_ID)
    _check_refs(graph, succs, "successor_ids", _CHECK_ID)
    both = sorted(set(preds) & set(succs))
    if both:
        raise _error(CYCLE, f"step(s) {both} cannot be both a predecessor and a successor")
    chamber_ids = list(body.chamber_ids or [])
    _check_weeks(body.kind, body.weeks, body.lab_hold_weeks, chamber_ids)
    await _check_chambers(db, graph, chamber_ids)

    new_seq = after_row.sequence_order + 1
    order = graph.ordered_ids()
    order.insert(order.index(after_id) + 1, _CHECK_ID)
    own = {sid: own_input(t) for sid, t in graph.own.items()}
    own[_CHECK_ID] = ProjectStepInput(
        step_id=_CHECK_ID,
        code=code,
        kind=body.kind,
        predecessor_ids=tuple(preds),
        successor_ids=tuple(succs),
        chamber_ids=tuple(str(c) for c in chamber_ids),
    )
    _check_dag(graph, own, order)

    # Writes. The id is taken only now: a refused add burns none.
    n = int((await db.execute(select(func.nextval("project_step_id_seq")))).scalar_one())
    new_id = f"PS-{n}"
    max_seq = max(r.sequence_order for r in graph.rows.values())
    await _shift_rows(db, project.id, from_seq=new_seq, delta=1, max_seq=max_seq)
    db.add(
        WorkflowStepTemplate(
            id=new_id,
            workflow_id=graph.workflow_id,
            project_id=project.id,
            code=code,
            name=name,
            kind=WorkflowStepKind(body.kind),
            sequence_order=new_seq,
            predecessor_ids=list(preds),
            successor_ids=list(succs),
            chamber_ids=[str(c) for c in chamber_ids] if body.kind == "lab" else None,
        )
    )
    await db.flush()
    db.add(
        ProjectWorkflowStep(
            project_id=project.id,
            step_template_id=new_id,
            sequence_order=new_seq,
            duration_weeks=0,
            plan_weeks=body.weeks,
            plan_gap_weeks=0,
            plan_lab_hold_weeks=body.lab_hold_weeks if body.kind == "lab" else None,
            status=WorkflowStepStatus.NOT_STARTED,
            percent_complete=0,
            excluded=False,
        )
    )
    _mark_stale(project)
    await db.flush()
    graph = await load_graph(db, project)
    _audit(
        db,
        project,
        AUDIT_ADD,
        actor,
        None,
        {
            "step": _audit_step(graph, new_id),
            "insert_after_step_id": after_id,
            "project_id": str(project.id),
        },
    )
    warnings = _warnings(
        graph,
        new_id,
        default_precedence=preds == default_preds and succs == default_succs,
    )
    return StepWriteResult(graph=graph, step_id=new_id, warnings=warnings)


# --- Edit (R69-8) -----------------------------------------------------------------------


def _has_progress(row: ProjectWorkflowStep | None) -> bool:
    return row is not None and (
        row.status != WorkflowStepStatus.NOT_STARTED
        or row.percent_complete > 0
        or row.actual_start_week is not None
        or row.actual_end_week is not None
    )


@dataclass(frozen=True)
class _EdgePlan:
    """The stored lists after an edit (P67-69-R02): the edited step's own
    `predecessor_ids` / `successor_ids`, and the other project-only steps
    whose lists change, by id -> (predecessor_ids, successor_ids)."""

    own_preds: list[str]
    own_succs: list[str]
    others: dict[str, tuple[list[str], list[str]]]


def _edge_plan(
    graph: ProjectGraph,
    step_id: str,
    *,
    preds: Sequence[str],
    succs: Sequence[str],
    preds_sent: bool,
    succs_sent: bool,
) -> _EdgePlan:
    """R69-6 / R69-8 (P67-69-R02): a sent `predecessor_ids` is the step's
    full predecessor set and a sent `successor_ids` its full successor set.

    - Another project-only step p with this step in its `successor_ids` but
      not in the sent predecessors loses it from `successor_ids`.
    - Another project-only step q naming this step in its `predecessor_ids`
      but not in the sent successors loses it from `predecessor_ids`. If q
      would keep no predecessor of its own, it takes the other steps that
      still list q as a successor (the same DAG); with none, 422
      `EMPTY_PREDECESSORS`.
    - The edited step stores the sent lists minus the edges the other steps
      still express (never an empty predecessor list: the engine needs one).
    """

    others = {
        sid: (list(x.predecessor_ids or []), list(x.successor_ids or []))
        for sid, x in graph.own.items()
        if sid != step_id
    }
    if preds_sent:
        for p, (_p_preds, p_succs) in others.items():
            if step_id in p_succs and p not in preds:
                p_succs.remove(step_id)
    if succs_sent:
        for q, (q_preds, _q_succs) in others.items():
            if step_id in q_preds and q not in succs:
                q_preds.remove(step_id)
        for q, (q_preds, _q_succs) in others.items():
            if q_preds or q not in graph.own or not graph.own[q].predecessor_ids:
                continue
            listed_by = [p for p in graph.ordered_ids() if p in others and q in others[p][1]]
            if not listed_by:
                raise _error(
                    EMPTY_PREDECESSORS,
                    f"step {q!r} would be left with no predecessor; give it another "
                    "predecessor first",
                )
            q_preds.extend(listed_by)

    if preds_sent:
        elsewhere = {p for p, (_pp, p_succs) in others.items() if step_id in p_succs}
        own_preds = [p for p in preds if p not in elsewhere] or list(preds)
    else:
        own_preds = list(graph.own[step_id].predecessor_ids or [])
    if succs_sent:
        elsewhere = {q for q, (q_preds, _qs) in others.items() if step_id in q_preds}
        own_succs = [q for q in succs if q not in elsewhere]
    else:
        own_succs = list(graph.own[step_id].successor_ids or [])

    changed = {
        sid: lists
        for sid, lists in others.items()
        if lists
        != (
            list(graph.own[sid].predecessor_ids or []),
            list(graph.own[sid].successor_ids or []),
        )
    }
    return _EdgePlan(own_preds=own_preds, own_succs=own_succs, others=changed)


async def update_project_step(
    db: AsyncSession,
    project: Project,
    step_id: str,
    body: ProjectStepUpdate,
    *,
    actor: uuid.UUID | None,
) -> StepWriteResult:
    graph = await _lock(db, project)
    t = graph.own.get(step_id)
    row = graph.rows.get(step_id)
    if t is None or row is None:
        raise not_found()
    sent = body.model_fields_set
    before = _audit_step(graph, step_id)

    name = body.name if "name" in sent and body.name is not None else t.name
    if "name" in sent and body.name is not None:
        _check_name(graph, name, self_id=step_id)
    code = t.code
    if "code" in sent:
        code = derive_code(name) if body.code is None else body.code
        _check_code(code)
    kind = body.kind if "kind" in sent and body.kind is not None else t.kind.value
    if kind != t.kind.value:
        if _has_progress(row):
            raise _error(
                PROJECT_STEP_HAS_PROGRESS,
                "The kind of a step with progress cannot be changed.",
            )
        has_helpers = (
            await db.execute(
                select(func.count())
                .select_from(ProjectStepHelper)
                .where(
                    ProjectStepHelper.project_id == project.id,
                    ProjectStepHelper.step_id == step_id,
                )
            )
        ).scalar_one()
        if t.kind == WorkflowStepKind.DESIGN and has_helpers:
            raise _error(
                PROJECT_STEP_HAS_HELPERS,
                "Remove this step's helpers before changing it away from design.",
            )
    # P67-69-R02: a sent list is the step's FULL R69-6 set, wherever each
    # edge is stored (this step's own list or the other project-only step's).
    preds_sent = "predecessor_ids" in sent and body.predecessor_ids is not None
    succs_sent = "successor_ids" in sent and body.successor_ids is not None
    preds = (
        list(body.predecessor_ids or [])
        if preds_sent
        else list(graph.project_predecessors().get(step_id, []))
    )
    succs = list(body.successor_ids or []) if succs_sent else graph.project_successors(step_id)
    if not preds:
        raise _error(EMPTY_PREDECESSORS, "predecessor_ids may not be empty")
    _check_refs(graph, preds, "predecessor_ids", step_id)
    _check_refs(graph, succs, "successor_ids", step_id)
    both = sorted(set(preds) & set(succs))
    if both:
        raise _error(CYCLE, f"step(s) {both} cannot be both a predecessor and a successor")
    weeks = body.weeks if "weeks" in sent and body.weeks is not None else row.plan_weeks
    if kind != "lab":
        hold: int | None = None
        if "lab_hold_weeks" in sent and body.lab_hold_weeks is not None:
            raise _error(LAB_HOLD_NOT_LAB, "room weeks can only be given for a lab step")
    else:
        hold = body.lab_hold_weeks if "lab_hold_weeks" in sent else row.plan_lab_hold_weeks
    if "chamber_ids" in sent:
        chamber_ids = list(body.chamber_ids or [])
    else:
        chamber_ids = [uuid.UUID(str(c)) for c in (t.chamber_ids or [])] if kind == "lab" else []
    _check_weeks(kind, weeks, hold, chamber_ids)
    await _check_chambers(db, graph, chamber_ids)
    plan = _edge_plan(
        graph, step_id, preds=preds, succs=succs, preds_sent=preds_sent, succs_sent=succs_sent
    )
    own = {sid: own_input(x) for sid, x in graph.own.items()}
    for sid, (o_preds, o_succs) in plan.others.items():
        own[sid] = own_input(
            graph.own[sid], predecessor_ids=tuple(o_preds), successor_ids=tuple(o_succs)
        )
    own[step_id] = own_input(
        t,
        code=code,
        kind=kind,
        predecessor_ids=tuple(plan.own_preds),
        successor_ids=tuple(plan.own_succs),
        chamber_ids=tuple(str(c) for c in chamber_ids),
    )
    _check_dag(graph, own, graph.ordered_ids())

    others_before = {
        sid: {
            "predecessor_ids": list(graph.own[sid].predecessor_ids or []),
            "successor_ids": list(graph.own[sid].successor_ids or []),
        }
        for sid in sorted(plan.others)
    }
    others_after = {
        sid: {"predecessor_ids": list(o_preds), "successor_ids": list(o_succs)}
        for sid, (o_preds, o_succs) in sorted(plan.others.items())
    }
    now = datetime.now(UTC)
    for sid, (o_preds, o_succs) in plan.others.items():
        other = graph.own[sid]
        other.predecessor_ids = list(o_preds)
        other.successor_ids = list(o_succs)
        other.updated_at = now
    t.name = name
    t.code = code
    t.kind = WorkflowStepKind(kind)
    t.predecessor_ids = list(plan.own_preds)
    t.successor_ids = list(plan.own_succs)
    t.chamber_ids = [str(c) for c in chamber_ids] if kind == "lab" else None
    # Both before the flush, so the I65 CHECK sees the final pair.
    row.plan_weeks = weeks
    row.plan_lab_hold_weeks = hold
    _mark_stale(project)
    await db.flush()
    graph = await load_graph(db, project)
    after = _audit_step(graph, step_id)
    _audit(
        db,
        project,
        AUDIT_UPDATE,
        actor,
        {"step": before, "project_id": str(project.id), "other_steps": others_before},
        {"step": after, "project_id": str(project.id), "other_steps": others_after},
    )
    warnings = _warnings(graph, step_id, default_precedence=True)
    if (
        plan.others
        or after["predecessor_ids"] != before["predecessor_ids"]
        or after["successor_ids"] != before["successor_ids"]
    ):
        if WARN_MOVES_PLAN not in warnings:
            warnings.append(WARN_MOVES_PLAN)
    return StepWriteResult(graph=graph, step_id=step_id, warnings=warnings)


# --- Remove (R69-9) ---------------------------------------------------------------------


async def remove_project_step(
    db: AsyncSession, project: Project, step_id: str, *, actor: uuid.UUID | None
) -> StepWriteResult:
    graph = await _lock(db, project)
    t = graph.own.get(step_id)
    row = graph.rows.get(step_id)
    if t is None:
        raise not_found()
    before = _audit_step(graph, step_id)
    before["progress"] = (
        {
            "status": row.status.value,
            "percent_complete": row.percent_complete,
            "actual_start_week": row.actual_start_week,
            "actual_end_week": row.actual_end_week,
            "manual_start_week": row.manual_start_week,
            "manual_end_week": row.manual_end_week,
            "step_excluded": row.excluded,
        }
        if row is not None
        else None
    )
    # R69-9: bridge with the removed step's R69-6 predecessors (its own
    # list plus the other project-only steps listing it as a successor), for
    # every project-only step that waited for it (its own predecessors name
    # it, or it is in the removed step's successor_ids).
    removed_preds = graph.project_predecessors().get(step_id, [])
    removed_succs = set(t.successor_ids or [])
    bridged: dict[str, list[str]] = {}
    for sid, other in sorted(graph.own.items()):
        if sid == step_id:
            continue
        changed = False
        preds = list(other.predecessor_ids or [])
        if step_id not in preds and sid in removed_succs:
            preds.append(step_id)
        if step_id in preds:
            new_preds: list[str] = []
            for p in preds:
                for q in removed_preds if p == step_id else [p]:
                    if q not in new_preds and q != sid:
                        new_preds.append(q)
            other.predecessor_ids = new_preds
            bridged[sid] = new_preds
            changed = True
        succs = list(other.successor_ids or [])
        if step_id in succs:
            other.successor_ids = [q for q in succs if q != step_id]
            changed = True
        if changed:
            other.updated_at = datetime.now(UTC)
    removed_helpers = await delete_step_helpers(db, project.id, step_id)
    seq = row.sequence_order if row is not None else None
    if row is not None:
        await db.delete(row)
        await db.flush()
    if seq is not None:
        max_seq = max((r.sequence_order for r in graph.rows.values()), default=seq)
        await _shift_rows(db, project.id, from_seq=seq + 1, delta=-1, max_seq=max_seq)
    t.removed_at = datetime.now(UTC)
    # R69-9 (as ruled): a removed id is never a chamber stage. The chamber
    # validator never lets a project-only id in, so this matches no row.
    await db.execute(
        update(Chamber)
        .where(any_(Chamber.allowed_stages) == step_id)
        .values(allowed_stages=func.array_remove(Chamber.allowed_stages, step_id))
        .execution_options(synchronize_session=False)
    )
    _mark_stale(project)
    await db.flush()
    graph = await load_graph(db, project)
    _audit(
        db,
        project,
        AUDIT_REMOVE,
        actor,
        {"step": before, "project_id": str(project.id)},
        {
            "step_id": step_id,
            "project_id": str(project.id),
            "removed": True,
            "bridged_predecessors": bridged,
            "helpers_removed": removed_helpers,
        },
    )
    return StepWriteResult(graph=graph, step_id=None, warnings=[])


# --- Global edits (R69-6 as ruled; R64-4 amended) ---------------------------------------


async def projects_with_live_steps(db: AsyncSession, workflow_id: str) -> list[uuid.UUID]:
    """Projects of `workflow_id` with a live project-only step, by id."""

    found = (
        await db.execute(
            select(WorkflowStepTemplate.project_id).where(
                WorkflowStepTemplate.workflow_id == workflow_id,
                WorkflowStepTemplate.project_id.is_not(None),
                WorkflowStepTemplate.removed_at.is_(None),
            )
        )
    ).scalars()
    return sorted({pid for pid in found if pid is not None})


async def check_projects_dag(
    db: AsyncSession,
    workflow_id: str,
    proposed: Sequence[SchedTemplate],
    *,
    inserted_after: tuple[str, str] | None = None,
) -> None:
    """R69-6 (as ruled): a Workflow Settings precedence edit or a
    workflow-wide add re-checks the DAG of every project of the workflow
    with live project-only steps over the PROPOSED workflow (422 `CYCLE`
    naming the project). `inserted_after = (new_id, after_id)` places a
    workflow-wide add's new step right after the project's row of
    `after_id` (R64-4 amended)."""

    project_ids = await projects_with_live_steps(db, workflow_id)
    if not project_ids:
        return
    names = dict(
        (await db.execute(select(Project.id, Project.name).where(Project.id.in_(project_ids))))
        .tuples()
        .all()
    )
    own_rows = (
        (
            await db.execute(
                select(WorkflowStepTemplate).where(
                    WorkflowStepTemplate.project_id.in_(project_ids),
                    WorkflowStepTemplate.removed_at.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    own_by_project: dict[uuid.UUID, list[WorkflowStepTemplate]] = {}
    for t in own_rows:
        if t.project_id is not None:
            own_by_project.setdefault(t.project_id, []).append(t)
    rows_by_project: dict[uuid.UUID, list[tuple[int, str]]] = {}
    for pid, sid, seq in (
        await db.execute(
            select(
                ProjectWorkflowStep.project_id,
                ProjectWorkflowStep.step_template_id,
                ProjectWorkflowStep.sequence_order,
            ).where(ProjectWorkflowStep.project_id.in_(project_ids))
        )
    ).all():
        rows_by_project.setdefault(pid, []).append((seq, sid))
    for pid in project_ids:
        order = [sid for _seq, sid in sorted(rows_by_project.get(pid, []))]
        if inserted_after is not None:
            new_id, after_id = inserted_after
            if after_id in order:
                order.insert(order.index(after_id) + 1, new_id)
        error = dag_error(
            workflow_id,
            proposed,
            [own_input(t) for t in own_by_project.get(pid, [])],
            order,
        )
        if error is not None:
            raise _error(
                CYCLE,
                f"Project {names.get(pid, str(pid))!r} has project-only steps that this "
                f"change would break: {error}",
            )


async def insert_workflow_step_rows(
    db: AsyncSession,
    project_ids: Sequence[uuid.UUID],
    *,
    new_id: str,
    after_id: str,
) -> None:
    """R64-4 (amended by R69-5 as ruled): a workflow-wide add inserts each
    listed project's 0-week copy right after THAT project's row of
    `after_id`, and shifts every later row of the project (project-only rows
    included) by +1. For a project whose rows follow the template order this
    is the same slot as the template's."""

    for pid in project_ids:
        rows = (
            await db.execute(
                select(ProjectWorkflowStep.step_template_id, ProjectWorkflowStep.sequence_order)
                .where(ProjectWorkflowStep.project_id == pid)
            )
        ).all()
        by_id = dict(rows)
        if not rows:
            continue
        max_seq = max(seq for _sid, seq in rows)
        new_seq = (by_id[after_id] + 1) if after_id in by_id else max_seq + 1
        await _shift_rows(db, pid, from_seq=new_seq, delta=1, max_seq=max_seq)
        db.add(
            ProjectWorkflowStep(
                project_id=pid,
                step_template_id=new_id,
                sequence_order=new_seq,
                duration_weeks=0,
                plan_weeks=0,
                plan_gap_weeks=0,
                plan_lab_hold_weeks=None,
                status=WorkflowStepStatus.NOT_STARTED,
                percent_complete=0,
                excluded=False,
            )
        )
    await db.flush()


__all__ = [
    "AUDIT_ADD",
    "AUDIT_REMOVE",
    "AUDIT_UPDATE",
    "PROJECT_STEPS_PRESENT",
    "add_project_step",
    "check_projects_dag",
    "insert_workflow_step_rows",
    "live_project_step_count",
    "load_graph",
    "projects_with_live_steps",
    "remove_project_step",
    "steps_read",
    "update_project_step",
]
