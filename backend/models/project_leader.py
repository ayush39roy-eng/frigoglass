"""P65 (ADR 0074, DOMAIN_RULES "Several leaders by week range", R65-1…R65-3):
a project's leader schedule.

One row per leader range. Weeks are absolute week-line indices (ADR 0063),
the same scale as `actual_start_week` and the run rows. `to_week` NULL means
open-ended (only on the last row, R65-2). `time_pct` is stored, shown and
exported, but does not change scheduling (R65-7, OQ #128).

Only `PUT /projects/{id}/leaders` (Super Admin, R65-1) writes this table; it
replaces the whole list. Migration `p74a_project_leaders`.
"""

from __future__ import annotations

import uuid

from sqlalchemy import CheckConstraint, ForeignKey, Index, SmallInteger, text
from sqlalchemy.orm import Mapped, mapped_column

from models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class ProjectLeader(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "project_leaders"

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    engineer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("engineers.id"), nullable=False)
    from_week: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    #: NULL = open-ended (R65-2: the last row only, checked by the API).
    to_week: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    #: 1..100, default 100 (R65-7: not scheduled).
    time_pct: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, default=100, server_default=text("100")
    )

    __table_args__ = (
        CheckConstraint("time_pct BETWEEN 1 AND 100", name="time_pct_range"),
        CheckConstraint("to_week IS NULL OR from_week <= to_week", name="week_range"),
        Index("ix_project_leaders_project_id", "project_id"),
    )

    def __repr__(self) -> str:  # pragma: no cover - debug convenience only
        return f"<ProjectLeader {self.project_id} {self.from_week}..{self.to_week}>"
