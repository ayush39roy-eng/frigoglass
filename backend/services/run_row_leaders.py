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


def row_engineer_spans(row: _RunRowLike) -> list[EngineerSpan]:
    """The `(engineer, from, to)` parts of the row: every team member over
    the whole span (R66-8), else the stored handover segments (R65-8), else
    the assigned engineer over the whole span, else nothing. The main
    leader / first segment comes first."""

    team = row_team(row)
    if team:
        return [(eid, row.start_week, row.end_week) for eid, _ in team]
    segments = _segments(getattr(row, "leader_segments", None))
    if segments:
        return segments
    if row.assigned_engineer_id is None:
        return []
    return [(row.assigned_engineer_id, row.start_week, row.end_week)]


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
    for column in (ScheduleRunProjectStep.leader_team, ScheduleRunProjectStep.leader_segments):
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
