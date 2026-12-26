"""step helpers and project-only steps (P68-T04 / P69-T03, ADR 0077 / 0078)

Revision ID: p76a_helpers_project_steps
Revises: p75a_leader_team
Create Date: 2026-12-18

ADR 0077 (DOMAIN_RULES "Step helpers and multi-resource priority", R68-1 …
R68-12, I73, as ruled in MEMORY "P68-T02") and ADR 0078 (DOMAIN_RULES
"Project-only steps", R69-1 … R69-10, I74).

SCHEMA ONLY. Additive: no business row is inserted, updated or deleted (the
hosted-data rule). Every new column is nullable or has a constant default
(metadata-only in Postgres 11+).

ADR 0077:
1. `project_step_helpers` (R68-1): `(project_id, step_id, engineer_id,
   help_days 1..520, unit weeks|days, added_week >= 1)`, UNIQUE (project,
   step, engineer). Project FK cascades (a project is never deleted in
   practice); the step and engineer FKs restrict.
2. `schedule_run_project_steps.helpers` / `.helper_warnings` JSONB NULL
   (R68-9). Stored runs keep NULL (I14).
3. `schedule_run_project_outcomes.multi_resource` BOOLEAN NOT NULL DEFAULT
   false (R68-8: the run stores the flag on each outcome).

ADR 0078:
4. `workflow_step_templates.project_id` (nullable FK projects, R69-2),
   `successor_ids` JSONB NULL (R69-3), `chamber_ids` JSONB NULL (R69-3 as
   ruled: the lab chambers of a project-only lab step), `removed_at`
   TIMESTAMPTZ NULL (R69-9).
5. Sequence `project_step_id_seq` (R69-2: `PS-<n>`, never reused).
6. The UNIQUE `(workflow_id, sequence_order)` becomes a partial unique
   index `WHERE project_id IS NULL`, and the CHECK `sequence_order BETWEEN
   1 AND 26` applies to global rows only (a project-only row is 1..36,
   R69-4 / R69-5). `project_workflow_steps.sequence_order` has no CHECK,
   only UNIQUE (project_id, sequence_order), so nothing changes there.

Downgrade drops all of it. It refuses (raises, nothing changed) while a
project-only template row exists: the global UNIQUE / CHECK could not be
restored over it, and deleting it would delete business rows.

Constant SQL only; no interpolated values.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "p76a_helpers_project_steps"
down_revision: str | Sequence[str] | None = "p75a_leader_team"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_HELPERS = "project_step_helpers"
_RUN_STEPS = "schedule_run_project_steps"
_OUTCOMES = "schedule_run_project_outcomes"
_TEMPLATES = "workflow_step_templates"
_SEQ_CHECK = "ck_workflow_step_templates_sequence_order_range"
_SEQ_UNIQUE = "uq_workflow_step_templates_workflow_sequence"
_SEQ_UNIQUE_PARTIAL = "uq_workflow_step_templates_global_sequence"


def upgrade() -> None:
    # --- ADR 0077 ---------------------------------------------------------------
    op.create_table(
        _HELPERS,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("step_id", sa.String(length=10), nullable=False),
        sa.Column("engineer_id", sa.Uuid(), nullable=False),
        sa.Column("help_days", sa.SmallInteger(), nullable=False),
        sa.Column("unit", sa.String(length=5), nullable=False),
        sa.Column("added_week", sa.Integer(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name="fk_project_step_helpers_project_id_projects",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["step_id"],
            ["workflow_step_templates.id"],
            name="fk_project_step_helpers_step_id_workflow_step_templates",
        ),
        sa.ForeignKeyConstraint(
            ["engineer_id"],
            ["engineers.id"],
            name="fk_project_step_helpers_engineer_id_engineers",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_project_step_helpers"),
        sa.UniqueConstraint(
            "project_id",
            "step_id",
            "engineer_id",
            name="uq_project_step_helpers_project_step_engineer",
        ),
        sa.CheckConstraint(
            "help_days BETWEEN 1 AND 520", name="ck_project_step_helpers_help_days_range"
        ),
        sa.CheckConstraint(
            "unit IN ('weeks', 'days')", name="ck_project_step_helpers_unit_values"
        ),
        sa.CheckConstraint(
            "unit <> 'weeks' OR help_days % 5 = 0",
            name="ck_project_step_helpers_weeks_whole",
        ),
        sa.CheckConstraint("added_week >= 1", name="ck_project_step_helpers_added_week_range"),
    )
    op.create_index("ix_project_step_helpers_project_id", _HELPERS, ["project_id"])
    op.create_index("ix_project_step_helpers_engineer_id", _HELPERS, ["engineer_id"])
    op.add_column(
        _RUN_STEPS, sa.Column("helpers", postgresql.JSONB(astext_type=sa.Text()), nullable=True)
    )
    op.add_column(
        _RUN_STEPS,
        sa.Column("helper_warnings", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        _OUTCOMES,
        sa.Column(
            "multi_resource", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
    )

    # --- ADR 0078 ---------------------------------------------------------------
    op.add_column(_TEMPLATES, sa.Column("project_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_workflow_step_templates_project_id_projects",
        _TEMPLATES,
        "projects",
        ["project_id"],
        ["id"],
    )
    op.create_index("ix_workflow_step_templates_project_id", _TEMPLATES, ["project_id"])
    op.add_column(
        _TEMPLATES,
        sa.Column("successor_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        _TEMPLATES,
        sa.Column("chamber_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        _TEMPLATES, sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.execute(
        "CREATE SEQUENCE project_step_id_seq START WITH 1 INCREMENT BY 1 MINVALUE 1 NO CYCLE"
    )
    op.drop_constraint(_SEQ_UNIQUE, _TEMPLATES, type_="unique")
    op.create_index(
        _SEQ_UNIQUE_PARTIAL,
        _TEMPLATES,
        ["workflow_id", "sequence_order"],
        unique=True,
        postgresql_where=sa.text("project_id IS NULL"),
    )
    op.drop_constraint(op.f(_SEQ_CHECK), _TEMPLATES, type_="check")
    op.create_check_constraint(
        op.f(_SEQ_CHECK),
        _TEMPLATES,
        "(project_id IS NULL AND sequence_order BETWEEN 1 AND 26) OR "
        "(project_id IS NOT NULL AND sequence_order BETWEEN 1 AND 36)",
    )


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM workflow_step_templates WHERE project_id IS NOT NULL) THEN
                RAISE EXCEPTION
                    'p76a downgrade refused: project-only steps exist (ADR 0078); '
                    'they cannot be stored by the older schema';
            END IF;
            -- P67-69-R01 (security L-2): never drop helper rows silently.
            IF EXISTS (SELECT 1 FROM project_step_helpers) THEN
                RAISE EXCEPTION
                    'p76a downgrade refused: step helpers exist (ADR 0077); '
                    'they cannot be stored by the older schema';
            END IF;
        END
        $$;
        """
    )
    op.drop_constraint(op.f(_SEQ_CHECK), _TEMPLATES, type_="check")
    op.create_check_constraint(op.f(_SEQ_CHECK), _TEMPLATES, "sequence_order BETWEEN 1 AND 26")
    op.drop_index(_SEQ_UNIQUE_PARTIAL, table_name=_TEMPLATES)
    op.create_unique_constraint(_SEQ_UNIQUE, _TEMPLATES, ["workflow_id", "sequence_order"])
    op.execute("DROP SEQUENCE IF EXISTS project_step_id_seq")
    op.drop_column(_TEMPLATES, "removed_at")
    op.drop_column(_TEMPLATES, "chamber_ids")
    op.drop_column(_TEMPLATES, "successor_ids")
    op.drop_index("ix_workflow_step_templates_project_id", table_name=_TEMPLATES)
    op.drop_constraint(
        "fk_workflow_step_templates_project_id_projects", _TEMPLATES, type_="foreignkey"
    )
    op.drop_column(_TEMPLATES, "project_id")

    op.drop_column(_OUTCOMES, "multi_resource")
    op.drop_column(_RUN_STEPS, "helper_warnings")
    op.drop_column(_RUN_STEPS, "helpers")
    op.drop_index("ix_project_step_helpers_engineer_id", table_name=_HELPERS)
    op.drop_index("ix_project_step_helpers_project_id", table_name=_HELPERS)
    op.drop_table(_HELPERS)
