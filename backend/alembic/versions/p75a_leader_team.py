"""leader team: `project_leaders` becomes an ordered team; run-row `leader_team` (P66-T03, ADR 0075)

Revision ID: p75a_leader_team
Revises: p74a_project_leaders
Create Date: 2026-12-13

ADR 0075 (Accepted 2026-12-13), DOMAIN_RULES "Leader team" R66-1 … R66-11,
I71. Supersedes the ADR 0074 week-range schedule (p74a).

**Data conversion (R66-11).** Each project's existing `project_leaders`
rows (an ADR 0074 schedule, possibly real rows on the hosted demo) become a
team:

- the distinct engineers, in order of their first `from_week` (ties by row
  id);
- the project's current `leader_engineer_id` moves to the front when it is
  in that list;
- inactive engineers are dropped;
- 2 or more members left: the rows are rewritten as `(position 0..n-1,
  engineer_id)` and `leader_engineer_id` is the first member;
- exactly 1 left: the rows are deleted and `leader_engineer_id` is that
  member (a team of one is just the single leader, R66-1);
- none left: the rows are deleted and `leader_engineer_id` is kept.

Every converted project gets one `project.update` audit row (actor NULL,
`cause = "migration_p75a"`, before / after `leader_engineer_ids`) and, when
schedulable, `schedule_stale = true` (its leaders now work together, so
its next run differs). When the main leader changes (only possible when the
current leader was inactive or not in the schedule), one
`project_leader_history` row is NOT written: the history needs the plan
clock, which a migration does not have; the audit row records it.

**Schema.**

- `project_leaders`: drop the CHECKs `ck_project_leaders_time_pct_range` /
  `ck_project_leaders_week_range` and the columns `from_week`, `to_week`,
  `time_pct`; add `position` SMALLINT NOT NULL with CHECK `0..7` and
  UNIQUE `(project_id, position)`, plus UNIQUE `(project_id, engineer_id)`
  (R66-1: distinct members).
- `schedule_run_project_steps.leader_team` JSONB NULL (R66-8), additive.
  `leader_segments` / `no_leader` stay (I14: stored runs are never
  rewritten).

**Downgrade** drops `leader_team`, the new constraints and `position`, and
restores the week-range columns and CHECKs. A team cannot be expressed as
week ranges, so the team rows are deleted (the main leader stays in
`leader_engineer_id`). The audit rows stay (append-only).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "p75a_leader_team"
down_revision: str | Sequence[str] | None = "p74a_project_leaders"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "project_leaders"
_RUN_STEPS = "schedule_run_project_steps"
_NOTES = "migration p75a_leader_team (ADR 0075 R66-11)"
#: `models.enums.NON_SCHEDULABLE_STATUSES` as stored (frozen here: a
#: migration does not import application code).
_NON_SCHEDULABLE = ("Commercialized", "On Hold", "Cancelled", "Draft")

_SELECT_ROWS = sa.text(
    "SELECT pl.id, pl.project_id, pl.engineer_id, pl.from_week, e.active, "
    "p.leader_engineer_id, p.hub_id, p.status::text AS status "
    "FROM project_leaders pl "
    "JOIN engineers e ON e.id = pl.engineer_id "
    "JOIN projects p ON p.id = pl.project_id "
    "ORDER BY pl.project_id, pl.from_week, pl.id"
)
_DELETE_ROWS = sa.text("DELETE FROM project_leaders WHERE project_id = :pid")
_SET_LEADER = sa.text("UPDATE projects SET leader_engineer_id = :leader WHERE id = :pid")
_SET_STALE = sa.text("UPDATE projects SET schedule_stale = true WHERE id = :pid")
_INSERT_MEMBER = sa.text(
    "INSERT INTO project_leaders (id, project_id, engineer_id, position) "
    "VALUES (:id, :pid, :eid, :pos)"
)
_INSERT_AUDIT = sa.text(
    "INSERT INTO audit_log_entries "
    "(id, actor_user_id, action, entity_type, entity_id, hub_id, before_state, "
    "after_state, notes) VALUES (:id, NULL, 'project.update', 'Project', :entity_id, "
    ":hub_id, CAST(:before AS jsonb), CAST(:after AS jsonb), :notes)"
)


def convert_schedule(
    rows: Sequence[tuple[Any, bool]], current_leader: Any
) -> list[Any]:
    """R66-11 on one project's rows, given as `(engineer_id, active)` in
    `from_week` order. Returns the team (ordered, distinct, active only).
    Pure, so the tests call it directly."""

    order: list[Any] = []
    active: dict[Any, bool] = {}
    for eid, is_active in rows:
        if eid not in active:
            order.append(eid)
            active[eid] = bool(is_active)
    if current_leader is not None and current_leader in active:
        order.remove(current_leader)
        order.insert(0, current_leader)
    return [eid for eid in order if active[eid]]


def _read_schedules(bind: sa.Connection) -> dict[Any, list[Any]]:
    """Every project's ADR 0074 rows, read before the week columns go."""

    by_project: dict[Any, list[Any]] = {}
    for row in bind.execute(_SELECT_ROWS).mappings():
        by_project.setdefault(row["project_id"], []).append(dict(row))
    return by_project


