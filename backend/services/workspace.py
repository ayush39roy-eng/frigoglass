"""Project Workspace read model and rules (P9-T03; docs/API_CONTRACT_P9.md §7;
DOMAIN_RULES "Per-stage progress capture"; ADR 0006).

Where each figure comes from:

- **Health badge (I13):** only the active run's stored outcome and step rows
  for the project, via `health_badge`. Nothing is re-scheduled here.
- **Planned weeks, chamber, overrun:** the active run's `ScheduleRunProjectStep`.
- **Actuals, status, percent, override, blocked reason:** the live
  `ProjectWorkflowStep` (the planner's inputs).
- **progress_pct (I12, ruling 3):** always the one duration-weighted formula
  (`services.progress.project_progress_pct`, the single call site for the
  scheduler's shared function) over the stored percents, frozen projects
  included, with skipped steps weighted 0. A progress edit therefore shows
  up at once and always equals the scheduler's figure for the same inputs.
- **Remaining weeks:** `scheduling.workflow.derive_remaining`, the
  scheduler's own function. It is called, not re-implemented.

**Row scoping (P3-T03 pattern).** `get_scoped_project_or_404` applies the hub
filter for hub-scoped callers and the "own assignments" filter for an
Engineer (`services.hub_scope.is_engineer_self_scoped`). An Engineer's own
assignments are the projects they lead, plus the projects where the active
run assigns them a step. Out of scope and nonexistent both give 404.

**Names (ADR 0028 amendment, P15-R01).** Every person name this surface returns
(stage assignees, comment authors, uploaders, activity actors) is served to any
reader who can read the project; the P3-T09 own-name-only rule is lifted.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from api.deps import principal_can
from core.principal import Principal
from core.rbac import Action, Surface
from models.audit import AuditLogEntry
from models.chamber import Chamber
from models.engineer import Engineer
from models.enums import WorkflowStepKind, WorkflowStepStatus
from models.hub import Hub
from models.priority import PriorityScore
from models.project import Project
from models.schedule import ScheduleRun, ScheduleRunProjectOutcome, ScheduleRunProjectStep
from models.user import User
from models.workflow import ProjectWorkflowStep, WorkflowStepTemplate, project_templates_filter
from models.workspace import ProjectComment, ProjectFile
from scheduling.weeks import plan_year_end_week
from scheduling.workflow import derive_remaining, fte_span, is_valid_fte
from schemas.workspace import (
    ActivityComment,
    ActivityEvent,
    CommentRead,
    FileRead,
    HealthBadge,
    WorkspacePriorityScore,
    WorkspaceProject,
    WorkspaceRead,
    WorkspaceSchedule,
    WorkspaceStage,
)
from services.active_run import get_active_run, slip_weeks
from services.band_rank import OVERALL_RANK_FIELDS, band_sizes, with_band_size
from services.display_labels import stage_status_label
from services.hub_scope import hub_scope_filter, is_engineer_self_scoped, is_hub_in_scope
from services.outcome_buckets import outcome_bucket
from services.passed_steps import live_passed_step_ids, run_row_books_nothing
from services.priority_applicability import served_priority_label
from services.priority_capacity_fill import compute_capacity_fill
from services.progress import project_progress_pct
from services.project_access import effective_project_access
from services.run_row_leaders import books_engineer_filter
from services.schedule_readiness import served_outcome_label
from services.scoring_rubric import (
    dimension_score_models,
    is_scored,
    load_rubric,
    missing_keys,
    served_rubric_version,
)
from services.workflow_durations import (
    display_duration_weeks,
    live_step_effective_weeks,
    live_step_skipped,
    own_effort_kinds,
)

COMMENT_EDIT_WINDOW = timedelta(minutes=15)
ACTIVITY_DEFAULT_LIMIT = 50
ACTIVITY_MAX_LIMIT = 200
#: Audit actions for comments are not shown as events: the comment itself is
#: already in the feed.
_COMMENT_ACTION_PREFIX = "project_comment."
_FINANCIAL_FIELDS = ("customer_name", "tcogs_eur", "selling_price_eur", "gross_margin_pct")


# --- Pure helpers ---------------------------------------------------------------------


def is_step_skipped(
    plan_weeks: int,
    kind: WorkflowStepKind,
    cert_required: bool,
    *,
    own_effort: bool,
    effort_weeks: int | None,
    excluded: bool = False,
    lab_hold_weeks: int | None = None,
    step_id: str | None = None,
) -> bool:
    """THE service-side skip predicate (ADR 0041 R5 as revised by ADR 0046
    §B / OR-2; contract P33 F4; R35-1) on `(plan_weeks, kind, cert,
    own_effort, effort_weeks, excluded)`: an excluded step (P35), a lab step
    on a project without certification testing, an own-effort step whose
    share is 0 or absent, or another step whose copy is 0
    (`services.workflow_durations.live_step_skipped`). Every service-side
    caller passes a live row (`row_is_skipped`). ADR 0071: `lab_hold_weeks`
    is the row's `plan_lab_hold_weeks` (a `partialRoom` step is never
    cert-skipped, R62-2)."""

    return live_step_skipped(
        plan_weeks=plan_weeks,
        kind=kind,
        certification_testing_required=cert_required,
        own_effort=own_effort,
        effort_weeks=effort_weeks,
        excluded=excluded,
        lab_hold_weeks=lab_hold_weeks,
        # ADR 0073 R64-8: an added step never follows the figure.
        step_id=step_id,
    )


def row_own_effort_kinds(
    rows: Iterable[ProjectWorkflowStep], kind_of: Mapping[str, object]
) -> frozenset[str]:
    """ADR 0046 OR-1 over one project's live rows: the kinds (`"design"` /
    `"lab"`) whose steps follow the project's own effort figure
    (`services.workflow_durations.own_effort_kinds`). `kind_of` maps a step
    id to its kind (enum, value, or a template carrying `.kind`)."""

    kinds = {
        sid: getattr(k, "kind", k) for sid, k in kind_of.items()
    }
    return own_effort_kinds(((r.step_template_id, r.effort_weeks) for r in rows), kinds)


async def project_own_effort_kinds(db: AsyncSession, project_id: uuid.UUID) -> frozenset[str]:
    """`row_own_effort_kinds` of one stored project, in one query (the kinds
    of its steps that carry a non-null `effort_weeks`)."""

    rows = (
        await db.execute(
            select(WorkflowStepTemplate.kind)
            .join(
                ProjectWorkflowStep,
                ProjectWorkflowStep.step_template_id == WorkflowStepTemplate.id,
            )
            .where(
                ProjectWorkflowStep.project_id == project_id,
                ProjectWorkflowStep.effort_weeks.is_not(None),
            )
            .distinct()
        )
    ).scalars()
    return frozenset(k.value for k in rows if k.value in ("design", "lab"))


def row_is_skipped(
    row: ProjectWorkflowStep,
    kind: WorkflowStepKind,
    cert_required: bool,
    *,
    own_effort: bool,
) -> bool:
    """`is_step_skipped` of a live `ProjectWorkflowStep` row. `own_effort` is
    `ownEffort(p, kind)` (`row_own_effort_kinds`)."""

    return is_step_skipped(
        row.plan_weeks,
        kind,
        cert_required,
        own_effort=own_effort,
        effort_weeks=row.effort_weeks,
        excluded=row.excluded,
        lab_hold_weeks=row.plan_lab_hold_weeks,
        step_id=getattr(row, "step_template_id", None),
    )


def row_effective_weeks(
    row: ProjectWorkflowStep,
    kind: WorkflowStepKind,
    cert_required: bool,
    *,
    own_effort: bool,
) -> int:
    """`eff(p, s)` of a live row (0 when skipped; DOMAIN_RULES §B): the
    duration used as the remaining-duration base and the roll-up weight
    (I12)."""

    return live_step_effective_weeks(
        plan_weeks=row.plan_weeks,
        kind=kind,
        certification_testing_required=cert_required,
        own_effort=own_effort,
        effort_weeks=row.effort_weeks,
        excluded=row.excluded,
        lab_hold_weeks=row.plan_lab_hold_weeks,
        step_id=getattr(row, "step_template_id", None),
    )


def row_calculated_weeks(
    row: ProjectWorkflowStep, kind: WorkflowStepKind, cert_required: bool
) -> int:
    """P35 (D35-1): `eff(p, s)` of a live row as if the project had NO effort
    figure of its own, i.e. `row_effective_weeks` with `own_effort=False`:
    the project's template copy (`plan_weeks`, P33-T08), 0 for a 0-length step or a lab step without
    certification testing. Summed per kind it is the "calculated" design /
    lab time the Projects register shows beside `design_effort_weeks` /
    `lab_effort_weeks`; clearing the figure ("reset") returns the project to
    it (OR-5 re-copies the template onto the not-reached steps).

    R35-12 (P35): an excluded step adds 0 (R35-1's `eff` with the figure
    ignored)."""

    return live_step_effective_weeks(
        plan_weeks=row.plan_weeks,
        kind=kind,
        certification_testing_required=cert_required,
        own_effort=False,
        effort_weeks=None,
        excluded=row.excluded,
        lab_hold_weeks=row.plan_lab_hold_weeks,
    )


def planned_span_weeks(duration_weeks: int, span_fte: float | None) -> int:
    """The elapsed weeks a step is planned to take (ADR 0032): the FTE-stretched
    `fte_span(duration, fte)` when `span_fte` is given (a design row of a
    non-frozen project, `fte` = its leader's), else `duration` (lab, elapsed,
    frozen). An FTE that is not `is_valid_fte` cannot occur on a scheduled
    design row (the run rejects it as a data error), so it falls back to the
    unstretched duration rather than dividing.
    """

    if span_fte is not None and is_valid_fte(span_fte):
        return fte_span(duration_weeks, span_fte)
    return duration_weeks


def stage_overrun(
    run_step: ScheduleRunProjectStep | None,
    live: ProjectWorkflowStep | None,
    span_fte: float | None = None,
) -> int | None:
    """Weeks past the stage's planned elapsed span in the active run:
    `(actual_end_week if Done else run end) − planned_end`, floored at 0.
    `None` for a skipped step or when the run has no row.

    `planned_end` (ADR 0032, FTE gates speed):
    - a `Not Started` stage: the run's own stored `end_week`, which already
      carries the FTE stretch the scheduler applied, so a sub-1.0 FTE leader
      never reads as an overrun by itself;
    - otherwise (`In Progress` / `Blocked` / `Done`, whose stored row starts
      at the recorded actual start, or no live row):
      `run start + planned_span_weeks(duration, span_fte) − 1`, where
      `span_fte` is the leader's FTE for a design row of a non-frozen project
      (see `row_span_fte`) and `None` otherwise.
    """

    if run_step is None or run_step.skipped or run_step.duration_weeks == 0:
        return None
    end = run_step.end_week
    if (
        live is not None
        and live.status == WorkflowStepStatus.DONE
        and live.actual_end_week is not None
    ):
        end = live.actual_end_week
    if live is not None and live.status == WorkflowStepStatus.NOT_STARTED:
        planned_end = run_step.end_week
    else:
        planned_end = (
            run_step.start_week + planned_span_weeks(run_step.duration_weeks, span_fte) - 1
        )
    return max(0, end - planned_end)


def row_span_fte(
    run_step: ScheduleRunProjectStep,
    fte_by_engineer: Mapping[uuid.UUID, float] | None,
    *,
    frozen: bool,
) -> float | None:
    """The FTE that stretches this run row (ADR 0032), or `None` when it is
    not stretched. The run's own stored `span_fte` wins (P20-T02). For rows
    persisted before it existed, the assigned engineer's current FTE is
    used: only a design row books an engineer (the project's leader,
    `assigned_engineer_id`), and a frozen project is never stretched (I10).
    Lab / elapsed / skipped rows have no engineer."""

    if frozen or run_step.assigned_engineer_id is None:
        return None
    # P40 (ADR 0054 R40-3): a pinned row sits on its pin; no FTE span.
    if run_step.pinned:
        return None
    # ADR 0074 (R65-8): a span across a leader handover has no single FTE.
    if getattr(run_step, "leader_segments", None):
        return None
    # ADR 0075 (R66-5): a team row runs at its stored `F` (`span_fte`); a
    # row without one is not re-derived from a single engineer.
    if getattr(run_step, "leader_team", None):
        return float(run_step.span_fte) if run_step.span_fte is not None else None
    if run_step.span_fte is not None:
        return float(run_step.span_fte)
    if fte_by_engineer is None:
        return None
    return fte_by_engineer.get(run_step.assigned_engineer_id)


async def engineer_ftes_for_rows(
    db: AsyncSession, run_steps: Iterable[ScheduleRunProjectStep]
) -> dict[uuid.UUID, float]:
    """`{engineer_id: fte}` for every engineer a run row assigns (one query)."""

    ids = {s.assigned_engineer_id for s in run_steps if s.assigned_engineer_id is not None}
    if not ids:
        return {}
    rows = (await db.execute(select(Engineer.id, Engineer.fte).where(Engineer.id.in_(ids)))).all()
    return {eid: float(fte) for eid, fte in rows}


def health_badge(
    outcome: ScheduleRunProjectOutcome | None,
    run_steps: Sequence[ScheduleRunProjectStep],
    live_by_step: dict[str, ProjectWorkflowStep],
    run_current_week: int,
    *,
    fte_by_engineer: Mapping[uuid.UUID, float] | None = None,
    frozen: bool = False,
) -> HealthBadge:
    """DOMAIN_RULES "Health badge" (I13), from the active run's stored rows:

    - no outcome, or no finish week (excluded, rejected as a data error) →
      `unscheduled`;
    - `left_out` → `left_out`;
    - `blocked` (a Blocked stage held the project) → `blocked` (ruling 5);
    - projected finish (`last_step_end + delay`, delay terminal per ADR 0004)
      after the run's plan-year end → `off_track`;
    - any stage overrunning its planned span (`stage_overrun`; ADR 0032: a
      design stage's planned span is FTE-stretched, so pass the assigned
      engineers' `fte_by_engineer` and the project's `frozen` flag), or any
      stage the run ends before its current week that is not Done (overdue)
      → `at_risk`;
    - otherwise `on_track`.
    """

    if outcome is None:
        return "unscheduled"
    if outcome.left_out:
        return "left_out"
    # Gate remediation ruling 5: after Left Out, before the finish-week rules.
    if outcome.blocked:
        return "blocked"
    if outcome.last_step_end_week is None:
        return "unscheduled"
    finish = outcome.last_step_end_week + outcome.delay_weeks_applied
    # P53 (R53-8): the run's plan-year end (52 for every 2026 run).
    if finish > plan_year_end_week(run_current_week):
        return "off_track"
    for step in run_steps:
        if run_row_books_nothing(step):
            # Skipped (I33) or passed (ADR 0072 I68): books nothing, never late.
            continue
        live = live_by_step.get(step.step_template_id)
        overrun = stage_overrun(step, live, row_span_fte(step, fte_by_engineer, frozen=frozen))
        if overrun is not None and overrun > 0:
            return "at_risk"
        done = live is not None and live.status == WorkflowStepStatus.DONE
        if step.end_week < run_current_week and not done:
            return "at_risk"
    return "on_track"


def _name_if_self(
    principal: Principal,
    user_id: uuid.UUID | None,
    names: dict[uuid.UUID, str] | None = None,
) -> str | None:
    """ADR 0028 amendment: any reader sees the name. `names` is the batch-resolved
    map; the caller's own name is the fallback (their own just-written row)."""

    if user_id is None:
        return None
    if names is not None and user_id in names:
        return names[user_id]
    return principal.full_name if user_id == principal.user_id else None


