"""A project's leaders work together as a team (ADR 0075; DOMAIN_RULES "Leader
team", R66-1 ... R66-9, I71). Supersedes the ADR 0074 week-range schedule.

`ProjectInput.leader_team` is the ordered tuple of 2..8 distinct engineer ids
of a team; its first id is `leader_engineer_id` (the main leader). Empty means
a single leader, scheduled exactly as before ADR 0074 (R66-4): nothing in this
module is reached for such a project, so every pre-P66 run is byte-identical.

For a team project (everything pure and deterministic; team order is the only
order used):

- **Present members** (R66-5): the team's engineers that are in the run input
  (inactive engineers never are, I43).
- **Booked members** (R66-6): the present members with a valid FTE (finite,
  > 0). When no present member has one, the booked members are all present
  members: that only reaches a booking for a frozen project or a fixed row
  (Done / pinned) of a project with no design work left, exactly as a single
  leader at FTE 0 is still booked there today; a non-frozen project with
  design work left is a `data_error` instead (`team_fte`).
- **Rate** `F = Σ fte(m)` over the members with FTE > 0, in exact decimals
  (`Fraction(str(fte))`, as `workflow.fte_span`). `workflow.leader_fte_of`
  returns `F`, so the plan's `span = ceil(d / F)` and an In Progress tail's
  `remaining_span = ceil(rem / F)` (R66-5 / R66-7) come out of the usual ADR
  0032 path. With one member this is `ceil(d / fte)`.
- **Searched design step** (Not Started, non-frozen): the first start `s` at
  which every booked member is free (I1) and supplying (`supplies`: not in
  one of their `EngineerInput.inactive_weeks`, R38-1) in every week of the
  span. Every booked member is then booked for every week
  (`greedy._schedule_one_project`).
- **Fixed placement** (frozen span, Done span, pin window, In Progress /
  Blocked tail): every booked member is booked for every week, regardless of
  conflict (R66-7).
- **Row fields** (R66-8): `assigned_engineer_id` is the first booked member
  (the main leader whenever it is present with FTE > 0, else the next one in
  team order); `leader_team` is `((engineer_id, fte), ...)` of the booked
  members, or `None` when fewer than two are booked (the row then reads as a
  single leader's).
- **Demand split** (R66-8 / R66-9): `member_effort_shares`.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from fractions import Fraction

from scheduling.types import EngineerInput, ProjectInput, ScheduleInput

#: R66-1: a team has at most this many members.
MAX_TEAM_SIZE = 8

#: `(engineer_id, fte)` — one `StepSchedule.leader_team` entry.
TeamMember = tuple[str, float]


def validate_leader_team(project: ProjectInput) -> None:
    """R66-1 shape, as engine input validation (`ValueError`, never a silent
    default): empty, or 2..8 distinct non-empty engineer ids whose first is
    `leader_engineer_id`. A member that is not in the run input is not an
    error here (it is simply not present, R66-6)."""

    team = project.leader_team
    if not team:
        return
    pid = project.project_id
    if not isinstance(team, tuple):
        raise ValueError(f"project {pid!r}: leader_team must be a tuple, got {type(team).__name__}")
    if len(team) < 2:
        raise ValueError(
            f"project {pid!r}: leader_team has {len(team)} member(s); a team has "
            f"2..{MAX_TEAM_SIZE} (a single leader is leader_engineer_id with an empty leader_team)"
        )
    if len(team) > MAX_TEAM_SIZE:
        raise ValueError(
            f"project {pid!r}: leader_team has {len(team)} members (max {MAX_TEAM_SIZE})"
        )
    for i, eid in enumerate(team):
        if not isinstance(eid, str) or not eid:
            raise ValueError(f"project {pid!r}: leader_team[{i}]={eid!r} is not an engineer id")
    if len(set(team)) != len(team):
        raise ValueError(f"project {pid!r}: leader_team has a duplicate engineer")
    if team[0] != project.leader_engineer_id:
        raise ValueError(
            f"project {pid!r}: leader_team[0]={team[0]!r} must be the main leader "
            f"leader_engineer_id={project.leader_engineer_id!r}"
        )


def _fte_ok(fte: float) -> bool:
    return math.isfinite(fte) and fte > 0


def exact_fte(fte: float) -> Fraction:
    """An FTE as an exact decimal (`Engineer.fte` is `Numeric(3, 2)`)."""

    return Fraction(str(fte))


def team_fte(
    project: ProjectInput, fte_by_engineer: Mapping[str, float]
) -> Fraction | float | None:
    """`workflow.leader_fte_of` for a team project (R66-5 / R66-6):

    - `None` when no member is present (the walk reports `no_leader`);
    - `F` (an exact `Fraction`) when some present member has FTE > 0;
    - otherwise the first present member's FTE (<= 0 or not finite), so
      `analyse_project` reports the ADR 0032 `data_error` when design work
      is left."""

    ftes = [fte_by_engineer[eid] for eid in project.leader_team if eid in fte_by_engineer]
    if not ftes:
        return None
    valid = [f for f in ftes if _fte_ok(f)]
    if not valid:
        return ftes[0]
    return sum((exact_fte(f) for f in valid), Fraction(0))


def is_inactive(engineer: EngineerInput, week: int) -> bool:
    """`week` falls in one of the engineer's `inactive_weeks` ranges (R38-1)."""

    return any(a <= week and (b is None or week <= b) for a, b in engineer.inactive_weeks)


