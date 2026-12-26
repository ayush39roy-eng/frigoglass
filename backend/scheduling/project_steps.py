"""Project-only steps (ADR 0078 as ruled at P68-T02; DOMAIN_RULES "Project-only
steps", R69-2 ... R69-10, I74).

A project may carry its own steps, `ProjectInput.extra_steps` (`PS-<n>`), on
top of its workflow. This module builds the project's own workflow (R69-6 as
ruled):

- **DAG.** The workflow DAG, plus each PS step with its `predecessor_ids`,
  plus each PS step added to the predecessors of its `successor_ids` — in
  this project only.
- **Row order.** `ProjectInput.step_order` (every step id of the project, in
  the project's row order) gives each step its `sequence_order`; the walk
  order is Kahn's over the DAG, ties broken by `(sequence_order, step_id)`
  (`workflow.build_workflows`).
- **Checks.** PS ids match `PROJECT_STEP_ID_PATTERN`, are unique and are not
  workflow ids; a known kind; non-empty predecessors; predecessors and
  successors within the project; no self-reference; a successor is not also
  a predecessor; the row order is a permutation of the project's steps; no
  cycle; only the workflow's first step has no predecessor. A failure is a
  per-project `data_error` (`project_workflow` returns the message), never a
  run-wide `ValueError` (F14 / F15 / F16).
- **Lead time.** A PS step's length is its `StepTimingInput.lead_weeks`; the
  lead-time table is never read for a PS id (I74(c), `table_lead_weeks`).
- **Chambers** (R69-7 as ruled): a PS lab step's `chamber_ids` add its id to
  those chambers' `allowed_stages` in the run input only
  (`chambers_with_project_steps`).

A project with no `extra_steps` and no `step_order` takes the workflow as is,
so every pre-P69 run is byte-identical (I74(e)).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import replace
from typing import TYPE_CHECKING

from scheduling.types import (
    STEP_KINDS,
    ChamberInput,
    ProjectInput,
    WorkflowStepTemplate,
)

if TYPE_CHECKING:
    from scheduling.workflow import Workflow

#: R69-2 as ruled: a project-only step id.
PROJECT_STEP_ID_PATTERN = r"^PS-[1-9][0-9]{0,6}$"
_PS_RE = re.compile(PROJECT_STEP_ID_PATTERN)
#: R69-10: at most this many live project-only steps per project (enforced by
#: the server; the engine schedules whatever the input carries).
MAX_PROJECT_STEPS = 10


def is_project_step_id(step_id: object) -> bool:
    """R69-2: `step_id` is a project-only step id (`PS-<n>`, n >= 1, no
    leading zero, at most 7 digits)."""

    return isinstance(step_id, str) and _PS_RE.match(step_id) is not None


def project_step_ids(project: ProjectInput) -> frozenset[str]:
    """The ids of the project's own steps."""

    return frozenset(s.step_id for s in project.extra_steps)


def table_lead_weeks(
    project: ProjectInput,
    step_id: str,
    lead_time_table: Mapping[tuple[str, str, str], int],
) -> int | None:
    """The lead-time table value for one step of `project`, or None: never
    looked up for a project-only step (I74(c)) or a project without a
    category."""

    if step_id in project_step_ids(project) or project.category is None:
        return None
    return lead_time_table.get((project.workflow_id, project.category, step_id))


def has_own_workflow(project: ProjectInput) -> bool:
    """True when the project's workflow differs from its workflow template
    (it carries project-only steps or a row order)."""

    return bool(project.extra_steps or project.step_order)