async def user_names(
    db: AsyncSession, user_ids: Iterable[uuid.UUID | None]
) -> dict[uuid.UUID, str]:
    ids = {i for i in user_ids if i is not None}
    if not ids:
        return {}
    rows = await db.execute(select(User.id, User.full_name).where(User.id.in_(ids)))
    return {uid: name for uid, name in rows.all()}


def _engineer_name_if_self(
    engineer_id: uuid.UUID | None, engineers: dict[uuid.UUID, Engineer], principal: Principal
) -> str | None:
    if engineer_id is None:
        return None
    engineer = engineers.get(engineer_id)
    return engineer.name if engineer is not None else None


def _engineer_name(
    engineer_id: uuid.UUID | None, engineers: dict[uuid.UUID, Engineer]
) -> str | None:
    """ADR 0028: the project leader's name is served to any reader."""

    engineer = engineers.get(engineer_id) if engineer_id is not None else None
    return engineer.name if engineer is not None else None


# --- Scoping --------------------------------------------------------------------------


async def own_engineer_id(db: AsyncSession, principal: Principal) -> uuid.UUID | None:
    return (
        await db.execute(select(Engineer.id).where(Engineer.user_id == principal.user_id))
    ).scalar_one_or_none()


async def get_scoped_project_or_404(
    db: AsyncSession, project_id: uuid.UUID, principal: Principal
) -> Project | None:
    """The project if it exists *and* is in the caller's row scope, else
    `None` (the router turns that into a 404).

    **2026-09-30 (ADR 0012, P10-T02).** The hub-scope/own-assignment query
    below is unchanged (rules 3/6 of `services.project_access.
    effective_project_access`, reproduced here exactly as before this task).
    When it finds nothing, a second lookup falls back to that resolver's
    full MAX (which additionally covers rule 5, an active
    `ProjectAccessGrant`) — this is how a grant can surface a project the
    caller's role/hub scope alone would not, per the ADR, without changing
    behaviour for every caller who was already in scope by the first query.
    """

    stmt = select(Project).options(selectinload(Project.hub)).where(Project.id == project_id)
    #: `None` here means "the hub/own-assignment query below is not even
    #: worth running" (an Engineer-self-scoped caller with no linked
    #: `Engineer` row at all) — NOT "not in scope, give up now": that early
    #: exit used to `return None` directly, which incorrectly skipped the
    #: rule-5 (grant) fallback below for exactly this caller shape. Falling
    #: through to the fallback instead is what fixed it.
    run_scoped_query = True
    if is_engineer_self_scoped(principal):
        engineer_id = await own_engineer_id(db, principal)
        if engineer_id is None:
            run_scoped_query = False
        else:
            active = await get_active_run(db)
            assigned = select(ScheduleRunProjectStep.project_id).where(
                # ADR 0074 (R65-8): as assignee or segment leader.
                books_engineer_filter(engineer_id),
                ScheduleRunProjectStep.schedule_run_id == (active.id if active else None),
            )
            stmt = stmt.where(
                or_(Project.leader_engineer_id == engineer_id, Project.id.in_(assigned))
            )
    else:
        hub_filter = hub_scope_filter(principal, Project.hub_id)
        if hub_filter is not None:
            stmt = stmt.where(hub_filter)
    if run_scoped_query:
        project = (await db.execute(stmt)).scalar_one_or_none()
        if project is not None:
            return project

    fallback = (
        await db.execute(
            select(Project).options(selectinload(Project.hub)).where(Project.id == project_id)
        )
    ).scalar_one_or_none()
    if fallback is None:
        return None
    role = await effective_project_access(db, principal, fallback)
    return fallback if role is not None else None