def _convert(bind: sa.Connection, by_project: dict[Any, list[Any]]) -> None:
    for pid, rows in by_project.items():
        first = rows[0]
        leader_before = first["leader_engineer_id"]
        team = convert_schedule([(r["engineer_id"], r["active"]) for r in rows], leader_before)
        before_ids = [str(r["engineer_id"]) for r in rows]
        bind.execute(_DELETE_ROWS, {"pid": pid})
        if len(team) >= 2:
            for pos, eid in enumerate(team):
                bind.execute(
                    _INSERT_MEMBER, {"id": uuid.uuid4(), "pid": pid, "eid": eid, "pos": pos}
                )
        leader_after = team[0] if team else leader_before
        if leader_after != leader_before:
            bind.execute(_SET_LEADER, {"leader": leader_after, "pid": pid})
        if first["status"] not in _NON_SCHEDULABLE:
            bind.execute(_SET_STALE, {"pid": pid})
        after_ids = [str(e) for e in team] if len(team) >= 2 else (
            [str(leader_after)] if leader_after is not None else []
        )
        bind.execute(
            _INSERT_AUDIT,
            {
                "id": uuid.uuid4(),
                "entity_id": str(pid),
                "hub_id": first["hub_id"],
                "before": json.dumps(
                    {
                        "leader_engineer_id": str(leader_before) if leader_before else None,
                        "leader_schedule_engineer_ids": before_ids,
                    },
                    sort_keys=True,
                ),
                "after": json.dumps(
                    {
                        "leader_engineer_id": str(leader_after) if leader_after else None,
                        "leader_engineer_ids": after_ids,
                        "cause": "migration_p75a",
                    },
                    sort_keys=True,
                ),
                "notes": _NOTES,
            },
        )


def upgrade() -> None:
    bind = op.get_bind()
    schedules = _read_schedules(bind)
    op.add_column(_TABLE, sa.Column("position", sa.SmallInteger(), nullable=True))
    op.drop_constraint(op.f("ck_project_leaders_time_pct_range"), _TABLE, type_="check")
    op.drop_constraint(op.f("ck_project_leaders_week_range"), _TABLE, type_="check")
    op.drop_column(_TABLE, "time_pct")
    op.drop_column(_TABLE, "to_week")
    op.drop_column(_TABLE, "from_week")
    _convert(bind, schedules)
    op.alter_column(_TABLE, "position", existing_type=sa.SmallInteger(), nullable=False)
    op.create_check_constraint(
        op.f("ck_project_leaders_position_range"), _TABLE, "position BETWEEN 0 AND 7"
    )
    op.create_unique_constraint(
        op.f("uq_project_leaders_project_id_position"), _TABLE, ["project_id", "position"]
    )
    op.create_unique_constraint(
        op.f("uq_project_leaders_project_id_engineer_id"), _TABLE, ["project_id", "engineer_id"]
    )
    op.add_column(
        _RUN_STEPS,
        sa.Column("leader_team", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column(_RUN_STEPS, "leader_team")
    op.drop_constraint(op.f("uq_project_leaders_project_id_engineer_id"), _TABLE, type_="unique")
    op.drop_constraint(op.f("uq_project_leaders_project_id_position"), _TABLE, type_="unique")
    op.drop_constraint(op.f("ck_project_leaders_position_range"), _TABLE, type_="check")
    # A team has no week ranges: its rows cannot be expressed in the ADR 0074
    # shape. The main leader stays in `projects.leader_engineer_id`.
    op.execute(sa.text("DELETE FROM project_leaders"))
    op.drop_column(_TABLE, "position")
    op.add_column(_TABLE, sa.Column("from_week", sa.SmallInteger(), nullable=False))
    op.add_column(_TABLE, sa.Column("to_week", sa.SmallInteger(), nullable=True))
    op.add_column(
        _TABLE,
        sa.Column("time_pct", sa.SmallInteger(), nullable=False, server_default=sa.text("100")),
    )
    op.create_check_constraint(
        op.f("ck_project_leaders_time_pct_range"), _TABLE, "time_pct BETWEEN 1 AND 100"
    )
    op.create_check_constraint(
        op.f("ck_project_leaders_week_range"), _TABLE, "to_week IS NULL OR from_week <= to_week"
    )
