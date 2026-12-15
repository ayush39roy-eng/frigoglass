"""P66 (ADR 0075, DOMAIN_RULES "Leader team", R66-1): a project's leader
team.

One row per team member, `position` 0..7 (0 = the main leader, always equal
to `projects.leader_engineer_id`). Rows exist **only for a team of 2 or
more**: a team of one is just `leader_engineer_id` with no rows, and "No
leader" is `leader_engineer_id = NULL` with no rows (R66-1). Members are
distinct.

Written by the project's normal edit path (registration create, the
project PATCH, `leader_engineer_ids`) and by engineer deactivation (R66-10).
Migration `p74a_project_leaders` created the table for the retired ADR 0074
week ranges; `p75a_leader_team` converted it (R66-11).
"""

from __future__ import annotations

import uuid

from sqlalchemy import CheckConstraint, ForeignKey, Index, SmallInteger, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class ProjectLeader(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "project_leaders"

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    engineer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("engineers.id"), nullable=False)
    #: 0 = the main leader; the team order otherwise.
    position: Mapped[int] = mapped_column(SmallInteger, nullable=False)

    __table_args__ = (
        CheckConstraint("position BETWEEN 0 AND 7", name="position_range"),
        UniqueConstraint(
            "project_id", "position", name="uq_project_leaders_project_id_position"
        ),
        UniqueConstraint(
            "project_id", "engineer_id", name="uq_project_leaders_project_id_engineer_id"
        ),
        Index("ix_project_leaders_project_id", "project_id"),
    )

    def __repr__(self) -> str:  # pragma: no cover - debug convenience only
        return f"<ProjectLeader {self.project_id} #{self.position}>"