# --- Serialisers ----------------------------------------------------------------------


def comment_read(
    comment: ProjectComment,
    principal: Principal,
    now: datetime,
    names: dict[uuid.UUID, str] | None = None,
) -> CommentRead:
    can_edit = (
        comment.author_user_id == principal.user_id
        and comment.soft_deleted_at is None
        and now < comment.created_at + COMMENT_EDIT_WINDOW
    )
    return CommentRead(
        id=comment.id,
        body_md=comment.body_md,
        author_name=_name_if_self(principal, comment.author_user_id, names),
        author_user_id=comment.author_user_id,
        created_at=comment.created_at,
        edited_at=comment.edited_at,
        can_edit=can_edit,
        mentioned_user_ids=[],
    )


def file_read(
    f: ProjectFile, principal: Principal, names: dict[uuid.UUID, str] | None = None
) -> FileRead:
    return FileRead(
        id=f.id,
        display_name=f.display_name,
        category=f.category,
        description=f.description,
        version=f.version,
        size_bytes=f.size_bytes,
        content_type=f.content_type,
        uploaded_by_name=_name_if_self(principal, f.uploaded_by_user_id, names),
        created_at=f.created_at,
        step_id=f.step_id,
    )


# --- Activity feed --------------------------------------------------------------------

_FIELD_LABELS: dict[str, str] = {
    "name": "Name",
    "external_code": "External code",
    "category": "Category",
    "type": "Type",
    "status": "Status",
    "priority": "Priority",
    "frozen": "Frozen",
    "actual_start_week": "Actual start week",
    "actual_end_week": "Actual end week",
    "delay_weeks": "Delay (weeks)",
    "reg_year": "Registration year",
    "carry_over": "Carry-over",
    "capex_keur": "CAPEX (k€)",
    "rm_savings_keur": "RM savings (k€)",
    "target_end_week": "Target end week",
    "certification_testing_required": "Certification testing required",
    "estimated_design_weeks": "Estimated design weeks",
    "estimated_lab_weeks": "Estimated lab weeks",
}


