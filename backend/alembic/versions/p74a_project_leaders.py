"""several leaders by week range: `project_leaders` + run-row `leader_segments` (P65-T03, ADR 0074)

Revision ID: p74a_project_leaders
Revises: p73a_added_steps
Create Date: 2026-12-10

ADR 0074 (Accepted 2026-12-10), DOMAIN_RULES "Several leaders by week range"
R65-1 … R65-10, I70.

**Additive only, no data changes.**

- New table `project_leaders`: a project's leader schedule, one row per
  week range (`from_week`, `to_week` NULL = open-ended, absolute week-line
  indices, ADR 0063), `time_pct` 1..100 default 100 (stored, not scheduled,
  R65-7). CHECKs `time_pct BETWEEN 1 AND 100` and `from_week <= to_week`.
  Index on `project_id`. The project FK cascades on delete (the admin reseed
  deletes projects); engineers are never deleted (P38).
- `schedule_run_project_steps.leader_segments` JSONB NULL (R65-8). Every
  stored row reads NULL: one leader for the whole span, as before.
- `schedule_run_project_steps.no_leader` BOOLEAN NOT NULL default false
  (R65-9: the engine's `StepSchedule.no_leader`, a fixed design row over a
  week no leader covers). Every stored row reads false.

Down-revision note: written while P64-T03's `p73a_added_steps` did not exist
yet; re-pointed onto `p73a_added_steps` by P64-T03 (2026-12-10) so the chain
has a single head (p72a -> p73a -> p74a).

**Downgrade** drops the column and the table.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "p74a_project_leaders"
down_revision: str | Sequence[str] | None = "p73a_added_steps"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "project_leaders"
_RUN_STEPS = "schedule_run_project_steps"


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("engineer_id", sa.Uuid(), nullable=False),
        sa.Column("from_week", sa.SmallInteger(), nullable=False),
        sa.Column("to_week", sa.SmallInteger(), nullable=True),
        sa.Column("time_pct", sa.SmallInteger(), nullable=False, server_default=sa.text("100")),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name="fk_project_leaders_project_id_projects",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["engineer_id"], ["engineers.id"], name="fk_project_leaders_engineer_id_engineers"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_project_leaders"),
        sa.CheckConstraint(
            "time_pct BETWEEN 1 AND 100", name="time_pct_range"
        ),
        sa.CheckConstraint(
            "to_week IS NULL OR from_week <= to_week", name="week_range"
        ),
    )
    op.create_index("ix_project_leaders_project_id", _TABLE, ["project_id"])
    op.add_column(
        _RUN_STEPS,
        sa.Column("leader_segments", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        _RUN_STEPS,
        sa.Column("no_leader", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )


def downgrade() -> None:
    op.drop_column(_RUN_STEPS, "no_leader")
    op.drop_column(_RUN_STEPS, "leader_segments")
    op.drop_index("ix_project_leaders_project_id", table_name=_TABLE)
    op.drop_table(_TABLE)
