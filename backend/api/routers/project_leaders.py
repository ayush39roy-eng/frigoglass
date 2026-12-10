"""P65 (ADR 0074, DOMAIN_RULES "Several leaders by week range" R65-1 … R65-3):
a project's leader schedule.

- `GET /projects/{id}/leaders`: anyone who can read the project on the
  Workspace (the widest project read; hub-scoped with the ADR 0012 grant
  fallback, `services.workspace.get_scoped_project_or_404`, 404 out of
  scope). Read-only, no audit row.
- `PUT /projects/{id}/leaders`: Super Admin only (ADR 0058: the Registration
  WRITE dependency first, then 403 `SUPER_ADMIN_ONLY` for anyone else, Admin
  included). Replaces the whole list; see `services.project_leaders`.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from api.db import get_db
from api.deps import require_permission
from api.routers.projects import _authorize_registration_write, _get_project_or_404
from api.super_admin import ensure_super_admin
from core.principal import Principal
from core.rbac import Action, Surface
from schemas.project_leaders import ProjectLeadersRead, ProjectLeadersWrite
from services.plan_clock import PlanClock, get_plan_clock
from services.project_leaders import (
    check_shape,
    lock_for_leaders_write,
    read_leaders,
    replace_leaders,
)
from services.workspace import get_scoped_project_or_404

router = APIRouter(prefix="/projects", tags=["projects"])

_read = require_permission(Surface.PROJECT_WORKSPACE, Action.READ)
_write = require_permission(Surface.PROJECT_REGISTRATION, Action.WRITE)


@router.get("/{project_id}/leaders", response_model=ProjectLeadersRead)
async def get_project_leaders(
    project_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(_read),
) -> ProjectLeadersRead:
    """The leader schedule (rows by `from_week`), the current leader and the
    opaque `version` a PUT sends back as `base_version`."""

    project = await get_scoped_project_or_404(db, project_id, current_user)
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return await read_leaders(db, project)


@router.put("/{project_id}/leaders", response_model=ProjectLeadersRead)
async def put_project_leaders(
    project_id: uuid.UUID,
    body: ProjectLeadersWrite,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(_write),
    clock: PlanClock = Depends(get_plan_clock),
) -> ProjectLeadersRead:
    """Replace the leader schedule (R65-1 … R65-3).

    Order: RBAC → 403 `SUPER_ADMIN_ONLY` → scoped lookup + write
    authorisation (plain SELECTs, 404 / 403) → 422 `LEADER_TOO_MANY` /
    `LEADER_BAD_RANGE` / `LEADER_OPEN_NOT_LAST` / `LEADER_RANGES_OVERLAP` →
    engineers `FOR SHARE`, project `FOR UPDATE` (503 `ENGINEER_STATUS_BUSY`)
    → scope re-checked on the re-read row → 409 `EDIT_CONFLICT` (stale
    `base_version`) → 422 `LEADER_UNKNOWN` / `LEADER_INACTIVE` → writes:
    rows replaced, `leader_engineer_id` per R65-3 and `leader_is_provisional
    = false` (a non-empty list), one `project_leader_history` row when the
    current leader changed, audit `project.leaders`, `schedule_stale` when a
    schedulable project's leader weeks or current leader changed. Returns the
    GET shape."""

    ensure_super_admin(current_user)
    project = await _get_project_or_404(db, project_id, current_user)
    await _authorize_registration_write(db, project, current_user)
    wanted = check_shape(body.rows)
    engineers = await lock_for_leaders_write(db, project, body)
    # P36-R01 / P47-R01: scope and permission again on the locked, re-read row.
    project = await _get_project_or_404(db, project_id, current_user)
    await _authorize_registration_write(db, project, current_user)
    await replace_leaders(db, project, body, wanted, engineers, current_user, clock)
    await db.commit()
    await db.refresh(project)
    return await read_leaders(db, project)
