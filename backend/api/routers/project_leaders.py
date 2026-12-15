"""P66 (ADR 0075, DOMAIN_RULES "Leader team" R66-3): read a project's leader
team.

- `GET /projects/{id}/leaders`: anyone who can read the project on the
  Workspace (the widest project read; hub-scoped with the ADR 0012 grant
  fallback, `services.workspace.get_scoped_project_or_404`, 404 out of
  scope). Read-only, no audit row.

The team is written through the project's normal create / PATCH
(`leader_engineer_ids`). The ADR 0074 `PUT /projects/{id}/leaders` is
removed (405 from the router).
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from api.db import get_db
from api.deps import require_permission
from core.principal import Principal
from core.rbac import Action, Surface
from schemas.project_leaders import ProjectLeadersRead
from services.project_leaders import read_team
from services.workspace import get_scoped_project_or_404

router = APIRouter(prefix="/projects", tags=["projects"])

_read = require_permission(Surface.PROJECT_WORKSPACE, Action.READ)


@router.get("/{project_id}/leaders", response_model=ProjectLeadersRead)
async def get_project_leaders(
    project_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(_read),
) -> ProjectLeadersRead:
    """The leader team, ordered, main leader first (`[]` = no leader)."""

    project = await get_scoped_project_or_404(db, project_id, current_user)
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    # `Project.leaders` is a column property: re-read it with the row.
    await db.refresh(project)
    return read_team(project)