#: ADR 0015: what a priority move did to the schedule, by `recalc_status`.
_PRIORITY_MOVE_CONSEQUENCE: dict[str, str] = {
    "queued": "timeline recalculation queued",
    "deferred": "recalculation deferred, another run was in progress",
    "not_needed": "not in the plan, no recalculation",
    # P14 (ADR 0026): confirmed from the preview, run in-process.
    "applied": "timeline recalculated",
    # P14-T01 (M3): the broker refused the run.
    "dispatch_failed": "recalculation could not be started; press Recalculate",
}


def _fmt(value: Any) -> str:
    return "—" if value is None else str(value)


def _week(value: Any) -> str:
    return "none" if value is None else f"week {value}"


#: ADR 0038: display labels of the Registration "project nature" tags.
SCORING_TAG_LABELS: dict[str, str] = {
    "new_customer": "New Customer",
    "strategic_project": "Strategic Project",
    "new_options": "New Options",
    "regulatory_compliance": "Regulatory / Business Compliance",
    "new_models": "New Models",
    "improvement": "Improvement",
}


def _tag_labels(tags: Any) -> str:
    labels = [SCORING_TAG_LABELS.get(str(t), str(t)) for t in (tags or [])]
    return ", ".join(labels) if labels else "none"


def event_summary(entry: AuditLogEntry) -> str:
    """One human-readable line per audit row. Only non-personal values are
    shown: no engineer or user ids, and never a financial field (those are
    stored as `"<redacted>"` anyway).
    """

    before: dict[str, Any] = entry.before_state or {}
    after: dict[str, Any] = entry.after_state or {}
    action = entry.action
    if action == "project.create":
        return "Project registered"
    if action == "project.update":
        changes = [
            f"{label} changed {_fmt(before.get(key))} → {_fmt(after.get(key))}"
            for key, label in _FIELD_LABELS.items()
            if before.get(key) != after.get(key)
        ]
        if before.get("hub_id") != after.get("hub_id"):
            changes.append("Hub changed")
        if before.get("leader_engineer_id") != after.get("leader_engineer_id"):
            changes.append("Leader changed")
        if "scoring_tags" in after and before.get("scoring_tags") != after.get("scoring_tags"):
            # ADR 0038: the Registration "project nature" tags.
            changes.append(f"Project nature set to {_tag_labels(after.get('scoring_tags'))}")
        return "; ".join(changes) if changes else "Project details updated"
    if action == "project.submit":
        return f"Submitted: {_fmt(before.get('status'))} → {_fmt(after.get('status'))}"
    if action == "project.freeze":
        return f"Frozen at {_week(after.get('actual_start_week'))}"
    if action == "project.unfreeze":
        return "Unfrozen"
    if action == "project_stage.update":
        step = after.get("step_id", "Stage")
        if before.get("status") != after.get("status"):
            # ADR 0017: a Blocked stage reads "On Hold"; the stored value is unchanged.
            return f"{step} marked {stage_status_label(after.get('status'))}"
        return f"{step} progress updated ({after.get('percent_complete')}%)"
    if action == "project.priority_move":
        moved = f"Priority moved {_fmt(before.get('priority'))} → {_fmt(after.get('priority'))}"
        consequence = _PRIORITY_MOVE_CONSEQUENCE.get(str(after.get("recalc_status")))
        return f"{moved} — {consequence}" if consequence else moved
    if action == "project.check_in":
        # P12 (ADR 0021): one row per project per weekly check-in batch.
        count = len(after.get("stages") or [])
        noun = "stage" if count == 1 else "stages"
        return f"Weekly check-in — {count} {noun} reported ({_week(after.get('week'))})"
    if action == "project.vip_pin":
        return "Pinned as a VIP project"
    if action == "project.vip_unpin":
        return "VIP pin removed"
    if action == "project_file.upload":
        return f"{after.get('display_name')} uploaded (v{after.get('version')})"
    if action == "project_file.update":
        if before.get("display_name") != after.get("display_name"):
            return f"File renamed {before.get('display_name')} → {after.get('display_name')}"
        if before.get("step_id") != after.get("step_id"):
            # ADR 0079 (R70-6): attached to / moved off a step.
            if after.get("step_id") is None:
                return f"{after.get('display_name')} moved to the project level"
            return f"{after.get('display_name')} attached to {after.get('step_id')}"
        return f"{after.get('display_name')} details updated"
    if action == "project_step_link.add":
        return f"Link added to {after.get('step_id')} ({after.get('host')})"
    if action == "project_step_link.remove":
        return f"Link removed from {before.get('step_id')} ({before.get('host')})"
    if action == "project.recalculate_requested":
        return "Schedule recalculation requested"
    if action == "project.schedule_recalculated":
        return (
            "Schedule recalculated — finish moved "
            f"{_week(before.get('projected_end_week'))} → {_week(after.get('projected_end_week'))}"
        )
    if action.startswith("priority_score."):
        pct = after.get("normalized_pct")
        band = after.get("suggested_band")
        if after.get("source") in ("registration_tag", "registration_tag_backfill"):
            return (
                f"Score pre-filled from project nature ({_tag_labels(after.get('tags'))}): "
                f"{_fmt(pct)}%, suggested {_fmt(band)}"
            )
        return f"Priority score updated ({_fmt(pct)}%, suggested {_fmt(band)})"
    return action.replace("_", " ").replace(".", ": ")


