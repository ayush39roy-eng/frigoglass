"""P69 (ADR 0078, DOMAIN_RULES "Project-only steps" R69-1 … R69-10 as ruled):
a step on ONE project.

- `GET /projects/{id}/steps`: every live step of the project (workflow and
  project-only) in its row order, with `is_project_step`.
- `POST /projects/{id}/steps` (201), `PATCH /projects/{id}/steps/{step_id}`,
  `DELETE /projects/{id}/steps/{step_id}`: whoever may edit the project's
  details (Project Registration WRITE: Admin, Super Admin; a project-scoped
  Admin grant), with hub scoping (the scoped lookup, 404 outside it).
  Each write is one transaction (`services.project_only_steps`): checks,
  writes, `schedule_stale`, one `project_step.add` / `.update` / `.remove`
  audit row; then the ADR 0015 auto-recalc lifecycle (`X-Schedule-Recalc`
  headers, `recalc_status` in the body). Never solves in-process.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from api.db import get_db
from api.deps import get_current_principal, require_permission
from api.routers.projects import _authorize_registration_write, _get_project_or_404
from core.principal import Principal
from core.rbac import Action, Surface
from models.project import Project
from schemas.project_only_steps import (
    ProjectStepCreate,
    ProjectStepsRead,
    ProjectStepUpdate,
    ProjectStepWriteResponse,
)
from services.priority_move import decide_auto_recalc, dispatch_auto_recalc
from services.project_only_steps import (
    StepWriteResult,
    add_project_step,
    load_graph,
    remove_project_step,
    step_read,
    steps_read,
    update_project_step,
)

router = APIRouter(prefix="/projects", tags=["projects"])

_read = require_permission(Surface.PROJECT_REGISTRATION, Action.READ)

#: `ScheduleRun.trigger_reason` of the recalculation after a write.
TRIGGER_REASON = "project_step"


async def _writable(db: AsyncSession, project_id: uuid.UUID, principal: Principal) -> Project:
    project = await _get_project_or_404(db, project_id, principal)
    await _authorize_registration_write(db, project, principal)
    return project


async def _finish(
    db: AsyncSession,
    project: Project,
    principal: Principal,
    result: StepWriteResult,
    response: Response,
) -> ProjectStepWriteResponse:
    step = step_read(result.graph, result.step_id) if result.step_id is not None else None
    recalc, baseline = await decide_auto_recalc(db, project, trigger_reason=TRIGGER_REASON)
    outcome = await dispatch_auto_recalc(
        db, project, principal, recalc=recalc, baseline_id=baseline,
        trigger_reason=TRIGGER_REASON,
    )  # fmt: skip
    response.headers.update(outcome.response_headers())
    await db.refresh(project)
    graph = await load_graph(db, project)
    return ProjectStepWriteResponse(
        step=step,
        steps=steps_read(graph),
        warnings=result.warnings,
        recalc_status=outcome.recalc_status,
        schedule_run_id=outcome.schedule_run_id,
    )


@router.get("/{project_id}/steps", response_model=ProjectStepsRead)
async def get_project_steps(
    project_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(_read),
) -> ProjectStepsRead:
    project = await _get_project_or_404(db, project_id, current_user)
    return steps_read(await load_graph(db, project))


@router.post(
    "/{project_id}/steps",
    response_model=ProjectStepWriteResponse,
    status_code=status.HTTP_201_CREATED,
)
async def add_step(
    project_id: uuid.UUID,
    body: ProjectStepCreate,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> ProjectStepWriteResponse:
    project = await _writable(db, project_id, current_user)
    result = await add_project_step(db, project, body, actor=current_user.user_id)
    return await _finish(db, project, current_user, result, response)


@router.patch("/{project_id}/steps/{step_id}", response_model=ProjectStepWriteResponse)
async def edit_step(
    project_id: uuid.UUID,
    step_id: str,
    body: ProjectStepUpdate,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> ProjectStepWriteResponse:
    project = await _writable(db, project_id, current_user)
    result = await update_project_step(db, project, step_id, body, actor=current_user.user_id)
    return await _finish(db, project, current_user, result, response)


@router.delete("/{project_id}/steps/{step_id}", response_model=ProjectStepWriteResponse)
async def remove_step(
    project_id: uuid.UUID,
    step_id: str,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> ProjectStepWriteResponse:
    project = await _writable(db, project_id, current_user)
    result = await remove_project_step(db, project, step_id, actor=current_user.user_id)
    return await _finish(db, project, current_user, result, response)