@dataclass(frozen=True)
class LeaderTeam:
    """One team project's members in the run input (see the module docstring)."""

    present: tuple[EngineerInput, ...]
    booked: tuple[EngineerInput, ...]
    rate: Fraction  # Σ exact FTE over the members with FTE > 0 (0 when none)

    @classmethod
    def of(cls, project: ProjectInput, engineers_by_id: Mapping[str, EngineerInput]) -> LeaderTeam:
        present = tuple(engineers_by_id[e] for e in project.leader_team if e in engineers_by_id)
        valid = tuple(e for e in present if _fte_ok(e.fte))
        return cls(
            present=present,
            booked=valid or present,
            rate=sum((exact_fte(e.fte) for e in valid), Fraction(0)),
        )

    @property
    def ids(self) -> tuple[str, ...]:
        """The booked members' ids, in team order."""

        return tuple(e.engineer_id for e in self.booked)

    @property
    def lead(self) -> EngineerInput | None:
        """The row's `assigned_engineer_id` engineer (R66-8), or None when no
        member is present."""

        return self.booked[0] if self.booked else None

    def row_team(self) -> tuple[TeamMember, ...] | None:
        """R66-8 `StepSchedule.leader_team`: the booked members and their FTE
        at run time; None when fewer than two are booked."""

        if len(self.booked) < 2:
            return None
        return tuple((e.engineer_id, e.fte) for e in self.booked)

    def supplies(self, weeks: range) -> bool:
        """Every booked member supplies (R38-1) in every week of `weeks`."""

        return not any(is_inactive(e, w) for e in self.booked for w in weeks)


def member_effort_shares(
    members: Sequence[TeamMember], effort: Fraction | int, *, equal: bool = False
) -> tuple[tuple[str, Fraction], ...]:
    """R66-8 / R66-9: a team row's (or a project's remaining) design effort
    split across its members, exactly, in member order.

    - `equal=False` (non-frozen rows; run-independent demand, R66-9): member
      `m` takes `effort × fte(m) / F` over the members with FTE > 0
      (`F = Σ fte`); a member with FTE <= 0 takes nothing.
    - `equal=True` (frozen, Done and pinned rows): every member takes
      `effort / k`.

    The shares sum to `effort` (empty when there is no member, or no member
    with FTE > 0 under the FTE split)."""

    total = Fraction(effort)
    if not members:
        return ()
    if equal:
        return tuple((eid, total / len(members)) for eid, _fte in members)
    valid = [(eid, exact_fte(f)) for eid, f in members if _fte_ok(f)]
    rate = sum((f for _eid, f in valid), Fraction(0))
    if rate == 0:
        return ()
    by_id = dict(valid)
    return tuple(
        (eid, total * by_id[eid] / rate if eid in by_id else Fraction(0)) for eid, _f in members
    )


def without_leader_teams(schedule_input: ScheduleInput) -> ScheduleInput:
    """R66-9: the What-if and the plan import use the main leader only, as
    before ADR 0074. Returns `schedule_input` itself when no project carries
    a team.

    Superseded for the What-if / plan import by
    `step_helpers.strip_teams_and_helpers` (ADR 0077 R68-10 as ruled: also
    strips helpers and sets `keep_first` first). This bare strip does not
    keep the key-2 position; kept for callers that only want teams removed."""

    if not any(p.leader_team for p in schedule_input.projects):
        return schedule_input
    return replace(
        schedule_input,
        projects=tuple(
            replace(p, leader_team=()) if p.leader_team else p for p in schedule_input.projects
        ),
    )