async def list_activity(
    db: AsyncSession,
    project: Project,
    principal: Principal,
    *,
    before: datetime | None = None,
    limit: int = ACTIVITY_DEFAULT_LIMIT,
) -> list[ActivityComment | ActivityEvent]:
    """Comments ∪ audit-log events for the project, newest first. An event
    belongs to the project when it targets the `Project` row itself or its
    before/after state names the project (`project_id`). `before` is
    exclusive.
    """

    pid = str(project.id)
    event_stmt = (
        select(AuditLogEntry)
        .where(
            or_(
                and_(AuditLogEntry.entity_type == "Project", AuditLogEntry.entity_id == pid),
                AuditLogEntry.after_state["project_id"].astext == pid,
                AuditLogEntry.before_state["project_id"].astext == pid,
            )
        )
        .where(~AuditLogEntry.action.startswith(_COMMENT_ACTION_PREFIX, autoescape=True))
    )
    comment_stmt = select(ProjectComment).where(
        ProjectComment.project_id == project.id, ProjectComment.soft_deleted_at.is_(None)
    )
    if before is not None:
        event_stmt = event_stmt.where(AuditLogEntry.occurred_at < before)
        comment_stmt = comment_stmt.where(ProjectComment.created_at < before)
    events = (
        (await db.execute(event_stmt.order_by(AuditLogEntry.occurred_at.desc()).limit(limit)))
        .scalars()
        .all()
    )
    comments = (
        (await db.execute(comment_stmt.order_by(ProjectComment.created_at.desc()).limit(limit)))
        .scalars()
        .all()
    )

    now = datetime.now(UTC)
    names = await user_names(
        db, [*(c.author_user_id for c in comments), *(e.actor_user_id for e in events)]
    )
    items: list[tuple[datetime, ActivityComment | ActivityEvent]] = []
    for c in comments:
        read = comment_read(c, principal, now, names)
        items.append((c.created_at, ActivityComment(comment=read)))
    for e in events:
        items.append(
            (
                e.occurred_at,
                ActivityEvent(
                    id=e.id,
                    occurred_at=e.occurred_at,
                    actor_name=_name_if_self(principal, e.actor_user_id, names),
                    summary=event_summary(e),
                    audit_entry_id=e.id,
                ),
            )
        )
    items.sort(key=lambda pair: pair[0], reverse=True)
    return [item for _, item in items[:limit]]


