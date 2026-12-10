"""Several leaders on a project, by week range (ADR 0074; DOMAIN_RULES
"Several leaders by week range", R65-4 ... R65-9, I70).

A project with a non-empty `ProjectInput.leader_schedule` has a leader per
week: `leader(w)` is the engineer of the row covering absolute week `w`, or
none. Everything here is pure and deterministic (rows are sorted; no I/O), and
shared by the greedy walk, the CP-SAT pre-model walk (which routes every such
project through the greedy code) and the invariant validator, so all three
read the same weeks.

- **Usable week** (R65-5 / R65-6): `leader(w)` exists in the run input, is not
  inactive at `w` (`EngineerInput.inactive_weeks`) and has a valid FTE
  (finite, > 0). Its supply is `Fraction(str(fte))` (exact decimals, as
  `workflow.fte_span`). Whether the leader is *free* at `w` (I1) is the
  caller's resource state.
- **Searched design step** (Not Started, non-frozen): placed at start `s`, it
  occupies `s, s+1, ...` until `Σ supply ≥ d`; every week must be usable and
  free, else the next start is tried. With one leader the span is exactly
  `ceil(d / fte)` (ADR 0032 unchanged). See `greedy._search_scheduled_design`.
- **Fixed placement** (frozen span, Done span, manual pin window, In Progress
  / Blocked tail): never searched. Each occupied week books `leader(w)` when a
  row covers it (whatever that leader's FTE or activity), and nobody
  otherwise, which flags the row `no_leader` (R65-9). An In Progress /
  Blocked tail of a non-frozen project grows from its start, adding the
  supply of each usable week until the remaining effort is done
  (`fixed_end`); a week that is not usable adds nothing.
- **Row fields** (R65-8): `assigned_engineer_id = leader(start)`;
  `leader_segments` are the maximal runs of one leader over the row's span
  (weeks no row covers omitted), or `None` when one leader covers the whole
  span.

A project **without** a schedule never reaches this module's booking paths
(R65-4): it is scheduled from `leader_engineer_id` exactly as before.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from fractions import Fraction

from scheduling.types import EngineerInput, LeaderSpan, ProjectInput, ScheduleInput
from scheduling.weeks import MAX_ABSOLUTE_WEEK

#: `(engineer_id, from_week, to_week)`, inclusive — one `leader_segments` entry.
Segment = tuple[str, int, int]


def has_leader_schedule(project: ProjectInput) -> bool:
    """R65-4: a project with schedule rows is booked per week; any other
    project exactly as before ADR 0074."""

    return bool(project.leader_schedule)


def validate_leader_schedule(project: ProjectInput) -> None:
    """R65-2 shape, as engine input validation (`ValueError`, never a silent
    default): weeks are ints >= 1, `from_week <= to_week`, an open end only on
    the last row, rows sorted by `from_week` and non-overlapping, at most 8
    rows. An unknown engineer is not an error here: that row's weeks have no
    usable leader (and a schedule with no resolvable engineer is
    `no_leader`)."""

    rows = project.leader_schedule
    pid = project.project_id
    if len(rows) > 8:
        raise ValueError(f"project {pid!r}: leader schedule has {len(rows)} rows (max 8)")
    prev_to: int | None = 0
    for i, row in enumerate(rows):
        for name, value in (("from_week", row.from_week), ("to_week", row.to_week)):
            if value is None and name == "to_week":
                continue
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"project {pid!r}: leader row {i} {name}={value!r} is not >= 1")
        if not isinstance(row.engineer_id, str) or not row.engineer_id:
            raise ValueError(f"project {pid!r}: leader row {i} has no engineer_id")
        if row.to_week is not None and row.to_week < row.from_week:
            raise ValueError(
                f"project {pid!r}: leader row {i} ends ({row.to_week}) before it starts "
                f"({row.from_week})"
            )
        if row.to_week is None and i != len(rows) - 1:
            raise ValueError(f"project {pid!r}: only the last leader row may be open-ended")
        if prev_to is None or row.from_week <= prev_to:
            raise ValueError(
                f"project {pid!r}: leader rows must be sorted by from_week and must not "
                f"overlap (row {i} starts at {row.from_week})"
            )
        prev_to = row.to_week


def _fte_ok(fte: float) -> bool:
    return math.isfinite(fte) and fte > 0


def is_inactive(engineer: EngineerInput, week: int) -> bool:
    """`week` falls in one of the engineer's `inactive_weeks` ranges."""

    return any(a <= week and (b is None or week <= b) for a, b in engineer.inactive_weeks)


