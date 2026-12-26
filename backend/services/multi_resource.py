"""P68 (ADR 0077 R68-8 as ruled, "Serving"): the `multi_resource` flag a
reader serves for a project.

- From the active run's outcome (`Project.multi_resource`, a column
  property; the stored `ScheduleRunProjectOutcome.multi_resource`, I9).
- A project with no outcome in the active run is served the engine's own
  function on its live input (`scheduling.multi_resource_by_project`). The
  input is built only when such a project could be multi-resource at all
  (a stored leader team of 2+ or a stored helper); otherwise it is False
  without building anything.

Never solves; reads only.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import replace

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from models.project import Project
from models.project_leader import ProjectLeader
from models.project_step_helper import ProjectStepHelper
from scheduling import multi_resource_by_project
from services.plan_clock import now as plan_clock_now


async def served_multi_resource(
    db: AsyncSession, projects: Sequence[Project]
) -> dict[uuid.UUID, bool]:
    """`{project_id: multi_resource}` for `projects` (loaded rows)."""

    out: dict[uuid.UUID, bool] = {}
    missing: list[uuid.UUID] = []
    for p in projects:
        stored = p.multi_resource
        if stored is None:
            missing.append(p.id)
        else:
            out[p.id] = bool(stored)
    if not missing:
        return out
    candidates = set(
        (
            await db.execute(
                select(Project.id).where(
                    Project.id.in_(missing),
                    or_(
                        Project.id.in_(select(ProjectLeader.project_id)),
                        Project.id.in_(select(ProjectStepHelper.project_id)),
                    ),
                )
            )
        ).scalars()
    )
    for pid in missing:
        out[pid] = False
    if candidates:
        # Local import: `schedule_persistence` imports the run-row readers.
        from services.schedule_persistence import build_schedule_input_from_db

        full = await build_schedule_input_from_db(db, current_week=plan_clock_now().week)
        wanted = {str(pid) for pid in candidates}
        subset = replace(
            full, projects=tuple(p for p in full.projects if p.project_id in wanted)
        )
        try:
            values = multi_resource_by_project(subset)
        except ValueError:  # pragma: no cover - the input build filters these
            values = {}
        for pid_str, value in values.items():
            out[uuid.UUID(pid_str)] = bool(value)
    return out