# --- The workspace payload ------------------------------------------------------------


async def build_workspace(
    db: AsyncSession, project: Project, principal: Principal, *, current_week: int
) -> WorkspaceRead:
    """P37-T04: `current_week` is the request's calendar week (the P1
    capacity fill's remaining supply, ADR 0052 §4 (c)). The health badge reads
    the active run's stored week (I13)."""

    run: ScheduleRun | None = await get_active_run(db)

    templates = (
        (
            await db.execute(
                select(WorkflowStepTemplate)
                .where(
                    WorkflowStepTemplate.workflow_id == project.workflow_id,
                    # ADR 0078: the workflow's steps and this project's own.
                    project_templates_filter(project.id),
                )
                .order_by(WorkflowStepTemplate.sequence_order)
            )
        )
        .scalars()
        .all()
    )
    live_rows = (
        (
            await db.execute(
                select(ProjectWorkflowStep).where(ProjectWorkflowStep.project_id == project.id)
            )
        )
        .scalars()
        .all()
    )
    live_by_step = {r.step_template_id: r for r in live_rows}
    # ADR 0078 (R69-5): the project's own row order.
    templates = sorted(
        templates,
        key=lambda t: (
            live_by_step[t.id].sequence_order if t.id in live_by_step else t.sequence_order,
            t.id,
        ),
    )
    # ADR 0046 OR-1: the kinds that follow the project's own effort figure.
    own_kinds = row_own_effort_kinds(live_rows, {t.id: t.kind for t in templates})

    outcome: ScheduleRunProjectOutcome | None = None
    run_steps: list[ScheduleRunProjectStep] = []
    if run is not None:
        outcome = (
            await db.execute(
                select(ScheduleRunProjectOutcome).where(
                    ScheduleRunProjectOutcome.schedule_run_id == run.id,
                    ScheduleRunProjectOutcome.project_id == project.id,
                )
            )
        ).scalar_one_or_none()
        run_steps = list(
            (
                await db.execute(
                    select(ScheduleRunProjectStep).where(
                        ScheduleRunProjectStep.schedule_run_id == run.id,
                        ScheduleRunProjectStep.project_id == project.id,
                    )
                )
            )
            .scalars()
            .all()
        )
    run_by_step = {s.step_template_id: s for s in run_steps}

    engineer_ids = {project.leader_engineer_id} | {
        s.assigned_engineer_id for s in run_steps if s.assigned_engineer_id
    }
    engineer_ids.discard(None)
    engineers = {
        e.id: e
        for e in (
            await db.execute(select(Engineer).where(Engineer.id.in_(list(engineer_ids))))
        )
        .scalars()
        .all()
    } if engineer_ids else {}
    # ADR 0032: a design row's planned span is stretched by its engineer's FTE.
    fte_by_engineer = {eid: float(e.fte) for eid, e in engineers.items()}
    chamber_ids = [s.assigned_chamber_id for s in run_steps if s.assigned_chamber_id]
    chamber_codes: dict[uuid.UUID, str] = (
        dict(
            (await db.execute(select(Chamber.id, Chamber.code).where(Chamber.id.in_(chamber_ids))))
            .tuples()
            .all()
        )
        if chamber_ids
        else {}
    )

    # ADR 0072 (R63-3): a passed step has remaining 0 (I25) and counts as
    # complete in the progress weight (I12); from the live rows.
    passed = live_passed_step_ids(
        project,
        live_rows,
        kinds={t.id: t.kind for t in templates},
        predecessors={t.id: tuple(t.predecessor_ids or ()) for t in templates},
    )

    stages: list[WorkspaceStage] = []
    for t in templates:
        live = live_by_step.get(t.id)
        run_step = run_by_step.get(t.id)
        # ADR 0019: the effective duration (override ?? lead time) everywhere
        # the lead-time duration was used (remaining duration, roll-up weight).
        # An override never revives a skipped step (lead time 0, or a lab
        # step without certification testing).
        # ADR 0041 R4/R5: `user ?? effort ?? lead`; the one skip predicate.
        own_effort = t.kind.value in own_kinds
        duration = (
            display_duration_weeks(
                plan_weeks=live.plan_weeks,
                kind=t.kind,
                certification_testing_required=project.certification_testing_required,
                own_effort=own_effort,
                effort_weeks=live.effort_weeks,
                excluded=live.excluded,
                lab_hold_weeks=live.plan_lab_hold_weeks,
                step_id=t.id,
            )
            if live is not None
            else 0
        )
        status_ = live.status if live is not None else WorkflowStepStatus.NOT_STARTED
        percent = live.percent_complete if live is not None else 0
        override = live.remaining_weeks_override if live is not None else None
        # Owner 2026-11-24 (steps F/G greyed "n/a" after a Workflow settings
        # change gave them weeks): the live rows decide, not the last run. A
        # step given weeks since that run is editable at once (the stage
        # PATCH already checks the live rule); the run follows on recalc.
        skipped = (
            row_is_skipped(
                live, t.kind, project.certification_testing_required, own_effort=own_effort
            )
            if live is not None
            else (run_step.skipped if run_step is not None else True)
        )
        stages.append(
            WorkspaceStage(
                step_id=t.id,
                code=t.code,
                name=t.name,
                kind=t.kind,
                sequence_order=(
                    live.sequence_order if live is not None else t.sequence_order
                ),
                predecessor_ids=list(t.predecessor_ids or []),
                duration_weeks=duration,
                # P33-T08: the project's own copy of its template length.
                lead_time_weeks=live.plan_weeks if live is not None else 0,
                # ADR 0048 (p33c): retired, always null (CHECK); not read.
                duration_override_weeks=None,
                effort_weeks=live.effort_weeks if live is not None else None,
                # P33-T12 (contract Part G): the template copy, read-only.
                plan_weeks=live.plan_weeks if live is not None else 0,
                gap_weeks=live.plan_gap_weeks if live is not None else 0,
                own_effort=own_effort,
                skipped=skipped,
                planned_start_week=run_step.start_week if run_step is not None else None,
                planned_end_week=run_step.end_week if run_step is not None else None,
                actual_start_week=live.actual_start_week if live is not None else None,
                actual_end_week=live.actual_end_week if live is not None else None,
                status=status_,
                percent_complete=percent,
                remaining_weeks=(
                    0 if skipped or t.id in passed
                    else derive_remaining(duration, percent, override)
                ),
                remaining_weeks_override=override,
                blocked_reason=live.blocked_reason if live is not None else None,
                assigned_engineer_name=_engineer_name_if_self(
                    run_step.assigned_engineer_id if run_step is not None else None,
                    engineers,
                    principal,
                ),
                assigned_chamber_code=(
                    chamber_codes.get(run_step.assigned_chamber_id)
                    if run_step is not None and run_step.assigned_chamber_id
                    else None
                ),
                overrun_weeks=stage_overrun(
                    run_step,
                    live,
                    row_span_fte(run_step, fte_by_engineer, frozen=project.frozen)
                    if run_step is not None
                    else None,
                ),
                is_project_step=t.project_id is not None,
            )
        )

    # Ruling 3: one formula for every project (frozen included), over the
    # stored percents, with skipped steps weighted 0 exactly as the scheduler
    # does.
    kind_by_step = {t.id: t.kind for t in templates}
    progress = project_progress_pct(
        (
            100 if r.step_template_id in passed else r.percent_complete,
            row_effective_weeks(
                r,
                kind_by_step.get(r.step_template_id, WorkflowStepKind.DESIGN),
                project.certification_testing_required,
                own_effort=kind_by_step.get(r.step_template_id, WorkflowStepKind.DESIGN).value
                in own_kinds,
            ),
        )
        for r in live_rows
    )

    expected = outcome.expected_end_week if outcome is not None else None
    projected = outcome.projected_end_week if outcome is not None else None
    schedule = WorkspaceSchedule(
        has_active_run=run is not None,
        run_version=run.version if run is not None else None,
        expected_end_week=expected,
        projected_end_week=projected,
        unconstrained_end_week=outcome.unconstrained_end_week if outcome is not None else None,
        slip_weeks=slip_weeks(projected, expected),
        within_year=outcome.within_year if outcome is not None else None,
        left_out=outcome.left_out if outcome is not None else False,
        schedule_stale=project.schedule_stale,
        counts_toward_year=outcome.counts_toward_year if outcome is not None else None,
        not_scheduled_priority=(
            outcome.not_scheduled_priority if outcome is not None else None
        ),
        outcome=outcome_bucket(outcome),
        # P56: "Not scheduled — missing …" with no outcome row.
        outcome_label=served_outcome_label(outcome, projected, project),
        priority_label=served_priority_label(project.status, project.priority),
    )
    health = health_badge(
        outcome,
        run_steps,
        live_by_step,
        # I13 (restated at P37-T01): the run's stored week; without a run the
        # badge is "unscheduled" and the week is not compared.
        run.current_week if run is not None else current_week,
        fte_by_engineer=fte_by_engineer,
        frozen=project.frozen,
    )

    score = (
        await db.execute(select(PriorityScore).where(PriorityScore.project_id == project.id))
    ).scalar_one_or_none()
    priority_score: WorkspacePriorityScore | None = None
    if is_scored(score):
        assert score is not None
        # P25-T03 (ADR 0036): the same one-pass loader as the Matrix. The
        # project is already scoped (`get_scoped_project_or_404`); the walk
        # uses every project of its hub, so the fill equals its Matrix row's.
        fill = await compute_capacity_fill(
            db, {project.hub_id}, active_run=run, current_week=current_week
        )
        row_fill = fill.for_row(project.id, project.hub_id, score.suggested_band)
        # ADR 0037: the dimension list and completeness from the rubric tables.
        rubric = await load_rubric(db)
        priority_score = WorkspacePriorityScore(
            dimension_scores=dimension_score_models(rubric, score),
            missing_dimension_keys=missing_keys(rubric, score),
            rubric_version=served_rubric_version(rubric, score),
            hard_gates=list(score.hard_gates),
            weighted_score=(
                float(score.weighted_score) if score.weighted_score is not None else None
            ),
            normalized_pct=score.normalized_pct,
            suggested_band=row_fill.suggested_band,
            score_band=row_fill.score_band,
            capacity_fill=row_fill.capacity_fill,
            capacity_fill_reason=_scoped_fill_reason(
                principal, project.hub_id, row_fill.capacity_fill, row_fill.capacity_fill_reason
            ),
        )

    files = (
        (
            await db.execute(
                select(ProjectFile)
                .where(ProjectFile.project_id == project.id)
                .order_by(ProjectFile.display_name, ProjectFile.version.desc())
            )
        )
        .scalars()
        .all()
    )

    project_payload = WorkspaceProject.model_validate(
        {
            **{
                name: getattr(project, name)
                for name in WorkspaceProject.model_fields
                if name
                not in (
                    "hub",
                    "leader_engineer_name",
                    "band_size",
                    "hub_rank",
                    "hub_band_size",
                    *OVERALL_RANK_FIELDS,
                )
                and name not in _FINANCIAL_FIELDS
            },
            **_financials(project, principal),
            "hub": (
                await db.execute(select(Hub.name).where(Hub.id == project.hub_id))
            ).scalar_one(),
            "leader_engineer_name": _engineer_name(project.leader_engineer_id, engineers),
        }
    )
    # P54 (ADR 0064 R1): `WorkspaceProject extends ProjectRead`, so it serves
    # the same read-only `band_rank` / `band_size`.
    project_payload = with_band_size(project_payload, await band_sizes(db))
    # P68 (ADR 0077 R68-8): the served badge.
    from services.multi_resource import served_multi_resource

    project_payload = project_payload.model_copy(
        update={
            "multi_resource": (await served_multi_resource(db, [project])).get(project.id, False)
        }
    )

    # ADR 0079 (R70-7): live step links only.
    from services.step_attachments import live_step_links, step_link_read

    links = await live_step_links(db, project.id)
    file_names = await user_names(
        db, [*(f.uploaded_by_user_id for f in files), *(k.created_by_user_id for k in links)]
    )
    return WorkspaceRead(
        project=project_payload,
        health=health,
        schedule=schedule,
        progress_pct=progress,
        stages=stages,
        priority_score=priority_score,
        files=[file_read(f, principal, file_names) for f in files],
        step_links=[step_link_read(k, principal, file_names) for k in links],
        activity=await list_activity(db, project, principal),
    )


