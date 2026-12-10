"""P65 (ADR 0074, DOMAIN_RULES R65-1 … R65-3): a project's leader schedule.

`GET /projects/{id}/leaders` serves `ProjectLeadersRead`; `PUT
/projects/{id}/leaders` (Super Admin only) takes `ProjectLeadersWrite` and
replaces the whole list. Weeks are absolute week-line indices (ADR 0063).
"""

from __future__ import annotations

import uuid

from pydantic import BaseModel, ConfigDict, Field

#: R65-2: at most 8 rows (422 `LEADER_TOO_MANY` above). The schema bound
#: below only caps the payload; 9..`LEADER_ROWS_PAYLOAD_CAP` reach the coded
#: error.
MAX_LEADER_ROWS = 8
LEADER_ROWS_PAYLOAD_CAP = 100


class ProjectLeaderRowRead(BaseModel):
    """One row of the schedule, sorted by `from_week`."""

    engineer_id: uuid.UUID
    #: ADR 0028: the name is served to every reader of the project.
    engineer_name: str
    #: False once the engineer is deactivated (P38). Their rows stay; the
    #: weeks they cover stop supplying (R65-5).
    engineer_active: bool
    from_week: int
    #: null = open-ended (the last row only).
    to_week: int | None
    #: 1..100. Stored and shown, not scheduled (R65-7, OQ #128).
    time_pct: int


class ProjectLeadersRead(BaseModel):
    project_id: uuid.UUID
    #: `projects.leader_engineer_id`: the current leader (R65-3 when a
    #: schedule is saved), which every list, filter and picker reads.
    current_leader_engineer_id: uuid.UUID | None
    #: Opaque. Send it back as `base_version`; it changes on every write that
    #: stores rows.
    version: str
    #: Empty = no schedule: the project's single leader leads every week
    #: (R65-4).
    rows: list[ProjectLeaderRowRead]


class ProjectLeaderRowWrite(BaseModel):
    """One row of a PUT. Range checks are the endpoint's coded 422s
    (`LEADER_BAD_RANGE`), not schema errors."""

    model_config = ConfigDict(extra="forbid", strict=True)

    engineer_id: uuid.UUID = Field(strict=False)
    from_week: int
    #: null = open-ended; only on the last row (422 `LEADER_OPEN_NOT_LAST`).
    to_week: int | None
    #: 1..100 (422 `LEADER_BAD_RANGE` outside).
    time_pct: int = 100


class ProjectLeadersWrite(BaseModel):
    """Body of `PUT /projects/{id}/leaders`. Strict, unknown keys rejected."""

    model_config = ConfigDict(extra="forbid", strict=True)

    #: The `version` the user started from (ADR 0059). A stored schedule that
    #: no longer has that version answers 409 `EDIT_CONFLICT` (field
    #: `leaders`) and nothing is written. null = no check.
    base_version: str | None = Field(default=None, max_length=128)
    #: 0..8 rows (an empty list removes the schedule, R65-2). Sorted by the
    #: server; order does not matter.
    rows: list[ProjectLeaderRowWrite] = Field(max_length=LEADER_ROWS_PAYLOAD_CAP)
