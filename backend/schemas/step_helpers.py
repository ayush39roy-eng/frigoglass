"""P68 (ADR 0077, DOMAIN_RULES "Step helpers and multi-resource priority"
R68-1 … R68-3 as ruled): helpers on a project's design steps.

Written as `step_helpers: [StepHelperWrite]` on project create / PATCH, the
FULL list replacing the stored one (`[]` = none). Served as
`step_helpers: [StepHelperRead]` on every project read (`ProjectRead`, so
also `ProjectListItem` and `WorkspaceProject`). The range and rule checks
are the router's coded 422s (`services.project_step_helpers`), so the
schema bounds here are loose payload caps only.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

import domain_constants as dc

#: Every step id a request may name (R69-2 as ruled).
StepId = Annotated[str, StringConstraints(pattern=dc.STEP_ID_PATTERN)]

#: The request list's payload cap; the coded rule is 8 per step
#: (`HELPER_LIMIT`).
STEP_HELPERS_PAYLOAD_CAP = 200

HelperUnit = Literal["weeks", "days"]


class StepHelperWrite(BaseModel):
    """One helper as typed: `amount` weeks (1..104) or days (1..520)."""

    model_config = ConfigDict(extra="forbid")

    step_id: StepId
    engineer_id: uuid.UUID
    #: 1..104 for `weeks`, 1..520 for `days` (422 `HELPER_AMOUNT_RANGE`).
    amount: int = Field(strict=True)
    unit: HelperUnit


class StepHelperRead(BaseModel):
    """One stored helper, sorted by (step_id, engineer_id)."""

    step_id: str
    step_name: str
    engineer_id: uuid.UUID
    #: ADR 0028: the name is served to every reader of the project.
    engineer_name: str
    #: As typed: weeks for `unit = weeks`, else days.
    amount: int
    unit: HelperUnit
    #: The stored days (weeks × 5).
    help_days: int
    #: The plan-clock week the row was created or its amount last changed
    #: (server-set; R68-4: a tail's help counts from it).
    added_week: int
