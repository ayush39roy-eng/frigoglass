"""P66 (ADR 0075, DOMAIN_RULES "Leader team" R66-1 … R66-3): a project's
leader team.

The team is written through the project's normal create / PATCH as
`leader_engineer_ids` (ordered, the first is the main leader) and served as
`leaders: [LeaderRef]` on every project read the frontend uses.
`GET /projects/{id}/leaders` serves `ProjectLeadersRead`. The ADR 0074
`PUT /projects/{id}/leaders` (week ranges, % of time) is removed.
"""

from __future__ import annotations

import uuid

from pydantic import BaseModel

#: R66-1 / R66-2: a team has at most 8 members (422 `LEADER_TEAM_TOO_LARGE`
#: above). The request schemas cap the payload higher, so 9..cap reach the
#: coded error.
MAX_LEADER_TEAM = 8
LEADER_IDS_PAYLOAD_CAP = 100


class LeaderRef(BaseModel):
    """One team member as served, in team order (the first is the main
    leader, `leader_engineer_id`)."""

    engineer_id: uuid.UUID
    #: ADR 0028: the name is served to every reader of the project.
    name: str


class ProjectLeadersRead(BaseModel):
    """`GET /projects/{id}/leaders`: the team (R66-3, read only)."""

    project_id: uuid.UUID
    #: The main leader; equal to `leaders[0].engineer_id`, null for none.
    leader_engineer_id: uuid.UUID | None
    #: Ordered, main leader first; `[]` = no leader; one entry for a single
    #: leader.
    leaders: list[LeaderRef]