#: S26-L1: the reason served to a caller who may not see the hub's figures.
GENERIC_CAPACITY_FILL_REASON = "P1 (capacity fill)"


def _scoped_fill_reason(
    principal: Principal,
    hub_id: uuid.UUID,
    capacity_fill: bool,
    reason: str | None,
) -> str | None:
    """S26-L1 (final security gate): the fill reason carries the hub's P1
    design load and remaining design capacity, which only the hub's Matrix
    readers see elsewhere (Matrix, `/priorities/capacity-fill`). A caller who
    reached the project another way (a project grant, an Engineer's own
    assignment) gets a reason without numbers: "P1 (capacity fill)" for a
    promoted project, otherwise null. `capacity_fill` itself is unchanged.
    """

    if is_hub_in_scope(principal, hub_id) and principal_can(principal, Surface.MATRIX, Action.READ):
        return reason
    return GENERIC_CAPACITY_FILL_REASON if capacity_fill else None


def _financials(project: Project, principal: Principal) -> dict[str, Any]:
    """The four encrypted fields, decrypted only for a caller with Project
    Registration READ. Everyone else gets `null`, and the values are never
    read.
    """

    if not principal_can(principal, Surface.PROJECT_REGISTRATION, Action.READ):
        return {name: None for name in _FINANCIAL_FIELDS}
    return {name: getattr(project, name) for name in _FINANCIAL_FIELDS}



