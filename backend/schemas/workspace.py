"""Project Workspace (docs/API_CONTRACT_P9.md §7; docs/PROJECT_AND_STACK.md §2;
DOMAIN_RULES "Per-stage progress capture"; ADR 0006).

**OQ#8 withholding (docs/OPEN_QUESTIONS.md #8, P3-T09 pattern).** Every
person-name field below (`leader_engineer_name`, `assigned_engineer_name`,
`author_name`, `uploaded_by_name`, `actor_name`) is `null` unless the named
person *is the caller*. P3-T09 established that rule on the Gantt: an
engineer sees their own name, nobody sees anyone else's. The ids
(`author_user_id` etc.) are not names and stay populated. Reverse only after
DPO sign-off, in `services/workspace.py::_name_if_self`.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from models.enums import (
    HardGateReason,
    HubName,
    ProjectFileCategory,
    ProjectPriority,
    WorkflowStepKind,
    WorkflowStepStatus,
)
from schemas.dashboard import ScheduleOutcome
from schemas.edit_conflict import EditBase
from schemas.priority import DimensionScore
from schemas.project import ProjectRead

HORIZON_MAX_WEEK = 78

#: ADR 0079 (R70-8): every step-id input. A workflow step (`PDD-A`..`PDD-Z`,
#: `OEM-A`..`OEM-Z`) or a project-only step (`PS-<n>`, ADR 0078). A value
#: off this pattern is a plain 422 validation error; one on it that is not a
#: live step of the project is 422 `STEP_NOT_IN_PROJECT` (router).
STEP_ID_PATTERN = r"^((PDD|OEM)-[A-Z]|PS-[1-9][0-9]{0,6})$"
StepIdInput = Annotated[str, StringConstraints(pattern=STEP_ID_PATTERN)]
#: R70-7: link limits.
STEP_LINK_URL_MAX = 2048
STEP_LINK_TITLE_MAX = 200


class WorkspaceProject(ProjectRead):
    """`ProjectRead` + hub name + leader name. The four encrypted financial
    fields are `null` for a caller without Project Registration READ
    (Engineer, Executive Viewer). Those roles can read the workspace, but
    the §5 matrix gives them no access to the registration data the
    financials belong to.
    """

    hub: HubName
    #: ADR 0028: the leader's name, served to any reader of the project.
    leader_engineer_name: str | None


#: `blocked` added in P9-R02 (DOMAIN_RULES "Gate remediation rulings" 5).
HealthBadge = Literal["on_track", "at_risk", "off_track", "left_out", "blocked", "unscheduled"]


class WorkspaceSchedule(BaseModel):
    has_active_run: bool
    run_version: int | None
    expected_end_week: int | None
    projected_end_week: int | None
    unconstrained_end_week: int | None
    slip_weeks: int | None
    within_year: bool | None
    left_out: bool
    schedule_stale: bool
    # --- P42 (ADR 0056, docs/API_CONTRACT_P42.md §3): from the active run's
    # stored outcome; null with no outcome row. The health badge (I13) is
    # unchanged; `outcome_label` is the display for a non-counting project.
    counts_toward_year: bool | None = None
    not_scheduled_priority: bool | None = None
    outcome: ScheduleOutcome | None = None
    outcome_label: str | None = None
    #: R42-1: the project's band label; null with no band.
    priority_label: str | None = None


class WorkspaceStage(BaseModel):
    step_id: str
    code: str
    name: str
    kind: WorkflowStepKind
    sequence_order: int
    predecessor_ids: list[str]
    #: ADR 0041 R4: the step's effective duration `user ?? effort ?? lead`
    #: (0 for a lead-0 or effort-zeroed step; a lab step skipped only because
    #: certification testing is off still shows its planned length).
    duration_weeks: int
    #: P30 (docs/API_CONTRACT_P30.md §3): the three inputs of `duration_weeks`.
    #: The lead-time table value, the user's Gantt override (1..104) and the
    #: derived per-project effort (0..104, from `design_effort_weeks` /
    #: `lab_effort_weeks`). Read-only here.
    lead_time_weeks: int
    #: Retired with per-project timing editing (ADR 0048): always null once
    #: migration p33c has run (a CHECK forbids a value). Kept on the wire
    #: until the column is dropped (P33-F01); contract P33 Part G removes no
    #: Workspace field.
    duration_override_weeks: int | None
    effort_weeks: int | None
    #: P33-T12 (ADR 0046 §B, contract P33 Part G): the project's copy of the
    #: category template, read-only. `plan_weeks` is the copied length
    #: (0..104, the same value as `lead_time_weeks`); `gap_weeks` the signed
    #: copied gap (`plan_gap_weeks`: negative = parallel, positive = wait, 0 =
    #: neither); `own_effort` is true when the step's kind follows the
    #: project's own effort figure (OR-1), so `duration_weeks` comes from
    #: `effort_weeks`, not from `plan_weeks`.
    plan_weeks: int
    gap_weeks: int
    own_effort: bool
    skipped: bool
    #: From the active run's step row (I13), not recomputed.
    planned_start_week: int | None
    planned_end_week: int | None
    actual_start_week: int | None
    actual_end_week: int | None
    status: WorkflowStepStatus
    percent_complete: int
    #: DOMAIN_RULES "Derived remaining duration"; 0 for a skipped step.
    remaining_weeks: int
    remaining_weeks_override: int | None
    blocked_reason: str | None
    #: OQ#8: null unless the assigned engineer is the caller.
    assigned_engineer_name: str | None
    assigned_chamber_code: str | None
    #: Weeks the stage runs past its lead-time duration in the active run:
    #: `(actual_end_week or run end) − (run start + duration − 1)`, floored at
    #: 0. Null for a skipped step or when the run has no row for it.
    overrun_weeks: int | None
    #: P69 (ADR 0078): a project-only step (`PS-<n>`) of this project;
    #: `sequence_order` is then the project's row order.
    is_project_step: bool = False


class WorkspacePriorityScore(BaseModel):
    #: ADR 0037 (P26-T01): one entry per ACTIVE rubric dimension, in display
    #: order, as on Matrix rows (replaces the 13 flat fields).
    dimension_scores: list[DimensionScore]
    #: ADR 0037: active dimensions this project has no score on ("incomplete").
    missing_dimension_keys: list[str]
    #: ADR 0037: the rubric version the score was computed with.
    rubric_version: int
    hard_gates: list[HardGateReason]
    weighted_score: float | None
    normalized_pct: int | None
    #: P25-T03 (ADR 0036): the suggested band AFTER the P1 capacity fill, the
    #: same value as the Matrix row's: "P1" when `capacity_fill`, else
    #: `score_band`. Null when unscored. (Before P25-T03 this was the stored
    #: score band, which is now `score_band`.)
    suggested_band: ProjectPriority | None
    #: ADR 0036: the pure score band (>= 70 P1, >= 55 P2, >= 40 P3, else P4).
    score_band: ProjectPriority | None
    #: ADR 0036: promoted to P1 by the hub's capacity fill ("P1 (capacity fill)").
    capacity_fill: bool
    #: ADR 0036: reason for a promoted, stopped or zero-load-skipped candidate,
    #: served for display as is; null otherwise.
    capacity_fill_reason: str | None


class FileRead(BaseModel):
    id: uuid.UUID
    display_name: str
    category: ProjectFileCategory
    description: str | None
    version: int
    size_bytes: int
    content_type: str
    #: OQ#8: null unless the uploader is the caller.
    uploaded_by_name: str | None
    created_at: datetime
    #: ADR 0079 (R70-6): the project step this file version belongs to, null
    #: for a project-level file. May name a step that is no longer live for
    #: the project (R70-9, "From removed or earlier steps").
    step_id: str | None


class FileUpdateRequest(BaseModel):
    """`display_name` renames every version of the document. `category`,
    `description` and `step_id` apply to this version only. ADR 0079
    (R70-6): `step_id` set to a live step of the project attaches the file to
    it; `null` detaches it to the project level.
    """

    model_config = ConfigDict(extra="forbid")

    display_name: str | None = Field(default=None, min_length=1, max_length=255)
    category: ProjectFileCategory | None = None
    description: str | None = Field(default=None, max_length=2000)
    step_id: StepIdInput | None = None
    #: P47 (ADR 0059): the values the user started from, per changed field.
    base: EditBase = Field(default_factory=dict)


class StepLinkRead(BaseModel):
    """ADR 0079 (R70-7): one live web link on a project step. `url` is the
    validated http(s) URL as stored; the frontend renders it as text in
    `<a target="_blank" rel="noopener noreferrer">`. `step_id` may name a
    step that is no longer live for the project (R70-9)."""

    id: uuid.UUID
    step_id: str
    url: str
    title: str
    #: ADR 0028 amendment (same rule as `uploaded_by_name`).
    created_by_name: str | None
    created_at: datetime


class StepLinkCreateRequest(BaseModel):
    """ADR 0079 (R70-7). `url` is checked by the router (422 `BAD_URL`):
    trimmed, 1..2048 characters, `http`/`https` only, a host, no whitespace,
    control characters or user:password part. `title` is trimmed, 1..200
    characters; missing or blank defaults to the URL's host."""

    model_config = ConfigDict(extra="forbid", strict=True)

    step_id: StepIdInput
    url: str
    title: str | None = Field(default=None, max_length=STEP_LINK_TITLE_MAX)

    @field_validator("title", mode="before")
    @classmethod
    def _trim_title(cls, value: object) -> object:
        if isinstance(value, str):
            value = value.strip()
            if not value:
                return None
            if any(ord(ch) < 32 or 127 <= ord(ch) < 160 for ch in value):
                raise ValueError("title must not contain control characters")
        return value