def _templates(
    project: ProjectInput, workflow: Workflow
) -> tuple[tuple[WorkflowStepTemplate, ...], list[str]]:
    """The project's step templates (R69-6) and the shape errors found. The
    templates are built even when there are errors (tolerant), so a caller
    can still validate step ids against them."""

    errors: list[str] = []
    global_ids = set(workflow.steps_by_id)
    extra = project.extra_steps
    ps_ids: list[str] = []
    for s in extra:
        if not is_project_step_id(s.step_id):
            errors.append(f"project-only step id {s.step_id!r} is not PS-<n>")
        if s.step_id in global_ids:
            errors.append(f"project-only step id {s.step_id!r} is a workflow step id")
        if s.step_id in ps_ids:
            errors.append(f"project-only step {s.step_id!r} appears more than once")
        ps_ids.append(s.step_id)
        if s.kind not in STEP_KINDS:
            errors.append(
                f"project-only step {s.step_id!r}: kind {s.kind!r} is not one of {STEP_KINDS}"
            )
    all_ids = global_ids | set(ps_ids)

    order = list(project.step_order)
    if not extra:
        errors.append("step_order is set but the project has no project-only steps")
    elif sorted(order) != sorted(all_ids) or len(set(order)) != len(order):
        errors.append(
            "step_order must list every step of the project exactly once "
            f"(got {len(order)} ids for {len(all_ids)} steps)"
        )
    seq: dict[str, int] = {}
    for i, sid in enumerate(order, start=1):
        seq.setdefault(sid, i)
    fallback = len(order) + 1

    # Successor edges: each PS step joins its successors' predecessors.
    added_preds: dict[str, set[str]] = {}
    for s in sorted(extra, key=lambda e: str(e.step_id)):
        preds = set(s.predecessor_ids)
        if not s.predecessor_ids:
            errors.append(f"project-only step {s.step_id!r} has no predecessor")
        for p in s.predecessor_ids:
            if p == s.step_id:
                errors.append(f"project-only step {s.step_id!r} references itself")
            elif p not in all_ids:
                errors.append(
                    f"project-only step {s.step_id!r}: predecessor {p!r} is not a step "
                    "of the project"
                )
        for q in s.successor_ids:
            if q == s.step_id:
                errors.append(f"project-only step {s.step_id!r} lists itself as a successor")
            elif q not in all_ids:
                errors.append(
                    f"project-only step {s.step_id!r}: successor {q!r} is not a step of the project"
                )
            elif q in preds:
                errors.append(
                    f"project-only step {s.step_id!r}: {q!r} is both a predecessor and a successor"
                )
            else:
                added_preds.setdefault(q, set()).add(s.step_id)

    def with_added(step_id: str, preds: tuple[str, ...]) -> tuple[str, ...]:
        extra_preds = sorted(added_preds.get(step_id, set()) - set(preds))
        return tuple(preds) + tuple(extra_preds)

    templates: list[WorkflowStepTemplate] = []
    for g in workflow.steps:
        templates.append(
            replace(
                g,
                sequence_order=seq.get(g.step_id, fallback),
                predecessor_ids=with_added(g.step_id, g.predecessor_ids),
            )
        )
    for s in extra:
        if s.step_id in global_ids or any(t.step_id == s.step_id for t in templates):
            continue
        templates.append(
            WorkflowStepTemplate(
                workflow_id=workflow.workflow_id,
                step_id=s.step_id,
                code=s.code,
                name=s.code,
                kind=s.kind if s.kind in STEP_KINDS else "elapsed",
                sequence_order=seq.get(s.step_id, fallback),
                predecessor_ids=with_added(
                    s.step_id,
                    tuple(
                        dict.fromkeys(
                            p for p in s.predecessor_ids if p != s.step_id and p in all_ids
                        )
                    ),
                ),
            )
        )
    return tuple(templates), errors


def _lenient_workflow(workflow: Workflow, templates: tuple[WorkflowStepTemplate, ...]) -> Workflow:
    """A `Workflow` over `templates` that never raises (used only to validate
    step ids and to fill a data-error plan): steps in (sequence_order,
    step_id) order, that order as the walk, successors from the known
    predecessor edges."""

    from scheduling.workflow import Workflow as _Workflow

    steps = tuple(sorted(templates, key=lambda t: (t.sequence_order, t.step_id)))
    by_id = {t.step_id: t for t in steps}
    successors: dict[str, list[str]] = {t.step_id: [] for t in steps}
    for t in steps:
        for p in sorted(set(t.predecessor_ids)):
            if p in successors:
                successors[p].append(t.step_id)
    return _Workflow(
        workflow_id=workflow.workflow_id,
        steps=steps,
        steps_by_id=by_id,
        walk_order=tuple(t.step_id for t in steps),
        successors={k: tuple(v) for k, v in successors.items()},
    )


def project_workflow(project: ProjectInput, workflow: Workflow) -> tuple[Workflow, str | None]:
    """The project's own workflow (R69-6 as ruled) built from its workflow
    template `workflow`: `(workflow, None)` when valid, or `(lenient
    workflow, message)` when the project's DAG or row order is invalid (the
    caller reports a per-project `data_error`). A project with no
    project-only steps and no row order gets `workflow` itself. Idempotent:
    a workflow that already holds every PS id is returned as is."""

    if not has_own_workflow(project):
        return workflow, None
    if project.extra_steps and all(
        is_project_step_id(s.step_id) and s.step_id in workflow.steps_by_id
        for s in project.extra_steps
    ):
        # Already the project's own workflow. Only well-formed PS ids count, so
        # an extra step reusing a workflow id is always checked (and refused).
        return workflow, None
    from scheduling.workflow import build_workflows

    templates, errors = _templates(project, workflow)
    if errors:
        return _lenient_workflow(workflow, templates), "invalid project steps: " + "; ".join(errors)
    try:
        built = build_workflows(templates)[workflow.workflow_id]
    except ValueError as exc:
        return _lenient_workflow(workflow, templates), f"invalid project steps: {exc}"
    return built, None


def chambers_with_project_steps(
    chambers: tuple[ChamberInput, ...], projects: Iterable[ProjectInput]
) -> tuple[ChamberInput, ...]:
    """R69-7 as ruled: each chamber named in a project-only lab step's
    `chamber_ids` gains that step id in `allowed_stages`, in the run input
    only (the chamber row is never written). Unknown chamber ids are ignored.
    Returns `chambers` itself when no project-only lab step names a chamber,
    so every pre-P69 run is unchanged."""

    extra: dict[str, set[str]] = {}
    for p in projects:
        for s in p.extra_steps:
            if s.kind != "lab":
                continue
            for cid in s.chamber_ids:
                extra.setdefault(cid, set()).add(s.step_id)
    if not extra:
        return chambers
    return tuple(
        replace(
            c,
            allowed_stages=c.allowed_stages
            + tuple(sorted(extra[c.chamber_id] - set(c.allowed_stages))),
        )
        if c.chamber_id in extra
        else c
        for c in chambers
    )


__all__ = [
    "MAX_PROJECT_STEPS",
    "PROJECT_STEP_ID_PATTERN",
    "chambers_with_project_steps",
    "has_own_workflow",
    "is_project_step_id",
    "project_step_ids",
    "project_workflow",
    "table_lead_weeks",
]
