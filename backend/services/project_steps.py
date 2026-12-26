"""The 14 live `ProjectWorkflowStep` rows of a project (P9-T03).

Before P9-T03 only the seed script created these rows. A project registered
through `POST /projects` had none, so its Project Workspace would have had no
stages to record progress on. `sync_project_steps` gives every project
exactly one row per step of its workflow:

- missing rows are created (status `Not Started`, percent 0);
- when the project's workflow changes (a hub move between an OEM and a
  non-OEM hub), existing rows are re-pointed to the new workflow's step with
  the same `sequence_order`, the same mapping the P9-T01 migration used.
  This is refused (`WorkflowChangeWithProgress`) once any stage has
  progress, because PDD-B and OEM-B are different activities and carrying
  their progress across would be wrong;
- `duration_weeks` is rewritten from the lead-time table for the project's
  current `(workflow, category)` (ADR 0007), 0 when there is no category yet.
  Since P33 it is only that mirror; no `eff` reader uses it.
- **P33 (ADR 0046 §B, OR-5, R33-10; `services.template_copy`)**: a created
  row and a re-pointed row take the category template's `weeks` / `gap_weeks`
  as their copy (`plan_weeks` / `plan_gap_weeks`); with
  `recopy_template=True` (a category change) every not-reached row is
  re-copied too. Otherwise an existing row's copy is never touched: a
  template edit reaches a project only through the apply (P33-T10). The
  per-step copy before / after is returned for the caller's audit row.
- **P35 (R35-11)**: a re-pointed row loses its step exclusion (`excluded`):
  PDD-B and OEM-B are different activities. Each cleared flag writes one
  `project.step_included` audit row, reason `workflow_change`. A workflow
  change with progress is refused, so only Not Started rows are affected.
- a re-pointed row loses its derived effort (`effort_weeks`, ADR 0041);
  every other row keeps it. (The Gantt-set timing fields, ADR 0019 / 0043,
  are retired and always null since p33c, ADR 0048.) The caller re-derives
  the effort split afterwards (`services.project_effort.rederive_project_effort`,
  ADR 0041 R6).

Planned weeks are not touched here. They belong to schedule runs.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import domain_constants as dc
from models.audit import AuditLogEntry
from models.enums import WorkflowStepStatus
from models.project import Project, workflow_id_for_hub
from models.workflow import GLOBAL_TEMPLATE, ProjectWorkflowStep, WorkflowStepTemplate
from services.step_pin_clear import clear_pin_on_repoint
from services.template_copy import (
    CopyChanges,
    copy_template,
    load_template,
    not_reached_rows,
)


class WorkflowChangeWithProgress(Exception):
    """Raised when a workflow change would drop recorded stage progress."""


#: R35-11: the audit action and reason of a flag a workflow change cleared.
AUDIT_STEP_INCLUDED = "project.step_included"
REASON_WORKFLOW_CHANGE = "workflow_change"


async def sync_project_steps(
    db: AsyncSession,
    project: Project,
    hub_is_oem: bool,
    *,
    recopy_template: bool = False,
    actor_user_id: uuid.UUID | None = None,
) -> CopyChanges:
    """See the module docstring. Returns the template-copy changes
    (`services.template_copy.CopyChanges`) of the existing rows; a created
    row's first copy is not a change. `actor_user_id` is the actor of the
    R35-11 audit rows.

    P40 (ADR 0054 R40-9): a re-pointed row loses its manual pin, with a
    `project.step_pin_cleared` audit row (`cause = "workflow_change"`,
    actor `actor_user_id`)."""

    workflow_id = workflow_id_for_hub(hub_is_oem)
    templates = (
        (
            await db.execute(
                select(WorkflowStepTemplate)
                .where(WorkflowStepTemplate.workflow_id == workflow_id, GLOBAL_TEMPLATE)
                .order_by(WorkflowStepTemplate.sequence_order)
            )
        )
        .scalars()
        .all()
    )
    by_seq = {t.sequence_order: t for t in templates}
    template_ids = {t.id for t in templates}

    template = await load_template(db, workflow_id, project.category)
    lead_times = {step_id: t.weeks for step_id, t in template.items()}

    existing = (
        (
            await db.execute(
                select(ProjectWorkflowStep).where(ProjectWorkflowStep.project_id == project.id)
            )
        )
        .scalars()
        .all()
    )
    # ADR 0078 (R69-8): a project-only step's row is the project's own; it
    # is never re-pointed or re-copied here (a workflow change is refused
    # while the project has one, 422 `PROJECT_STEPS_PRESENT`).
    own_rows = [row for row in existing if dc.is_project_step_id(row.step_template_id)]
    existing = [row for row in existing if not dc.is_project_step_id(row.step_template_id)]
    foreign = [row for row in existing if row.step_template_id not in template_ids]
    if foreign and own_rows:
        raise WorkflowChangeWithProgress(
            "The project's workflow would change, but it has project-only steps."
        )
    repointed: set[str] = set()
    if foreign:
        if any(row.status != WorkflowStepStatus.NOT_STARTED for row in existing):
            raise WorkflowChangeWithProgress(
                "The project's workflow would change, but some stages already have progress."
            )
        for row in foreign:
            target = by_seq.get(row.sequence_order)
            if target is None:  # pragma: no cover - both workflows have 14 steps
                # P40-F01 (S40-I1): a deleted row loses its pin too; record
                # it (`cause = "workflow_change"`) before the row goes, so
                # I46 (d) holds if this branch ever becomes reachable.
                clear_pin_on_repoint(
                    db,
                    project,
                    row,
                    old_step_id=row.step_template_id,
                    actor_user_id=actor_user_id,
                )
                await db.delete(row)
                continue
            old_step_id = row.step_template_id
            row.step_template_id = target.id
            if row.excluded:
                # R35-11: the flag belonged to the old workflow's activity.
                row.excluded = False
                db.add(
                    AuditLogEntry(
                        actor_user_id=actor_user_id,
                        action=AUDIT_STEP_INCLUDED,
                        entity_type="Project",
                        entity_id=str(project.id),
                        hub_id=project.hub_id,
                        before_state={
                            "project_id": str(project.id),
                            "step_id": old_step_id,
                            "step_row_id": str(row.id),
                            "step_excluded": True,
                            "stage_status": row.status.value,
                        },
                        after_state={
                            "project_id": str(project.id),
                            "step_id": target.id,
                            "step_row_id": str(row.id),
                            "step_excluded": False,
                            "stage_status": row.status.value,
                            "reason": REASON_WORKFLOW_CHANGE,
                        },
                    )
                )
            # P40 (R40-9): a pin belonged to the old step.
            clear_pin_on_repoint(
                db, project, row, old_step_id=old_step_id, actor_user_id=actor_user_id
            )
            # ADR 0048 (p33c): the Gantt-set timing fields are always null
            # (CHECK), so nothing of them carries across.
            # ADR 0041 R6: the derived effort belonged to the old step too;
            # the caller re-derives it (`services.project_effort`).
            row.effort_weeks = None
            # P33 (OR-5): and so did its template copy; re-copied below.
            repointed.add(target.id)

    # By step id, not by `sequence_order`: a project-only step (ADR 0078)
    # shifts the project's later rows, so its row order is not the
    # template's.
    present = {row.step_template_id for row in existing}
    for t in templates:
        if t.id not in present:
            db.add(
                ProjectWorkflowStep(
                    project_id=project.id,
                    step_template_id=t.id,
                    sequence_order=t.sequence_order,
                    duration_weeks=0,
                    status=WorkflowStepStatus.NOT_STARTED,
                    percent_complete=0,
                )
            )
    await db.flush()

    rows_now = [
        r
        for r in (
            await db.execute(
                select(ProjectWorkflowStep).where(ProjectWorkflowStep.project_id == project.id)
            )
        )
        .scalars()
        .all()
        if not dc.is_project_step_id(r.step_template_id)
    ]
    for row in rows_now:
        row.duration_weeks = lead_times.get(row.step_template_id, 0)
    # P33: created rows take their first copy (not a change); re-pointed
    # rows, and on a category change every not-reached row, are re-copied.
    copy_template([r for r in rows_now if r.step_template_id not in present], template)
    to_recopy = {id(r): r for r in rows_now if r.step_template_id in repointed}
    if recopy_template:
        predecessors = {t.id: tuple(t.predecessor_ids or ()) for t in templates}
        kept = [r for r in rows_now if r.step_template_id in present]
        for r in not_reached_rows(kept, predecessors):
            to_recopy[id(r)] = r
    changes = copy_template(sorted(to_recopy.values(), key=lambda r: r.sequence_order), template)
    await db.flush()
    return changes