@dataclass(frozen=True)
class LeaderTimeline:
    """`leader(w)` and the per-week supply of one project's schedule."""

    rows: tuple[LeaderSpan, ...]
    engineers_by_id: Mapping[str, EngineerInput]

    @classmethod
    def of(
        cls, project: ProjectInput, engineers_by_id: Mapping[str, EngineerInput]
    ) -> LeaderTimeline:
        return cls(
            rows=tuple(sorted(project.leader_schedule, key=lambda r: r.from_week)),
            engineers_by_id=engineers_by_id,
        )

    def leader_at(self, week: int) -> str | None:
        """R65-5 `leader(w)`: the engineer of the row covering `week` when it
        is in the run input, else None."""

        for r in self.rows:
            if r.from_week <= week and (r.to_week is None or week <= r.to_week):
                return r.engineer_id if r.engineer_id in self.engineers_by_id else None
        return None

    def supply(self, week: int) -> Fraction | None:
        """The FTE `leader(week)` supplies at `week`, or None when the week is
        not usable (no leader, inactive, FTE <= 0)."""

        eid = self.leader_at(week)
        if eid is None:
            return None
        eng = self.engineers_by_id[eid]
        if not _fte_ok(eng.fte) or is_inactive(eng, week):
            return None
        return Fraction(str(eng.fte))

    def covers_from(self, week: int) -> bool:
        """Some row with a resolvable engineer covers a week >= `week`
        ("a row covers the remaining weeks", R65-5)."""

        return any(
            (r.to_week is None or r.to_week >= week) and r.engineer_id in self.engineers_by_id
            for r in self.rows
        )

    def resolving_engineers(self) -> tuple[EngineerInput, ...]:
        """Every distinct engineer of the schedule that is in the run input,
        in row order."""

        seen: dict[str, EngineerInput] = {}
        for r in self.rows:
            if r.engineer_id in self.engineers_by_id and r.engineer_id not in seen:
                seen[r.engineer_id] = self.engineers_by_id[r.engineer_id]
        return tuple(seen.values())

    def segments(self, start: int, end: int) -> tuple[Segment, ...]:
        """Maximal runs of one `leader(w)` over `start..end`, uncovered weeks
        omitted."""

        out: list[list[str | int]] = []
        for w in range(start, end + 1):
            eid = self.leader_at(w)
            if eid is None:
                continue
            if out and out[-1][0] == eid and out[-1][2] == w - 1:
                out[-1][2] = w
            else:
                out.append([eid, w, w])
        return tuple((str(e), int(a), int(b)) for e, a, b in out)

    def row_fields(self, start: int, end: int) -> tuple[str | None, tuple[Segment, ...] | None]:
        """R65-8 `(assigned_engineer_id, leader_segments)` of a design row
        spanning `start..end`."""

        segs = self.segments(start, end)
        first = self.leader_at(start)
        if len(segs) == 1 and segs[0] == (first, start, end):
            return first, None
        return first, segs

    def first_fit(
        self,
        earliest: int,
        effort: int,
        blocked: Callable[[str, int], bool],
        horizon: int = MAX_ABSOLUTE_WEEK,
    ) -> tuple[int, int] | str:
        """R65-5 search: the earliest `(start, end)` from `earliest` whose
        weeks are all usable and not `blocked(leader, week)` (the leader is
        busy), and whose summed FTE first reaches `effort` at `end <= horizon
        - 1` (the single-leader `w + span <= horizon` rule). On a failing week
        `f` every start `<= f` would still need `f`, so the next start tried
        is `f + 1` (the same result as trying `s + 1`). Returns `"no_leader"`
        when no row covers a week from the next start on, `"horizon"` when
        the horizon is reached first."""

        start = earliest
        while True:
            if not self.covers_from(start):
                return "no_leader"
            acc = Fraction(0)
            week = start
            while True:
                if week >= horizon:
                    return "horizon"
                supply = self.supply(week)
                eid = self.leader_at(week)
                if supply is None or eid is None or blocked(eid, week):
                    break
                acc += supply
                if acc >= effort:
                    return start, week
                week += 1
            start = week + 1

    def fixed_end(self, start: int, effort: int, limit: int = MAX_ABSOLUTE_WEEK) -> int | None:
        """The end of a fixed (non-searched) tail of `effort` weeks starting
        at `start`: the first `e` with `Σ_{w=start..e} supply(w) >= effort`,
        unusable weeks adding nothing. None when no such `e <= limit`
        exists (no row covers the weeks still needed)."""

        if effort <= 0:
            return start - 1
        acc = Fraction(0)
        w = start
        while w <= limit:
            f = self.supply(w)
            if f is not None:
                acc += f
                if acc >= effort:
                    return w
            elif not self.covers_from(w):
                return None
            w += 1
        return None


def without_leader_schedules(schedule_input: ScheduleInput) -> ScheduleInput:
    """R65-10: the What-if, the plan import and Monte Carlo ignore leader
    schedules and use the single (current) leader, as before ADR 0074. Returns
    `schedule_input` itself when no project carries a schedule."""

    if not any(p.leader_schedule for p in schedule_input.projects):
        return schedule_input
    return replace(
        schedule_input,
        projects=tuple(
            replace(p, leader_schedule=()) if p.leader_schedule else p
            for p in schedule_input.projects
        ),
    )


def projects_without_schedules(projects: Iterable[ProjectInput]) -> tuple[ProjectInput, ...]:
    """`without_leader_schedules` for a bare project tuple."""

    return tuple(replace(p, leader_schedule=()) if p.leader_schedule else p for p in projects)