class CommentRead(BaseModel):
    id: uuid.UUID
    #: The raw Markdown. The frontend renders it with its own safe renderer
    #: (React elements only). P9-R02 removed the server-rendered
    #: `body_html_sanitized` (security S-02: re-rendering on every read could
    #: stall the event loop, and no consumer used it).
    body_md: str
    #: OQ#8: null unless the author is the caller.
    author_name: str | None
    author_user_id: uuid.UUID
    created_at: datetime
    edited_at: datetime | None
    #: True only for the author, within 15 minutes of creation.
    can_edit: bool
    #: Always empty while OQ#8 is open (mentions are not resolved).
    mentioned_user_ids: list[uuid.UUID]


class CommentCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body_md: str = Field(min_length=1, max_length=10000)


class CommentUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body_md: str = Field(min_length=1, max_length=10000)


class ActivityComment(BaseModel):
    kind: Literal["comment"] = "comment"
    comment: CommentRead


class ActivityEvent(BaseModel):
    kind: Literal["event"] = "event"
    id: uuid.UUID
    occurred_at: datetime
    #: OQ#8: null unless the actor is the caller.
    actor_name: str | None
    summary: str
    audit_entry_id: uuid.UUID


ActivityItem = Annotated[ActivityComment | ActivityEvent, Field(discriminator="kind")]


