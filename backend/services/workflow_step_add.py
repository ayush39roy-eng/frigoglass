"""A Super Admin adds a step to a workflow (ADR 0073; DOMAIN_RULES "Added
workflow steps" R64-1 … R64-8, I69).

`add_workflow_step` runs inside the caller's transaction (the router
commits). In order:

1. **Locks**, the same order as the template apply (and the run's
   persistence): the band-rank advisory lock FIRST (5 s, else 503
   `BAND_RANK_BUSY`), then the workflow row `FOR UPDATE` (the steps PUT takes
   it too, so the two serialise and each re-reads the other's committed
   steps), then the workflow's category rows `FOR NO KEY UPDATE` (re-read
   after the lock until no code is unlocked, S64-1; as the apply: a
   registration or a category change waits on its `FOR SHARE` and then
   copies the new template, R64-8), then the template rows `FOR UPDATE`
   in id order, and, after validation, the workflow's projects `FOR UPDATE`
   in id order (`template_apply.lock_projects`, the R33-10 lock of the stage
   PATCH, the check-in and the apply).
2. **Validation** (422 codes, in the contract's order): `STEP_LIMIT`,
   `DUPLICATE_STEP_NAME`, `BAD_CODE`, `BAD_PREDECESSOR` (an unknown /
   cross-workflow / repeated reference, an unknown `insert_after_step_id`,
   or an empty predecessor list: the new step is never the first),
   `SELF_REFERENCE`, `CYCLE` (a successor that is also a predecessor, or any
   cycle `scheduling.workflow.build_workflows` finds over the resulting
   DAG), `UNKNOWN_CATEGORY`, `BAD_WEEKS`, `LAB_HOLD_NOT_LAB`,
   `LAB_HOLD_RANGE`.
3. **Writes** (R64-4 … R64-7): later steps' `sequence_order` +1 (template
   and every project's copies). The CHECK `sequence_order BETWEEN 1 AND 26`
   forbids a detour through negative values, so the shift moves one order
   value at a time from the highest down (`k -> k+1` for k = max … new);
   each statement lands on a slot the previous one emptied, so neither
   UNIQUE `(workflow_id, sequence_order)` nor `(project_id, sequence_order)`
   is ever violated. Then the template row, one `workflow_lead_times` row
   per category (weeks as given, gap 0, `effort_weight_weeks` 0, room weeks
   as given), the successors' predecessor lists, and one
   `ProjectWorkflowStep` per existing project of the workflow (any status):
   Not Started, `plan_weeks` 0, duration 0, no gap, no room weeks, not
   excluded, no actuals. No existing step's progress, length, gap, actual
   or pin is written.
4. **Stale and audit**: every schedulable project of the workflow is marked
   `schedule_stale`; no run is dispatched. One `workflow_step.add` audit row
   (no financial field: steps, categories and counts only).

The projects of a workflow are the projects that carry its step rows
(registration creates one row per template step, so that is every project
whose hub maps to the workflow).
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

import domain_constants as dc
from api.errors import HTTP_422, CodedHTTPException
from models.audit import AuditLogEntry
from models.category import Category
from models.enums import NON_SCHEDULABLE_STATUSES, WorkflowStepKind, WorkflowStepStatus
from models.project import Project
from models.workflow import (
    GLOBAL_TEMPLATE,
    ProjectWorkflowStep,
    Workflow,
    WorkflowLeadTime,
    WorkflowStepTemplate,
)
from scheduling.types import WorkflowStepTemplate as SchedWorkflowStepTemplate
from scheduling.workflow import build_workflows
from schemas.workflow_settings import AddStepRequest
from schemas.workflow_templates import WEEKS_MAX, WEEKS_MIN
from services.band_rank import lock_band_ranks
from services.schedule_stale import mark_projects_stale
from services.template_apply import lock_projects

AUDIT_ACTION = "workflow_step.add"

#: R64-3.
CODE_PATTERN = re.compile(r"^[A-Z][A-Z0-9_]{0,29}$")

STEP_LIMIT = "STEP_LIMIT"
DUPLICATE_STEP_NAME = "DUPLICATE_STEP_NAME"
BAD_CODE = "BAD_CODE"
BAD_PREDECESSOR = "BAD_PREDECESSOR"
SELF_REFERENCE = "SELF_REFERENCE"
CYCLE = "CYCLE"
UNKNOWN_CATEGORY = "UNKNOWN_CATEGORY"
BAD_WEEKS = "BAD_WEEKS"
LAB_HOLD_NOT_LAB = "LAB_HOLD_NOT_LAB"
LAB_HOLD_RANGE = "LAB_HOLD_RANGE"


def _error(code: str, detail: str) -> CodedHTTPException:
    return CodedHTTPException(HTTP_422, code, detail)


async def lock_workflow_categories(db: AsyncSession, workflow_id: str) -> dict[str, Category]:
    """The workflow's category rows `FOR NO KEY UPDATE` (code order, the
    template apply's lock), by code. S64-1: the lock is taken FIRST and the
    codes are read again AFTER it, until the read finds no unlocked code. An
    add-category (`services.category_admin.add_category`) locks every
    category row `FOR UPDATE` before it inserts, so once our lock is held it
    either committed already (the re-read, a new statement, sees its row and
    the next round locks it) or it waits for this transaction and then
    copies the new step's lead-time rows from its source. Every category of
    the workflow therefore gets a lead-time row for the added step."""

    while True:
        locked = {
            c.code: c
            for c in (
                await db.execute(
                    select(Category)
                    .where(Category.workflow_id == workflow_id)
                    .order_by(Category.code)
                    .with_for_update(key_share=True)
                    .execution_options(populate_existing=True)
                )
            ).scalars()
        }
        codes = set(
            (
                await db.execute(select(Category.code).where(Category.workflow_id == workflow_id))
            ).scalars()
        )
        if codes <= set(locked):
            return locked


@dataclass(frozen=True)
class AddStepResult:
    step_id: str
    projects_updated: int
    stale_count: int


def derive_code(name: str) -> str:
    """R64-3: the code when none is given: the name upper-cased, every run of
    other characters an underscore, at most 30 characters, starting with a
    letter (`S_` prefixed otherwise; `STEP` when nothing is left)."""

    code = re.sub(r"[^A-Z0-9]+", "_", name.upper()).strip("_")
    if not code:
        code = "STEP"
    if not code[0].isalpha():
        code = f"S_{code}"
    return code[:30].rstrip("_") or "STEP"


def next_step_id(workflow_id: str, step_ids: Sequence[str]) -> str | None:
    """R64-2: `{workflow}-{letter}`, the next letter after the workflow's
    highest; None after Z (`STEP_LIMIT`). Ids are never reused."""

    letters = [dc.step_letter_of(sid) for sid in step_ids]
    highest = max((dc.STEP_ID_LETTERS.index(x) for x in letters if x is not None), default=-1)
    if highest + 1 >= len(dc.STEP_ID_LETTERS):
        return None
    return f"{workflow_id}-{dc.STEP_ID_LETTERS[highest + 1]}"


def _check_refs(
    refs: Sequence[str], templates: Mapping[str, WorkflowStepTemplate], workflow_id: str, what: str
) -> None:
    if len(refs) != len(set(refs)):
        raise _error(BAD_PREDECESSOR, f"{what} repeat a step")
    unknown = [r for r in refs if r not in templates]
    if unknown:
        raise _error(
            BAD_PREDECESSOR,
            f"{what} {unknown} are not steps of workflow {workflow_id!r}",
        )


async def add_workflow_step(
    db: AsyncSession,
    workflow: Workflow,
    body: AddStepRequest,
    *,
    actor_user_id: uuid.UUID | None,
) -> AddStepResult:
    """See the module docstring. Flushes; the caller commits."""

    workflow_id = workflow.id

    # 1. Locks (band rank first; workflow; categories; templates).
    await lock_band_ranks(db)
    await db.execute(select(Workflow.id).where(Workflow.id == workflow_id).with_for_update())
    categories = await lock_workflow_categories(db, workflow_id)
    templates = {
        t.id: t
        for t in (
            await db.execute(
                select(WorkflowStepTemplate)
                .where(WorkflowStepTemplate.workflow_id == workflow_id, GLOBAL_TEMPLATE)
                .order_by(WorkflowStepTemplate.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalars()
    }

    # 2. Validation, in the contract's order.
    new_id = next_step_id(workflow_id, list(templates))
    if new_id is None or len(templates) >= dc.MAX_STEPS_PER_WORKFLOW:
        raise _error(
            STEP_LIMIT,
            f"Workflow {workflow_id!r} already has a step Z; no more steps can be added.",
        )
    name = body.name
    if any(t.name.strip().casefold() == name.casefold() for t in templates.values()):
        raise _error(
            DUPLICATE_STEP_NAME,
            f"Workflow {workflow_id!r} already has a step named {name!r}.",
        )
    code = derive_code(name) if body.code is None else body.code
    if not CODE_PATTERN.match(code):
        raise _error(
            BAD_CODE,
            "code must be an upper-case letter followed by up to 29 upper-case letters, "
            "digits or underscores",
        )
    after = templates.get(body.insert_after_step_id)
    if after is None:
        raise _error(
            BAD_PREDECESSOR,
            f"insert_after_step_id {body.insert_after_step_id!r} is not a step of workflow "
            f"{workflow_id!r}",
        )
    predecessors = (
        list(body.predecessor_ids) if body.predecessor_ids is not None else [after.id]
    )
    successors = (
        list(body.successor_ids)
        if body.successor_ids is not None
        else [
            t.id
            for t in sorted(templates.values(), key=lambda t: t.sequence_order)
            if after.id in (t.predecessor_ids or [])
        ]
    )
    if new_id in predecessors or new_id in successors:
        raise _error(SELF_REFERENCE, f"step {new_id!r} would reference itself")
    _check_refs(predecessors, templates, workflow_id, "predecessor_ids")
    _check_refs(successors, templates, workflow_id, "successor_ids")
    if not predecessors:
        raise _error(
            BAD_PREDECESSOR,
            "predecessor_ids may not be empty: only a workflow's first step has none",
        )
    both = sorted(set(predecessors) & set(successors))
    if both:
        raise _error(CYCLE, f"step(s) {both} cannot be both a predecessor and a successor")

    new_seq = after.sequence_order + 1
    shifted = {
        t.id: t.sequence_order + 1 for t in templates.values() if t.sequence_order >= new_seq
    }
    proposed_preds = {
        t.id: [*(t.predecessor_ids or []), *([new_id] if t.id in successors else [])]
        for t in templates.values()
    }
    proposed = (
        *(
            SchedWorkflowStepTemplate(
                workflow_id=workflow_id,
                step_id=t.id,
                code=t.code,
                name=t.name,
                kind=t.kind.value,
                sequence_order=shifted.get(t.id, t.sequence_order),
                predecessor_ids=tuple(proposed_preds[t.id]),
            )
            for t in templates.values()
        ),
        SchedWorkflowStepTemplate(
            workflow_id=workflow_id,
            step_id=new_id,
            code=code,
            name=name,
            kind=body.kind,
            sequence_order=new_seq,
            predecessor_ids=tuple(predecessors),
        ),
    )
    try:
        build_workflows(
            (
                *(
                    SchedWorkflowStepTemplate(
                        workflow_id=workflow_id,
                        step_id=t.id,
                        code=t.code,
                        name=t.name,
                        kind=t.kind.value,
                        sequence_order=shifted.get(t.id, t.sequence_order),
                        predecessor_ids=tuple(proposed_preds[t.id]),
                    )
                    for t in templates.values()
                ),
                SchedWorkflowStepTemplate(
                    workflow_id=workflow_id,
                    step_id=new_id,
                    code=code,
                    name=name,
                    kind=body.kind,
                    sequence_order=new_seq,
                    predecessor_ids=tuple(predecessors),
                ),
            )
        )
    except ValueError as exc:
        raise _error(CYCLE, str(exc)) from exc
    # ADR 0078 (R69-6 as ruled): every project of the workflow with live
    # project-only steps must keep a valid DAG over the new workflow (422
    # `CYCLE` naming the project). Local import: that module imports this.
    from services.project_only_steps import check_projects_dag

    await check_projects_dag(db, workflow_id, proposed, inserted_after=(new_id, after.id))

    unknown_cats = sorted(
        (set(body.weeks_by_category) | set(body.lab_hold_weeks_by_category)) - set(categories)
    )
    if unknown_cats:
        raise _error(
            UNKNOWN_CATEGORY,
            f"{unknown_cats} are not categories of workflow {workflow_id!r} "
            f"(allowed: {sorted(categories)})",
        )
    bad_weeks = sorted(
        c for c, w in body.weeks_by_category.items() if not WEEKS_MIN <= w <= WEEKS_MAX
    )
    if bad_weeks:
        raise _error(
            BAD_WEEKS, f"weeks must be {WEEKS_MIN}..{WEEKS_MAX} (categories {bad_weeks})"
        )
    holds = {c: h for c, h in body.lab_hold_weeks_by_category.items() if h is not None}
    if holds and body.kind != "lab":
        raise _error(LAB_HOLD_NOT_LAB, "room weeks can only be given for a lab step")
    weeks = {c: body.weeks_by_category.get(c, 0) for c in categories}
    bad_holds = sorted(c for c, h in holds.items() if not 0 <= h <= weeks[c])
    if bad_holds:
        raise _error(
            LAB_HOLD_RANGE,
            f"room weeks must be 0..the step's weeks (categories {bad_holds})",
        )

    # 3. Writes. The projects of the workflow, locked in id order.
    project_ids = sorted(
        set(
            (
                await db.execute(
                    select(ProjectWorkflowStep.project_id)
                    .where(ProjectWorkflowStep.step_template_id.in_(list(templates)))
                    .distinct()
                )
            ).scalars()
        )
    )
    await lock_projects(db, project_ids)
    # ADR 0078 (R64-4 as amended): a project with project-only steps gets its
    # copy right after its OWN row of `insert_after_step_id`; every other
    # project's rows follow the template order, as before.
    from services.project_only_steps import (
        insert_workflow_step_rows,
        projects_with_live_steps,
    )

    own_order_ids = set(await projects_with_live_steps(db, workflow_id)) & set(project_ids)
    removed_step_ids: set[uuid.UUID] = set(
        pid
        for pid in (
            await db.execute(
                select(WorkflowStepTemplate.project_id).where(
                    WorkflowStepTemplate.workflow_id == workflow_id,
                    WorkflowStepTemplate.project_id.is_not(None),
                )
            )
        ).scalars()
        if pid is not None
    )
    # A project that ever had a project-only step (live or removed) may have
    # rows out of template order; place its copy by its own rows too.
    own_order_ids |= removed_step_ids & set(project_ids)
    template_order_ids = [pid for pid in project_ids if pid not in own_order_ids]

    before_state = {
        "steps": {
            sid: {
                "sequence_order": templates[sid].sequence_order,
                "predecessor_ids": list(templates[sid].predecessor_ids or []),
            }
            for sid in sorted(set(shifted) | set(successors))
        }
    }

    max_seq = max(t.sequence_order for t in templates.values())
    for k in range(max_seq, new_seq - 1, -1):
        await db.execute(
            update(WorkflowStepTemplate)
            .where(
                WorkflowStepTemplate.workflow_id == workflow_id,
                WorkflowStepTemplate.sequence_order == k,
            )
            .values(sequence_order=k + 1)
            .execution_options(synchronize_session=False)
        )
        await db.execute(
            update(ProjectWorkflowStep)
            .where(
                ProjectWorkflowStep.step_template_id.in_(list(templates)),
                ProjectWorkflowStep.sequence_order == k,
                ProjectWorkflowStep.project_id.in_(template_order_ids),
            )
            .values(sequence_order=k + 1)
            .execution_options(synchronize_session=False)
        )
    for sid, seq in shifted.items():
        # Keep the locked ORM rows in step with the UPDATEs above (no flush
        # writes them: the value already matches the row).
        templates[sid].sequence_order = seq
    for sid in successors:
        templates[sid].predecessor_ids = list(proposed_preds[sid])
    db.add(
        WorkflowStepTemplate(
            id=new_id,
            workflow_id=workflow_id,
            code=code,
            name=name,
            kind=WorkflowStepKind(body.kind),
            sequence_order=new_seq,
            predecessor_ids=list(predecessors),
        )
    )
    await db.flush()
    lab_holds: dict[str, int | None] = {
        c: (body.lab_hold_weeks_by_category.get(c) if body.kind == "lab" else None)
        for c in categories
    }
    for c in sorted(categories):
        db.add(
            WorkflowLeadTime(
                workflow_id=workflow_id,
                category=c,
                step_id=new_id,
                weeks=weeks[c],
                gap_weeks=0,
                # R64-6: outside the effort split, for good.
                effort_weight_weeks=0,
                lab_hold_weeks=lab_holds[c],
            )
        )
    await insert_workflow_step_rows(
        db, sorted(own_order_ids), new_id=new_id, after_id=after.id
    )
    for pid in template_order_ids:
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

    # 4. Stale (schedulable projects of the workflow) and the audit row.
    stale_ids = (
        list(
            (
                await db.execute(
                    select(Project.id)
                    .where(
                        Project.id.in_(project_ids),
                        Project.status.not_in(list(NON_SCHEDULABLE_STATUSES)),
                    )
                    .order_by(Project.id)
                )
            ).scalars()
        )
        if project_ids
        else []
    )
    await mark_projects_stale(db, stale_ids)
    after_state: dict[str, Any] = {
        "step": {
            "step_id": new_id,
            "workflow_id": workflow_id,
            "code": code,
            "name": name,
            "kind": body.kind,
            "sequence_order": new_seq,
            "insert_after_step_id": after.id,
            "predecessor_ids": list(predecessors),
            "successor_ids": list(successors),
            "weeks_by_category": dict(sorted(weeks.items())),
            "lab_hold_weeks_by_category": (
                dict(sorted(lab_holds.items())) if body.kind == "lab" else {}
            ),
            "effort_weight_weeks": 0,
        },
        "steps": {
            sid: {
                "sequence_order": templates[sid].sequence_order,
                "predecessor_ids": list(templates[sid].predecessor_ids or []),
            }
            for sid in sorted(set(shifted) | set(successors))
        },
        "projects_updated": len(project_ids),
        "schedule_stale_count": len(stale_ids),
    }
    db.add(
        AuditLogEntry(
            actor_user_id=actor_user_id,
            action=AUDIT_ACTION,
            entity_type="Workflow",
            entity_id=workflow_id,
            hub_id=None,
            before_state=before_state,
            after_state=after_state,
        )
    )
    await db.flush()
    return AddStepResult(
        step_id=new_id, projects_updated=len(project_ids), stale_count=len(stale_ids)
    )
