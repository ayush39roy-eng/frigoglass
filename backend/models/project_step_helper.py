"""P68 (ADR 0077, DOMAIN_RULES "Step helpers and multi-resource priority",
R68-1 as ruled in MEMORY "P68-T02"): an extra engineer on one design step of
a project.

One row per (project, step, engineer); at most 8 per step (service check).
`help_days` is 1..520: a typed week amount (1..104) is stored × 5 and
`unit` keeps what was typed, for display. `added_week` is the plan-clock
week (ADR 0052) when the row was created or its amount last changed; the
server sets it, it is never typed (R68-4: a tail's help counts from it).

Written only by the project's normal edit path (registration create and the
project PATCH, `step_helpers`), removed by a leader-team write that makes the
helper a leader (R68-2 append), by engineer deactivation (R68-11) and by
removing a project-only step (R69-9).
"""

from __future__ import annotations

import uuid

from sqlalchemy import CheckConstraint, ForeignKey, Integer, SmallInteger, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

UNIT_WEEKS = "weeks"
UNIT_DAYS = "days"
HELPER_UNITS: tuple[str, ...] = (UNIT_WEEKS, UNIT_DAYS)


class ProjectStepHelper(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "project_step_helpers"

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    step_id: Mapped[str] = mapped_column(
        String(10), ForeignKey("workflow_step_templates.id"), nullable=False
    )
    engineer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("engineers.id"), nullable=False, index=True
    )
    help_days: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    unit: Mapped[str] = mapped_column(String(5), nullable=False)
    added_week: Mapped[int] = mapped_column(Integer, nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "project_id",
            "step_id",
            "engineer_id",
            name="uq_project_step_helpers_project_step_engineer",
        ),
        CheckConstraint("help_days BETWEEN 1 AND 520", name="help_days_range"),
        CheckConstraint("unit IN ('weeks', 'days')", name="unit_values"),
        CheckConstraint("unit <> 'weeks' OR help_days % 5 = 0", name="weeks_whole"),
        CheckConstraint("added_week >= 1", name="added_week_range"),
    )

    @property
    def amount(self) -> int:
        """The amount as typed: weeks for `unit = weeks`, else days."""

        return self.help_days // 5 if self.unit == UNIT_WEEKS else self.help_days

    def __repr__(self) -> str:  # pragma: no cover - debug convenience only
        return f"<ProjectStepHelper {self.project_id} {self.step_id} {self.engineer_id}>"
