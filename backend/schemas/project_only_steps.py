"""P69 (ADR 0078, DOMAIN_RULES "Project-only steps" R69-1 … R69-10 as ruled):
add, edit and remove a step on ONE project.

`POST /projects/{id}/steps` (`ProjectStepCreate`),
`PATCH /projects/{id}/steps/{step_id}` (`ProjectStepUpdate`),
`DELETE /projects/{id}/steps/{step_id}`, each answering
`ProjectStepWriteResponse`; `GET /projects/{id}/steps` serves
`ProjectStepsRead` (every live step of the project, workflow and
project-only, in the project's row order). The rule checks are coded 422s
in `services.project_only_steps`.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from models.enums import WorkflowStepKind
from schemas.step_helpers import StepId

ProjectStepName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
]

#: R69-3 warnings returned by add and edit (as ruled).
#: A chamber id from JSON text (the models are strict; a UUID arrives as a
#: string).
ChamberId = Annotated[uuid.UUID, Field(strict=False)]

ProjectStepWarning = Literal["will_be_passed", "skipped_certification_off", "moves_plan"]


class ProjectStepCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    name: ProjectStepName
    #: `^[A-Z][A-Z0-9_]{0,29}$` (R64-3); derived from the name when omitted.
    code: str | None = Field(default=None, max_length=64)
    kind: Literal["design", "lab", "elapsed"]
    #: A live step of the project; the new row goes right after it.
    insert_after_step_id: StepId
    #: Default `[insert_after_step_id]`; never empty (`EMPTY_PREDECESSORS`).
    predecessor_ids: list[StepId] | None = Field(default=None, max_length=36)
    #: Default: the project's steps whose predecessors include the "after"
    #: step (in this project's DAG).
    successor_ids: list[StepId] | None = Field(default=None, max_length=36)
    #: 0..104 (422 `BAD_WEEKS`).
    weeks: int = 0
    #: Lab only: room weeks 0..weeks, null = Full (`LAB_HOLD_NOT_LAB`,
    #: `LAB_HOLD_RANGE`).
    lab_hold_weeks: int | None = None
    #: Lab only: chambers of the project's lab region the step may book;
    #: required when weeks > 0 and room ≠ 0 (`PROJECT_STEP_NO_CHAMBER`,
    #: `CHAMBER_NOT_IN_REGION`).
    chamber_ids: list[ChamberId] | None = Field(default=None, max_length=50)


class ProjectStepUpdate(BaseModel):
    """Any subset; a field not sent is unchanged. `kind` cannot change once
    the step has progress (`PROJECT_STEP_HAS_PROGRESS`), nor away from
    design while it has helpers (`PROJECT_STEP_HAS_HELPERS`)."""

    model_config = ConfigDict(extra="forbid", strict=True)

    name: ProjectStepName | None = None
    code: str | None = Field(default=None, max_length=64)
    kind: Literal["design", "lab", "elapsed"] | None = None
    predecessor_ids: list[StepId] | None = Field(default=None, max_length=36)
    successor_ids: list[StepId] | None = Field(default=None, max_length=36)
    weeks: int | None = None
    lab_hold_weeks: int | None = None
    chamber_ids: list[ChamberId] | None = Field(default=None, max_length=50)


class ProjectStepRead(BaseModel):
    """One live step of the project, in the project's row order."""

    step_id: str
    code: str
    name: str
    kind: WorkflowStepKind
    #: The project's row order (1..36).
    sequence_order: int
    #: True for a project-only step (`PS-<n>`).
    is_project_step: bool
    #: The project's DAG (R69-6): a workflow step's template predecessors
    #: plus the project-only steps listed as its predecessors here.
    predecessor_ids: list[str]
    #: Project-only steps only (else `[]`).
    successor_ids: list[str]
    #: Project-only lab steps only (else `[]`).
    chamber_ids: list[uuid.UUID]
    #: The project's own length (`plan_weeks`).
    weeks: int
    lab_hold_weeks: int | None
    status: str
    step_excluded: bool


class ProjectStepsRead(BaseModel):
    project_id: uuid.UUID
    workflow_id: str
    steps: list[ProjectStepRead]
    #: Live project-only steps / the R69-10 limit (10).
    project_step_count: int
    project_step_limit: int


class ProjectStepWriteResponse(BaseModel):
    """201 / 200: the step written (null after a removal), the project's
    steps after the write, and the R69-3 warnings."""

    step: ProjectStepRead | None
    steps: ProjectStepsRead
    warnings: list[ProjectStepWarning]
    #: `queued` / `deferred` / `not_needed` (as the priority move, ADR 0015).
    recalc_status: str
    schedule_run_id: uuid.UUID | None = None
