"""P65 (ADR 0074 R65-8, I70): who a run row books, week by week.

A design run row of a project with a leader schedule may cross a handover:
its `leader_segments` (`[{engineer_id, from_week, to_week}]`, inclusive)
then name the leader of each part of the span, and `assigned_engineer_id` is
only the leader at its start. Every per-engineer reader (load, capacity,
utilisation, engineer views, own-assignment scope) goes through here, so a
segment's weeks count for the segment's engineer, never for the start
leader across the whole span. A row without segments books
`assigned_engineer_id` for `start_week .. end_week`, exactly as before.

Pure helpers plus one SQL predicate; no I/O.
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
    @property
    def leader_segments(self) -> Any: ...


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


def row_engineer_spans(row: _RunRowLike) -> list[EngineerSpan]:
    """The `(engineer, from, to)` parts of the row's span: its segments when
    stored (R65-8), else the assigned engineer over the whole span, else
    nothing."""

    segments = _segments(getattr(row, "leader_segments", None))
    if segments:
        return segments
    if row.assigned_engineer_id is None:
        return []
    return [(row.assigned_engineer_id, row.start_week, row.end_week)]


def row_engineer_ids(row: _RunRowLike) -> set[uuid.UUID]:
    """Every engineer the row books (segment leaders, else the assignee)."""

    return {eid for eid, _, _ in row_engineer_spans(row)}


def row_engineer_of_week(row: _RunRowLike, week: int) -> uuid.UUID | None:
    """The engineer the row books in `week` (None outside every part)."""

    for eid, frm, to in row_engineer_spans(row):
        if frm <= week <= to:
            return eid
    return None


def row_weeks_by_engineer(row: _RunRowLike) -> dict[uuid.UUID, list[int]]:
    """The weeks of the row per booked engineer."""

    out: dict[uuid.UUID, list[int]] = {}
    for eid, frm, to in row_engineer_spans(row):
        out.setdefault(eid, []).extend(range(frm, to + 1))
    return out


def books_engineer_filter(engineer_ids: Collection[uuid.UUID] | uuid.UUID) -> ColumnElement[bool]:
    """SQL: the run row books any of `engineer_ids`, as its assignee or in a
    `leader_segments` entry (JSONB containment, bound parameters)."""

    ids = [engineer_ids] if isinstance(engineer_ids, uuid.UUID) else list(engineer_ids)
    if not ids:
        return false()
    column = ScheduleRunProjectStep.leader_segments
    clauses: list[ColumnElement[bool]] = [ScheduleRunProjectStep.assigned_engineer_id.in_(ids)]
    clauses.extend(
        column.op("@>")(cast(literal([{"engineer_id": str(eid)}], JSONB), JSONB))
        for eid in ids
    )
    return or_(*clauses)


def split_weekly(
    row: _RunRowLike, weekly: Iterable[tuple[int, float]]
) -> dict[uuid.UUID, list[tuple[int, float]]]:
    """Attribute a row's per-week amounts (`(week, value)`) to the engineer
    the row books in that week; weeks booked by nobody are dropped."""

    out: dict[uuid.UUID, list[tuple[int, float]]] = {}
    for week, value in weekly:
        eid = row_engineer_of_week(row, week)
        if eid is not None:
            out.setdefault(eid, []).append((week, value))
    return out
