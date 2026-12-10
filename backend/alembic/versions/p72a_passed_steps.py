"""passed steps: run-row `passed` flag + the 26-S0596-14 TF-2 data fix (P63-T03, ADR 0072)

Revision ID: p72a_passed_steps
Revises: p71a_lab_hold_weeks
Create Date: 2026-11-25

ADR 0072 (Accepted 2026-11-25), DOMAIN_RULES "Passed steps" R63-2 / R63-7 /
I68, `docs/API_CONTRACT_P63.md`.

**Schema (additive).** `schedule_run_project_steps.passed` BOOLEAN NOT NULL
server default false (R63-2: the engine's `StepSchedule.passed`). Every row
written before this revision reads false, so stored runs are unchanged.

**Data fix (R63-7, owner 2026-11-25 "Reset TF-2 to Not Started"; the owner
approved this one hosted progress write).** Project `external_code`
'26-S0596-14', stage PDD-K (TF-2) goes back to Not Started (percent 0, actual
start / end NULL, remaining override NULL, hold reason NULL) **only if** it
is still In Progress with `actual_start_week = 41` AND the project's PDD-B is
still In Progress (the state the 19 Nov current-step move left behind, ADR
0072 Context). Anything else — the project missing, someone already fixed
it, the project moved on — is a no-op that writes nothing.

When it applies, in alembic's transaction:

1. the stage row is reset (constant SQL, bound parameters);
2. one `project_stage.update` audit row, the shape of
   `api.routers.workspace._stage_state` (entity `ProjectWorkflowStep`,
   the hold reason by length only), `reason = adr_0072_data_fix` in
   `after_state`, actor NULL;
3. ADR 0041 R3 / R6: a started flag flipped, so the project's effort split is
   re-derived exactly as the stage PATCH would (trigger `stage_status`) — only
   when it has a figure or a stored effort value and is not frozen, with the
   engine's split and the ADR 0070 hold-back (pure functions, as p71a). Audit
   `project.effort_rederived` only when a value changed;
4. `projects.schedule_stale = true`. No run is dispatched.

**Idempotent.** After the fix the guard no longer matches, so a second pass
writes nothing.

**Downgrade** drops the column only. The data fix is not reverted; its audit
row records every before value.

No financial field is read or written.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from alembic import op

revision: str = "p72a_passed_steps"
down_revision: str | Sequence[str] | None = "p71a_lab_hold_weeks"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_RUN_STEPS = "schedule_run_project_steps"
_NOTES = "ADR 0072: passed steps, R63-7 data fix (migration p72a_passed_steps)"

FIX_EXTERNAL_CODE = "26-S0596-14"
FIX_STEP = "PDD-K"
GUARD_STEP = "PDD-B"
FIX_ACTUAL_START = 41
REASON_DATA_FIX = "adr_0072_data_fix"
TRIGGER_STAGE_STATUS = "stage_status"

_NOT_STARTED = "Not Started"
_IN_PROGRESS = "In Progress"

# --- SQL (constant; every value is a bound parameter) --------------------------------------------

_PROJECT = sa.text(
    "SELECT p.id, p.hub_id, p.category, p.frozen, p.design_effort_weeks, "
    "p.lab_effort_weeks, p.certification_testing_required, "
    "CASE WHEN h.is_oem THEN 'OEM' ELSE 'PDD' END AS workflow_id "
    "FROM projects p JOIN hubs h ON h.id = p.hub_id WHERE p.external_code = :code"
)
_STEPS = sa.text(
    "SELECT id, step_template_id, sequence_order, status::text AS status, percent_complete, "
    "actual_start_week, actual_end_week, remaining_weeks_override, blocked_reason, excluded, "
    "effort_weeks, plan_weeks, plan_lab_hold_weeks "
    "FROM project_workflow_steps WHERE project_id = :pid ORDER BY sequence_order FOR UPDATE"
)
_RESET = sa.text(
    "UPDATE project_workflow_steps SET status = 'Not Started', percent_complete = 0, "
    "actual_start_week = NULL, actual_end_week = NULL, remaining_weeks_override = NULL, "
    "blocked_reason = NULL WHERE id = :id"
)
_KINDS = sa.text(
    "SELECT id, kind::text AS kind FROM workflow_step_templates WHERE workflow_id = :wf"
)
_WEIGHTS = sa.text(
    "SELECT step_id, effort_weight_weeks FROM workflow_lead_times "
    "WHERE workflow_id = :wf AND category = :cat"
)
_SET_EFFORT = sa.text("UPDATE project_workflow_steps SET effort_weeks = :effort WHERE id = :id")
_STALE_ONE = sa.text("UPDATE projects SET schedule_stale = true WHERE id = :id")
_INSERT_AUDIT = sa.text(
    "INSERT INTO audit_log_entries "
    "(id, actor_user_id, action, entity_type, entity_id, hub_id, before_state, "
    "after_state, notes) VALUES (:id, NULL, :action, :entity_type, :entity_id, "
    ":hub_id, CAST(:before AS jsonb), CAST(:after AS jsonb), :notes)"
)


class FixResult:
    """What the data fix did (for the tests and the log). A plain class:
    alembic loads this module outside `sys.modules`."""

    def __init__(self) -> None:
        self.applied = False
        self.rederived = False


def _audit(
    bind: Connection, *, action: str, entity_type: str, entity_id: str, hub_id: Any,
    before: Any, after: Any,
) -> None:  # fmt: skip
    bind.execute(
        _INSERT_AUDIT,
        {
            "id": uuid.uuid4(),
            "action": action,
            "entity_type": entity_type,
            "entity_id": entity_id,
            "hub_id": hub_id,
            "before": json.dumps(before, sort_keys=True, default=str),
            "after": json.dumps(after, sort_keys=True, default=str),
            "notes": _NOTES,
        },
    )


def _stage_state(project_id: Any, row: dict[str, Any]) -> dict[str, Any]:
    """`api.routers.workspace._stage_state` on a raw row (the hold reason by
    length only: free text, possibly personal data, immutable log)."""

    reason = row["blocked_reason"]
    return {
        "project_id": str(project_id),
        "step_id": row["step_template_id"],
        "status": row["status"],
        "percent_complete": row["percent_complete"],
        "actual_start_week": row["actual_start_week"],
        "actual_end_week": row["actual_end_week"],
        "remaining_weeks_override": row["remaining_weeks_override"],
        "blocked_reason_length": len(reason) if reason else 0,
    }


def _as_decimal(value: Any) -> Decimal | None:
    return None if value is None else Decimal(str(value))


def _figure(value: Any) -> str | None:
    return None if value is None else str(value)


def _split_state(split: Any) -> dict[str, Any]:
    return {
        "applied": split.applied,
        "not_applied_reason": split.not_applied_reason,
        "target_weeks": split.target_weeks,
        "raised_step_ids": list(split.raised_step_ids),
    }


def _rederive(bind: Connection, project: dict[str, Any], rows: list[dict[str, Any]]) -> bool:
    """ADR 0041 R3 / R6 after the reset (module docstring step 3). Returns
    True when a stored effort value changed. A split R7 would reject leaves
    the effort unchanged (it cannot: a status change never raises a step)."""

    has_figure = (
        project["design_effort_weeks"] is not None or project["lab_effort_weeks"] is not None
    )
    if project["frozen"] or not (has_figure or any(r["effort_weeks"] is not None for r in rows)):
        return False

    from scheduling.effort_split import EffortSplitRejected, EffortStepInput, derive_project_effort
    from services.project_effort import HoldBackStep, held_out

    wf, cat = project["workflow_id"], project["category"]
    kinds = {r["id"]: r["kind"] for r in bind.execute(_KINDS, {"wf": wf}).mappings()}
    weights = {
        r["step_id"]: int(r["effort_weight_weeks"])
        for r in bind.execute(_WEIGHTS, {"wf": wf, "cat": cat}).mappings()
    }
    kind_of = {r["step_template_id"]: kinds.get(r["step_template_id"], "elapsed") for r in rows}
    held = held_out(
        HoldBackStep(
            step_id=r["step_template_id"],
            kind=kind_of[r["step_template_id"]],
            weight=weights.get(r["step_template_id"], 0),
            excluded=bool(r["excluded"]),
            not_started=r["status"] == _NOT_STARTED,
            effort_weeks=r["effort_weeks"],
            plan_weeks=r["plan_weeks"],
            lab_hold_weeks=r["plan_lab_hold_weeks"],
        )
        for r in rows
    )
    try:
        derivation = derive_project_effort(
            design_effort_weeks=_as_decimal(project["design_effort_weeks"]),
            lab_effort_weeks=_as_decimal(project["lab_effort_weeks"]),
            certification_testing_required=bool(project["certification_testing_required"]),
            steps=tuple(
                EffortStepInput(
                    step_id=r["step_template_id"],
                    sequence_order=r["sequence_order"],
                    kind=kind_of[r["step_template_id"]],
                    lead_weeks=weights.get(r["step_template_id"], 0),
                    started=r["status"] != _NOT_STARTED,
                    excluded=bool(r["excluded"]) or r["step_template_id"] in held,
                    lab_hold_weeks=r["plan_lab_hold_weeks"],
                )
                for r in rows
            ),
        )
    except EffortSplitRejected:
        return False
    wanted = derivation.effort_weeks_by_step()
    before = {r["step_template_id"]: r["effort_weeks"] for r in rows}
    after = {r["step_template_id"]: wanted.get(r["step_template_id"]) for r in rows}
    if before == after:
        return False
    for r in rows:
        if r["effort_weeks"] != after[r["step_template_id"]]:
            bind.execute(_SET_EFFORT, {"effort": after[r["step_template_id"]], "id": r["id"]})
            r["effort_weeks"] = after[r["step_template_id"]]
    state = {
        "project_id": str(project["id"]),
        "design_effort_weeks": _figure(project["design_effort_weeks"]),
        "lab_effort_weeks": _figure(project["lab_effort_weeks"]),
        "certification_testing_required": bool(project["certification_testing_required"]),
        "category": cat,
    }
    _audit(
        bind, action="project.effort_rederived", entity_type="Project",
        entity_id=str(project["id"]), hub_id=project["hub_id"],
        before={**state, "effort_weeks": dict(sorted(before.items()))},
        after={
            **state,
            "effort_weeks": dict(sorted(after.items())),
            "design_split": _split_state(derivation.design),
            "lab_split": _split_state(derivation.lab),
            "trigger": TRIGGER_STAGE_STATUS,
        },
    )  # fmt: skip
    return True


def run_data_fix(bind: Connection) -> FixResult:
    """R63-7 (module docstring), on the caller's transaction (alembic's)."""

    result = FixResult()
    found = bind.execute(_PROJECT, {"code": FIX_EXTERNAL_CODE}).mappings().first()
    if found is None:
        return result
    project: dict[str, Any] = dict(found)
    rows = [dict(r) for r in bind.execute(_STEPS, {"pid": project["id"]}).mappings()]
    by_step = {r["step_template_id"]: r for r in rows}
    target, guard = by_step.get(FIX_STEP), by_step.get(GUARD_STEP)
    if (
        target is None
        or guard is None
        or target["status"] != _IN_PROGRESS
        or target["actual_start_week"] != FIX_ACTUAL_START
        or guard["status"] != _IN_PROGRESS
    ):
        return result

    before = _stage_state(project["id"], target)
    bind.execute(_RESET, {"id": target["id"]})
    target.update(
        status=_NOT_STARTED, percent_complete=0, actual_start_week=None, actual_end_week=None,
        remaining_weeks_override=None, blocked_reason=None,
    )  # fmt: skip
    _audit(
        bind, action="project_stage.update", entity_type="ProjectWorkflowStep",
        entity_id=str(target["id"]), hub_id=project["hub_id"],
        before=before,
        after={**_stage_state(project["id"], target), "reason": REASON_DATA_FIX},
    )  # fmt: skip
    result.rederived = _rederive(bind, project, rows)
    bind.execute(_STALE_ONE, {"id": project["id"]})
    result.applied = True
    return result


def upgrade() -> None:
    op.add_column(
        _RUN_STEPS,
        sa.Column("passed", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    run_data_fix(op.get_bind())


def downgrade() -> None:
    op.drop_column(_RUN_STEPS, "passed")
