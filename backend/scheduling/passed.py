"""Passed steps (ADR 0072; DOMAIN_RULES "Passed steps", R63-1 ... R63-8, I68).

A step the project has already moved beyond is not scheduled again.

R63-1 (binding text in DOMAIN_RULES):

- `off(p, s)` is the step's start week in the project's own unconstrained
  timeline: week 0, the project's own `eff` lengths and effective (signed)
  gaps, skipped steps length 0, no capacity. It is computed by
  `template_timeline.template_timeline` (the same walk as
  `workflow.unconstrained_end_week` for a fresh project at FTE 1.0: release /
  gate, overlap with its start anchor, wait, and the R33-6 one-leader rule).
- A step X is **passed** iff
  - the project is not frozen and not Cancelled / Commercialized;
  - X is not skipped and is Not Started;
  - some step S with `sequence_order(S) > sequence_order(X)`, not skipped,
    In Progress / Blocked / Done, has `off(S) >= end(X)`, where `end(X) =
    G(X) = max(off(X) + eff(X), G(pred))` is X's pass-on end in the same
    timeline (ADR 0043; R63-1 as amended 2026-11-25 at P63-T02).
- A step that may still run in parallel with S through a negative gap is
  never passed by it (hosted B: H 0, I 0, J 2, K 3; a started J passes
  neither H nor I, whose pass-on end is 4).

R63-2 (applied by the schedulers through `workflow.StepPlan.passed`): a passed
step books nothing, its remaining is 0, it is complete for precedence and its
successors gate on `max(marker, release)` (it passes its upstream release
on, amended at P63-R01; `workflow.passed_release`); the marker week is the
smallest `actual_start_week` of the started steps that pass it. Its run row
has `passed = True`, duration 0, start = end = the marker, no engineer,
chamber or hold.

R63-8: "passed" is derived from the existing input; there is no input field.
A project with no started step after a Not Started one has no passed step,
and the timeline is not even computed for it, so every input without a passed
step schedules byte-identically.

This module is pure (no I/O) and deterministic (sorted iteration only). It
is usable from stored rows outside a run (`PassedStepRow`,
`passed_step_ids`) and from the engine's own project input
(`project_passed_step_ids`).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from scheduling.template_timeline import GAP_MAX_WEEKS, GAP_MIN_WEEKS, template_timeline
from scheduling.types import STEP_KINDS, ProjectInput, WorkflowStepTemplate
from scheduling.workflow import (
    LEAD_MAX_WEEKS,
    STATUS_BLOCKED,
    STATUS_DONE,
    STATUS_IN_PROGRESS,
    STATUS_NOT_STARTED,
    Workflow,
    analyse_project,
    build_workflows,
)

#: R63-1: a project in one of these statuses has no passed step.
PASSED_EXCLUDED_PROJECT_STATUSES: frozenset[str] = frozenset({"Cancelled", "Commercialized"})

#: R63-1: the stages of a step S that can pass an earlier step.
PASSING_STATUSES: frozenset[str] = frozenset({STATUS_IN_PROGRESS, STATUS_BLOCKED, STATUS_DONE})

#: The workflow id the offset walk builds its private workflow under.
_OFFSET_WORKFLOW_ID = "__passed_offsets__"


@dataclass(frozen=True)
class PassedStepRow:
    """One step of one project, as R63-1 reads it.

    - `step_id`, `sequence_order`, `predecessor_ids`, `kind`: the workflow
      template's step (`kind` is `design` / `lab` / `elapsed`; the offset walk
      keeps one design step at a time, R33-6, as `unconstrained_end_week`
      does).
    - `skipped`: the step's one skip predicate (`eff == 0`, an excluded step,
      certification off on a full-room lab step, ...).
    - `status`: the stored stage, `Not Started` / `In Progress` / `Blocked` /
      `Done` (any other value neither passes nor is passed).
    - `eff_weeks`: the project's effective length of the step (`eff`; read as
      0 when `skipped`).
    - `gap_weeks`: the project's signed gap before the step
      (`plan_gap_weeks`: `wait_weeks - overlap_weeks`; ignored on the
      workflow's first step).
    """

    step_id: str
    sequence_order: int
    skipped: bool
    status: str  # 'Not Started' | 'In Progress' | 'Blocked' | 'Done'
    eff_weeks: int
    gap_weeks: int
    predecessor_ids: tuple[str, ...]
    kind: str  # 'design' | 'lab' | 'elapsed'


def _clamp(value: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, value))


def step_start_offsets(rows: Sequence[PassedStepRow]) -> dict[str, int]:
    """`off(p, s)` for every row: the start week of each step in the
    project's own unconstrained timeline from week 0 (R63-1), keyed and
    ordered by step id. `ValueError` on a malformed workflow (a predecessor
    that is not a row, a cycle, a second step without predecessors)."""

    return _timeline(rows)[0]


def step_pass_on_ends(rows: Sequence[PassedStepRow]) -> dict[str, int]:
    """`end(p, s)` of R63-1 (amended 2026-11-25) for every row: the step's
    pass-on end in the same timeline, end-exclusive, `G(s) = max(off(s) +
    eff(s), G(pred))` (ADR 0043); a skipped step passes its release on.
    Keyed and ordered by step id."""

    return _timeline(rows)[1]


def _timeline(rows: Sequence[PassedStepRow]) -> tuple[dict[str, int], dict[str, int]]:
    """(`off`, `G`) over `rows`, both end-exclusive weeks from 0."""

    templates = tuple(
        WorkflowStepTemplate(
            workflow_id=_OFFSET_WORKFLOW_ID,
            step_id=r.step_id,
            code=r.step_id,
            name=r.step_id,
            # An unknown kind books like elapsed (no leader rule).
            kind=r.kind if r.kind in STEP_KINDS else "elapsed",
            sequence_order=r.sequence_order,
            predecessor_ids=tuple(r.predecessor_ids),
        )
        for r in sorted(rows, key=lambda r: (r.sequence_order, r.step_id))
    )
    if not templates:
        return {}, {}
    workflow = build_workflows(templates)[_OFFSET_WORKFLOW_ID]
    return _offsets_on(
        workflow,
        lengths={
            r.step_id: 0 if r.skipped else _clamp(r.eff_weeks, 0, LEAD_MAX_WEEKS) for r in rows
        },
        gaps={
            r.step_id: _clamp(r.gap_weeks, GAP_MIN_WEEKS, GAP_MAX_WEEKS)
            for r in rows
            if r.predecessor_ids
        },
    )


def _offsets_on(
    workflow: Workflow, *, lengths: Mapping[str, int], gaps: Mapping[str, int]
) -> tuple[dict[str, int], dict[str, int]]:
    timeline = template_timeline(workflow=workflow, lengths=lengths, gaps=gaps)
    by_id = {s.step_id: s for s in timeline.steps}
    g: dict[str, int] = {}
    for sid in workflow.walk_order:
        release = max((g[p] for p in workflow.steps_by_id[sid].predecessor_ids), default=0)
        g[sid] = max(by_id[sid].end_week, release)
    off = {sid: by_id[sid].start_week for sid in sorted(by_id)}
    return off, dict(sorted(g.items()))


def passing_step_ids(
    rows: Sequence[PassedStepRow], *, frozen: bool, project_status: str
) -> dict[str, tuple[str, ...]]:
    """R63-1 with its witnesses: passed step id -> the sorted ids of the
    started steps that pass it (the marker week is the smallest
    `actual_start_week` among them, R63-2). Keyed in `(sequence_order,
    step_id)` order. Empty when nothing is passed; the timeline is computed
    only when some started step follows some Not Started step in workflow
    order, so a project in the normal state costs nothing."""

    if frozen or project_status in PASSED_EXCLUDED_PROJECT_STATUSES:
        return {}
    ordered = sorted(rows, key=lambda r: (r.sequence_order, r.step_id))
    candidates = [r for r in ordered if not r.skipped and r.status == STATUS_NOT_STARTED]
    started = [r for r in ordered if not r.skipped and r.status in PASSING_STATUSES]
    if not any(s.sequence_order > x.sequence_order for x in candidates for s in started):
        return {}
    off, end = _timeline(rows)
    out: dict[str, tuple[str, ...]] = {}
    for x in candidates:
        # R63-1 (amended 2026-11-25): S passes X only if, in the project's own
        # plan, S starts once X (with everything X passes on) has finished.
        passers = tuple(
            sorted(
                s.step_id
                for s in started
                if s.sequence_order > x.sequence_order and off[s.step_id] >= end[x.step_id]
            )
        )
        if passers:
            out[x.step_id] = passers
    return out


def passed_step_ids(
    rows: Sequence[PassedStepRow], *, frozen: bool, project_status: str
) -> frozenset[str]:
    """R63-1: the ids of the project's passed steps (empty for a frozen,
    Cancelled or Commercialized project). Pure; usable from stored rows."""

    return frozenset(passing_step_ids(rows, frozen=frozen, project_status=project_status))


def project_passed_step_ids(
    project: ProjectInput,
    workflow: Workflow,
    lead_time_table: Mapping[tuple[str, str, str], int],
) -> frozenset[str]:
    """R63-1 on the engine's own project input: exactly the steps a run marks
    `passed` for `project` (`workflow.analyse_project`'s `StepPlan.passed`).
    A project rejected for a progress data error has none (it gets no rows)."""

    plan = analyse_project(project, workflow, lead_time_table)
    return frozenset(sid for sid, sp in plan.steps.items() if sp.passed)
