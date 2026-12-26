"""Who a design run row books, and each engineer's share of its effort.

Three shapes of row, newest first:

- **Team row** (ADR 0075 R66-8, I71, runs since p75a): `leader_team`
  (`[{engineer_id, fte}]`, main leader first) lists the members booked for
  **every** week of the span; `assigned_engineer_id` is the main leader.
  Each member's share of the row's effort: `fte(m) / F` (`F = Σ fte > 0`)
  on a non-fixed row; `1 / k` on a frozen, Done or pinned row.
- **Handover row** (ADR 0074 R65-8, runs stored p74a .. p75a; kept, I14):
  `leader_segments` (`[{engineer_id, from_week, to_week[, fte]}]`) names the
  leader of each part of the span; each week's effort is that week's
  leader's.
- **Single row**: `assigned_engineer_id` for `start_week .. end_week`.

**Helpers** (ADR 0077 R68-9 as ruled, runs since p76a): any of the shapes
above may also carry `helpers` (`[{engineer_id, fte, from_week,
weeks_booked, effort}]`): each helper is booked for `from_week ..
from_week + weeks_booked - 1` with its own share of the row's effort; the
leader side takes the rest. The split is the engine's one function,
`scheduling.row_engineer_weeks` (I9); this module never re-derives it.

Every per-engineer reader (load, capacity, utilisation, engineer views,
own-assignment scope) goes through here. Pure helpers plus one SQL
predicate; no I/O.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Iterable, Sequence
from typing import Any, Protocol

from sqlalchemy import ColumnElement, cast, false, literal, or_
from sqlalchemy.dialects.postgresql import JSONB

from models.schedule import ScheduleRunProjectStep

#: `(engineer_id, from_week, to_week)`, inclusive.
EngineerSpan = tuple[uuid.UUID, int, int]


class _RunRowLike(Protocol):
    """A run row (`ScheduleRunProjectStep`) or a read-only view of one."""

    @property
    def assigned_engineer_id(self) -> uuid.UUID | None: ...
    @property
    def start_week(self) -> int: ...
    @property
    def end_week(self) -> int: ...


def _segments(raw: Sequence[Any] | None) -> list[EngineerSpan]:
    out: list[EngineerSpan] = []
    for seg in raw or ():
        try:
            out.append(
                (uuid.UUID(str(seg["engineer_id"])), int(seg["from_week"]), int(seg["to_week"]))
            )
        except (KeyError, TypeError, ValueError):
            continue
    return out


def row_team(row: Any) -> list[tuple[uuid.UUID, float | None]]:
    """A team row's members `(engineer_id, fte | None)`, main leader first;
    `[]` for any other row. A malformed entry is skipped."""

    out: list[tuple[uuid.UUID, float | None]] = []
    for m in getattr(row, "leader_team", None) or ():
        try:
            eid = uuid.UUID(str(m["engineer_id"]))
        except (KeyError, TypeError, ValueError):
            continue
        try:
            fte: float | None = float(m["fte"])
        except (KeyError, TypeError, ValueError):
            fte = None
        out.append((eid, fte))
    return out


def row_helpers(row: Any) -> list[tuple[uuid.UUID, int, int, float]]:
    """ADR 0077 (R68-9): the row's booked helpers `(engineer_id, from_week,
    weeks_booked, effort)`, in helper order; `[]` for none. A malformed entry
    is skipped."""

    out: list[tuple[uuid.UUID, int, int, float]] = []
    for h in getattr(row, "helpers", None) or ():
        try:
            eid = uuid.UUID(str(h["engineer_id"]))
            frm, n = int(h["from_week"]), int(h["weeks_booked"])
            effort = float(h.get("effort", 0.0))
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
        if n >= 1:
            out.append((eid, frm, n, effort))
    return out


def _leader_spans(row: _RunRowLike) -> list[EngineerSpan]:
    team = row_team(row)
    if team:
        return [(eid, row.start_week, row.end_week) for eid, _ in team]
    segments = _segments(getattr(row, "leader_segments", None))
    if segments:
        return segments
    if row.assigned_engineer_id is None:
        return []
    return [(row.assigned_engineer_id, row.start_week, row.end_week)]


def row_engineer_spans(row: _RunRowLike) -> list[EngineerSpan]:
    """The `(engineer, from, to)` parts of the row: every team member over
    the whole span (R66-8), else the stored handover segments (R65-8), else
    the assigned engineer over the whole span, else nothing. The main
    leader / first segment comes first. ADR 0077: then each booked helper
    over its own weeks (`from_week .. from_week + weeks_booked - 1`)."""

    spans = _leader_spans(row)
    spans.extend((eid, frm, frm + n - 1) for eid, frm, n, _x in row_helpers(row))
    return spans


def row_engineer_ids(row: _RunRowLike) -> set[uuid.UUID]:
    """Every engineer the row books."""

    return {eid for eid, _, _ in row_engineer_spans(row)}


def row_weeks_by_engineer(row: _RunRowLike) -> dict[uuid.UUID, list[int]]:
    """The weeks of the row per booked engineer."""

    out: dict[uuid.UUID, list[int]] = {}
    for eid, frm, to in row_engineer_spans(row):
        out.setdefault(eid, []).extend(range(frm, to + 1))
    return out


def books_engineer_filter(engineer_ids: Collection[uuid.UUID] | uuid.UUID) -> ColumnElement[bool]:
    """SQL: the run row books any of `engineer_ids`: as its assignee, a
    `leader_team` member or a `leader_segments` leader (JSONB containment,
    bound parameters)."""

    ids = [engineer_ids] if isinstance(engineer_ids, uuid.UUID) else list(engineer_ids)
    if not ids:
        return false()
    clauses: list[ColumnElement[bool]] = [ScheduleRunProjectStep.assigned_engineer_id.in_(ids)]
    for column in (
        ScheduleRunProjectStep.leader_team,
        ScheduleRunProjectStep.leader_segments,
        # ADR 0077 (R68-9): a booked helper.
        ScheduleRunProjectStep.helpers,
    ):
        clauses.extend(
            column.op("@>")(cast(literal([{"engineer_id": str(eid)}], JSONB), JSONB))
            for eid in ids
        )
    return or_(*clauses)


def team_shares(row: Any, *, fixed: bool) -> dict[uuid.UUID, float] | None:
    """R66-8: each member's share of a team row's effort (sums to 1), or None
    for a row without a team. Non-fixed: `fte(m) / F` over the members with
    a stored FTE > 0 (`F` their sum); fixed (frozen, Done, pinned), or no
    usable FTE stored: `1 / k`."""

    team = row_team(row)
    if not team:
        return None
    if not fixed:
        usable = [(eid, fte) for eid, fte in team if fte is not None and fte > 0]
        total = sum(fte for _, fte in usable)
        if usable and total > 0:
            return {eid: fte / total for eid, fte in usable}
    k = len(team)
    return {eid: 1 / k for eid, _ in team}


def split_weekly(
    row: Any, weekly: Iterable[tuple[int, float]], *, fixed: bool = False
) -> dict[uuid.UUID, list[tuple[int, float]]]:
    """Attribute a row's per-week amounts (`(week, value)`) to the engineers
    it books: a team row by `team_shares`; a handover row to each week's
    segment leader (weeks no segment covers are dropped); a single row to
    its assignee."""

    pairs = list(weekly)
    if row_helpers(row):
        return _split_with_helpers(row, pairs, fixed=fixed)
    shares = team_shares(row, fixed=fixed)
    if shares is not None:
        return {eid: [(w, v * share) for w, v in pairs] for eid, share in shares.items()}
    segments = _segments(getattr(row, "leader_segments", None))
    if segments:
        out: dict[uuid.UUID, list[tuple[int, float]]] = {}
        for week, value in pairs:
            for eid, frm, to in segments:
                if frm <= week <= to:
                    out.setdefault(eid, []).append((week, value))
                    break
        return out
    if row.assigned_engineer_id is None:
        return {}
    return {row.assigned_engineer_id: pairs}


def _split_with_helpers(
    row: Any, pairs: list[tuple[int, float]], *, fixed: bool
) -> dict[uuid.UUID, list[tuple[int, float]]]:
    """ADR 0077 (R68-9 as ruled): a row with booked helpers, split by the
    engine's `row_engineer_weeks` with the reader's per-week spread as the
    leader-side baseline. Each helper gets `effort / weeks_booked` on each of
    its weeks; the leader side the rest, by `fte / F` (or `1 / k` when
    fixed) over a team, else all to the assignee."""

    from scheduling import row_engineer_weeks

    view = {
        "kind": "design",
        "skipped": bool(getattr(row, "skipped", False)),
        "duration_weeks": getattr(row, "duration_weeks", 0),
        "start_week": row.start_week,
        "end_week": row.end_week,
        "assigned_engineer_id": (
            str(row.assigned_engineer_id) if row.assigned_engineer_id is not None else None
        ),
        "leader_team": getattr(row, "leader_team", None),
        "helpers": getattr(row, "helpers", None),
    }
    weekly = {int(w): v for w, v in pairs} if pairs else None
    out: dict[uuid.UUID, dict[int, float]] = {}
    for eid, week, value in row_engineer_weeks(view, fixed=fixed, weekly=weekly):
        try:
            key = uuid.UUID(str(eid))
        except (TypeError, ValueError):
            continue
        cells = out.setdefault(key, {})
        cells[week] = cells.get(week, 0.0) + float(value)
    return {eid: sorted(cells.items()) for eid, cells in out.items()}
