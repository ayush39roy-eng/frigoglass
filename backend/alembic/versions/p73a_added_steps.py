"""added workflow steps: sequence_order 1..26, added steps never revive a weight (ADR 0073)

Revision ID: p73a_added_steps
Revises: p72a_passed_steps
Create Date: 2026-12-10

ADR 0073 (owner 2026-12-10, DOMAIN_RULES "Added workflow steps" R64-1 …
R64-12): a Super Admin can add a step (O–Z) to a workflow, so a workflow has
14 to 26 steps.

SCHEMA AND FUNCTION ONLY. Additive: no business row is inserted, updated or
deleted (the hosted-data rule).

1. `workflow_step_templates`: the CHECK `sequence_order BETWEEN 1 AND 14`
   (`ck_workflow_step_templates_sequence_order_range`) becomes `BETWEEN 1
   AND 26` (R64-2). `project_workflow_steps.sequence_order` and the run rows
   carry no such CHECK (only the per-project UNIQUE), so nothing else
   changes.
2. The `workflow_lead_times_effort_weight()` trigger function (p33b, body
   replaced by p70a) keeps the ADR 0070 revive (0 -> weeks) for steps A–N
   only. An added step's split weight is 0 and immutable (R64-6): it is
   outside the effort split (R64-8), so an UPDATE that changes it raises
   SQLSTATE 23514 / `ck_workflow_lead_times_effort_weight_immutable`, as any
   other forbidden weight change. INSERT is unchanged (a NULL weight takes
   `weeks`; the add-step endpoint inserts 0 explicitly).

Downgrade restores the p70a function body and the 1..14 CHECK. The CHECK
cannot be restored while a workflow has an added step at position 15..26
(Postgres refuses, nothing is changed); there is no data migration back.

Constant SQL only; no interpolated values.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "p73a_added_steps"
down_revision: str | Sequence[str] | None = "p72a_passed_steps"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "workflow_step_templates"
_CHECK = "ck_workflow_step_templates_sequence_order_range"

_ADDED_STEP_FN_SQL = """
CREATE OR REPLACE FUNCTION workflow_lead_times_effort_weight() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.effort_weight_weeks IS NULL THEN
            NEW.effort_weight_weeks := NEW.weeks;
        END IF;
    ELSIF NEW.effort_weight_weeks IS DISTINCT FROM OLD.effort_weight_weeks THEN
        IF NOT (
            OLD.effort_weight_weeks = 0
            AND NEW.weeks > 0
            AND NEW.effort_weight_weeks = NEW.weeks
            AND OLD.step_id ~ '-[A-N]$'
        ) THEN
            RAISE EXCEPTION
                'workflow_lead_times.effort_weight_weeks is immutable (%/%/%: % -> %)',
                OLD.workflow_id, OLD.category, OLD.step_id,
                OLD.effort_weight_weeks, NEW.effort_weight_weeks
                USING ERRCODE = '23514',
                      CONSTRAINT = 'ck_workflow_lead_times_effort_weight_immutable';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;
"""

#: The p70a body, verbatim (downgrade).
_P70A_FN_SQL = """
CREATE OR REPLACE FUNCTION workflow_lead_times_effort_weight() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.effort_weight_weeks IS NULL THEN
            NEW.effort_weight_weeks := NEW.weeks;
        END IF;
    ELSIF NEW.effort_weight_weeks IS DISTINCT FROM OLD.effort_weight_weeks THEN
        IF NOT (
            OLD.effort_weight_weeks = 0
            AND NEW.weeks > 0
            AND NEW.effort_weight_weeks = NEW.weeks
        ) THEN
            RAISE EXCEPTION
                'workflow_lead_times.effort_weight_weeks is immutable (%/%/%: % -> %)',
                OLD.workflow_id, OLD.category, OLD.step_id,
                OLD.effort_weight_weeks, NEW.effort_weight_weeks
                USING ERRCODE = '23514',
                      CONSTRAINT = 'ck_workflow_lead_times_effort_weight_immutable';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;
"""


def upgrade() -> None:
    op.drop_constraint(op.f(_CHECK), _TABLE, type_="check")
    op.create_check_constraint(op.f(_CHECK), _TABLE, "sequence_order BETWEEN 1 AND 26")
    op.execute(_ADDED_STEP_FN_SQL)


def downgrade() -> None:
    op.execute(_P70A_FN_SQL)
    op.drop_constraint(op.f(_CHECK), _TABLE, type_="check")
    op.create_check_constraint(op.f(_CHECK), _TABLE, "sequence_order BETWEEN 1 AND 14")
