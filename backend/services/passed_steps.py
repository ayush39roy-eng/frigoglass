"""Passed steps on the service side (P63-T03; ADR 0072, DOMAIN_RULES "Passed
steps" R63-1 … R63-8, I68; `docs/API_CONTRACT_P63.md`).

The rule lives in `backend/scheduling/passed.py` (`passed_step_ids`, the
pure R63-1 predicate). This module only adapts it to stored rows:

- `run_row_books_nothing(row)`: a stored `schedule_run_project_steps` row
  that books nothing — `skipped` or `passed`. A passed row has
  `duration_weeks = 0`, start = end = the marker week and no engineer /
  chamber / hold, so every reader that measures a row by its **span**
  (`start_week..end_week`) rather than `duration_weeks` must skip it here,
  exactly as it skips a skipped row (I68: no surface counts a passed row's
  length, load or remaining effort).
- `live_passed_step_ids(...)`: R63-1 on a project's **live**
  `ProjectWorkflowStep` rows (the register / dashboard current step, the
  I12 progress weight, the Workspace remaining weeks), with the same inputs
  the engine reads: the one skip predicate, `eff`, the signed copied gap
  (`plan_gap_weeks`, ignored on the workflow's first step) and the template
  DAG. A live answer rather than the active run's flag, so a progress edit
  shows at once (like the current step always did).

No I/O; no financial field is read.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Protocol

from models.enums import WorkflowStepKind
from models.project import Project
from models.workflow import ProjectWorkflowStep
from scheduling.passed import PassedStepRow, passed_step_ids
from services.workflow_durations import (
    live_step_effective_weeks,
    live_step_skipped,
    own_effort_kinds,
)

#: Served step status on exports for a passed row (R63-3).
PASSED_STATUS_LABEL = "Passed (not recorded)"


class _RunRow(Protocol):
    skipped: bool
    passed: bool


def run_row_books_nothing(row: _RunRow | Any) -> bool:
    """A stored run row that occupies nothing: skipped (I33) or passed (I68)."""

    return bool(row.skipped) or bool(getattr(row, "passed", False))


def _kind_value(kind: WorkflowStepKind | str) -> str:
    return kind.value if isinstance(kind, WorkflowStepKind) else str(kind)


def live_passed_step_ids(
    project: Project,
    rows: Iterable[ProjectWorkflowStep],
    *,
    kinds: Mapping[str, WorkflowStepKind | str],
    predecessors: Mapping[str, Sequence[str]],
) -> frozenset[str]:
    """R63-1 on one project's live rows. `kinds` / `predecessors` are the
    workflow templates' (by step id). Empty for a frozen, Cancelled or
    Commercialized project, and whenever no started step follows a Not
    Started one (the predicate's own short-cut)."""

    live = list(rows)
    if not live:
        return frozenset()
    kind_of = {r.step_template_id: _kind_value(kinds.get(r.step_template_id, "design"))
               for r in live}  # fmt: skip
    # ADR 0046 OR-1: the kinds that follow the project's own effort figure.
    own = own_effort_kinds(((r.step_template_id, r.effort_weeks) for r in live), kind_of)
    cert = project.certification_testing_required
    out_rows: list[PassedStepRow] = []
    for r in live:
        kind = kind_of[r.step_template_id]
        common: dict[str, Any] = {
            "plan_weeks": r.plan_weeks,
            "kind": WorkflowStepKind(kind),
            "certification_testing_required": cert,
            "own_effort": kind in own,
            "effort_weeks": r.effort_weeks,
            "excluded": r.excluded,
            "lab_hold_weeks": r.plan_lab_hold_weeks,
            # ADR 0073 R64-8: an added step never follows the figure.
            "step_id": r.step_template_id,
        }
        preds = tuple(predecessors.get(r.step_template_id, ()))
        out_rows.append(
            PassedStepRow(
                step_id=r.step_template_id,
                sequence_order=r.sequence_order,
                skipped=live_step_skipped(**common),
                status=r.status.value,
                eff_weeks=live_step_effective_weeks(**common),
                gap_weeks=r.plan_gap_weeks if preds else 0,
                predecessor_ids=preds,
                kind=kind,
            )
        )
    status = project.status.value if project.status is not None else ""
    try:
        return passed_step_ids(out_rows, frozen=bool(project.frozen), project_status=status)
    except ValueError:
        # A malformed live workflow (a row without its template); the run
        # rejects such a project too, so nothing is passed.
        return frozenset()