class WorkspaceRead(BaseModel):
    project: WorkspaceProject
    health: HealthBadge
    schedule: WorkspaceSchedule
    #: Duration-weighted roll-up (I12).
    progress_pct: int | None
    stages: list[WorkspaceStage]
    priority_score: WorkspacePriorityScore | None
    files: list[FileRead]
    #: ADR 0079 (R70-7): the project's live step links (removed ones are
    #: never served), in step then creation order.
    step_links: list[StepLinkRead]
    #: The latest 50 items, newest first. Page with `GET …/activity`.
    activity: list[ActivityItem]


class StageUpdateRequest(BaseModel):
    """Any subset. The merged row must satisfy DOMAIN_RULES "Per-stage
    progress fields". A violation is a 422 with field errors.
    """

    model_config = ConfigDict(extra="forbid")

    status: WorkflowStepStatus | None = None
    percent_complete: int | None = Field(default=None, ge=0, le=100)
    actual_start_week: int | None = Field(default=None, ge=1, le=HORIZON_MAX_WEEK)
    actual_end_week: int | None = Field(default=None, ge=1, le=HORIZON_MAX_WEEK)
    remaining_weeks_override: int | None = Field(default=None, ge=0, le=HORIZON_MAX_WEEK)
    blocked_reason: str | None = Field(default=None, max_length=2000)
    #: P47 (ADR 0059): the stage's values the user started from, per changed
    #: field. Optional.
    base: EditBase = Field(default_factory=dict)
    #: ADR 0069: accepted so the UI can send it on every plan write; a stage
    #: progress edit never dispatches a run (ADR 0006), so it changes nothing.
    defer_recalc: bool = Field(default=False, strict=True)


class RecalculateResponse(BaseModel):
    schedule_run_id: uuid.UUID
    task_id: str