# --- Stage PATCH rules ----------------------------------------------------------------

_STAGE_FIELDS = (
    "status",
    "percent_complete",
    "actual_start_week",
    "actual_end_week",
    "remaining_weeks_override",
    "blocked_reason",
)


def merge_stage_update(
    row: ProjectWorkflowStep, explicit: dict[str, Any]
) -> tuple[dict[str, Any], list[tuple[str, str]]]:
    """Merge a PATCH body into the stage row and check DOMAIN_RULES
    "Per-stage progress fields". Returns `(merged_values, errors)`, where each
    error is `(field, message)`.

    Fields the body does *not* mention follow the new status when the status
    changes, so a client can send just `{"status": "Done"}` plus the actuals:
    Done → percent 100; Not Started → percent 0 and both actuals null;
    In Progress / Blocked → actual end null; any non-Blocked status → blocked
    reason null. A value the body states explicitly is never overridden. If
    it contradicts the rules, that is a 422.
    """

    merged: dict[str, Any] = {name: getattr(row, name) for name in _STAGE_FIELDS}
    merged.update(explicit)
    if isinstance(merged["blocked_reason"], str):
        merged["blocked_reason"] = merged["blocked_reason"].strip() or ""

    new_status: WorkflowStepStatus = merged["status"]
    if "status" in explicit:
        if new_status == WorkflowStepStatus.DONE and "percent_complete" not in explicit:
            merged["percent_complete"] = 100
        if new_status == WorkflowStepStatus.NOT_STARTED:
            for name, value in (
                ("percent_complete", 0),
                ("actual_start_week", None),
                ("actual_end_week", None),
            ):
                if name not in explicit:
                    merged[name] = value
        if (
            new_status in (WorkflowStepStatus.IN_PROGRESS, WorkflowStepStatus.BLOCKED)
            and "actual_end_week" not in explicit
        ):
            merged["actual_end_week"] = None
        if new_status != WorkflowStepStatus.BLOCKED and "blocked_reason" not in explicit:
            merged["blocked_reason"] = None

    errors: list[tuple[str, str]] = []
    start, end = merged["actual_start_week"], merged["actual_end_week"]
    percent = merged["percent_complete"]
    if new_status == WorkflowStepStatus.NOT_STARTED:
        if percent != 0:
            errors.append(("percent_complete", "must be 0 when status is Not Started"))
        if start is not None:
            errors.append(("actual_start_week", "must be null when status is Not Started"))
        if end is not None:
            errors.append(("actual_end_week", "must be null when status is Not Started"))
    elif new_status == WorkflowStepStatus.DONE:
        if percent != 100:
            errors.append(("percent_complete", "must be 100 when status is Done"))
        if start is None:
            errors.append(("actual_start_week", "is required when status is Done"))
        if end is None:
            errors.append(("actual_end_week", "is required when status is Done"))
    else:  # In Progress / Blocked
        label = stage_status_label(new_status)
        if start is None:
            errors.append(("actual_start_week", f"is required when status is {label}"))
        if end is not None:
            errors.append(("actual_end_week", f"must be null when status is {label}"))
    if start is not None and end is not None and end < start:
        errors.append(("actual_end_week", "must be >= actual_start_week"))
    reason = merged["blocked_reason"]
    # ADR 0017: the messages name the stage status as users see it ("On Hold").
    on_hold = stage_status_label(WorkflowStepStatus.BLOCKED)
    if new_status == WorkflowStepStatus.BLOCKED:
        if not reason:
            errors.append(("blocked_reason", f"is required when status is {on_hold}"))
    elif reason is not None:
        errors.append(("blocked_reason", f"must be null unless status is {on_hold}"))
    return merged, errors
