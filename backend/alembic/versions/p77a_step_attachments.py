"""files and links per project step (P70-T02, ADR 0079)

Revision ID: p77a_step_attachments
Revises: p76a_helpers_project_steps
Create Date: 2026-12-26

ADR 0079 (DOMAIN_RULES "Steps & resources card and step attachments",
R70-6 / R70-7 / R70-10, I75).

SCHEMA ONLY. Additive: no business row is inserted, updated or deleted (the
hosted-data rule).

1. `project_files.step_id` VARCHAR(10) NULL (R70-6). No FK: a removed
   project-only step id (`PS-<n>`, never reused) or a step of another
   workflow after a hub change must stay storable (R70-9). Index
   `(project_id, step_id)`.
2. `project_step_links` (R70-7): `(id, project_id FK, step_id, url, title,
   created_by_user_id FK, created_at, removed_at, removed_by_user_id FK)`.
   Soft remove only (`removed_at`). Index `(project_id, step_id)`.

Downgrade drops both. It refuses (raises, nothing changed) while any link
row exists or any file has a `step_id` (R70-10): dropping them would delete
business data.

Constant SQL only; no interpolated values.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "p77a_step_attachments"
down_revision: str | Sequence[str] | None = "p76a_helpers_project_steps"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_FILES = "project_files"
_LINKS = "project_step_links"
_FILES_INDEX = "ix_project_files_project_id_step_id"
_LINKS_INDEX = "ix_project_step_links_project_id_step_id"


def upgrade() -> None:
    op.add_column(_FILES, sa.Column("step_id", sa.String(length=10), nullable=True))
    op.create_index(_FILES_INDEX, _FILES, ["project_id", "step_id"])

    op.create_table(
        _LINKS,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("step_id", sa.String(length=10), nullable=False),
        sa.Column("url", sa.String(length=2048), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("created_by_user_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("removed_by_user_id", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(
            ["project_id"], ["projects.id"], name="fk_project_step_links_project_id_projects"
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_project_step_links_created_by_user_id_users",
        ),
        sa.ForeignKeyConstraint(
            ["removed_by_user_id"],
            ["users.id"],
            name="fk_project_step_links_removed_by_user_id_users",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_project_step_links"),
        sa.CheckConstraint(
            "char_length(url) BETWEEN 1 AND 2048", name="ck_project_step_links_url_length"
        ),
        sa.CheckConstraint(
            "char_length(title) BETWEEN 1 AND 200", name="ck_project_step_links_title_length"
        ),
        sa.CheckConstraint(
            "(removed_at IS NULL) = (removed_by_user_id IS NULL)",
            name="ck_project_step_links_removed_pair",
        ),
    )
    op.create_index(_LINKS_INDEX, _LINKS, ["project_id", "step_id"])


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM project_step_links) THEN
                RAISE EXCEPTION
                    'p77a downgrade refused: step links exist (ADR 0079); '
                    'they cannot be stored by the older schema';
            END IF;
            IF EXISTS (SELECT 1 FROM project_files WHERE step_id IS NOT NULL) THEN
                RAISE EXCEPTION
                    'p77a downgrade refused: files are attached to steps (ADR 0079); '
                    'the older schema cannot store the step';
            END IF;
        END
        $$;
        """
    )
    op.drop_index(_LINKS_INDEX, table_name=_LINKS)
    op.drop_table(_LINKS)
    op.drop_index(_FILES_INDEX, table_name=_FILES)
    op.drop_column(_FILES, "step_id")
