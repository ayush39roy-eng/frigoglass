"""Priority board (docs/API_CONTRACT_P12.md §2; ADR 0018).

`GET /priority-board?hub_id=`: every project in the caller's scope whose
`priority` is set, grouped into the five `ProjectPriority` columns (P1, P2,
P3, P4, Q, always all five, in that order). Projects with `priority = null`
are not shown. P36 (ADR 0050 §6, API_CONTRACT_P36 §1): inside a column the
cards are sorted as the scheduler walks the band (`band_rank` asc, nulls
last, then status, category rank from the `categories` table, id; was:
weighted score); each card serves its `band_rank` and `frozen`.

**P14-T01 (workflow-auditor finding M4).** ADR 0018 puts "schedulable or
pipeline" projects on the board, so only schedulable statuses are listed:
Commercialized, On Hold, Cancelled and Draft (`NON_SCHEDULABLE_STATUSES`)
are excluded. Moving them cannot change the plan. Column `count` and weeks
follow. A `status_` filter naming one of those statuses gives empty columns.

**RBAC.** `MATRIX` READ (Portfolio Manager, Hub Planner, Executive Viewer,
Admin, Super Admin); Engineer and Auditor get 403. Hub-scoped through
`services.hub_scope.hub_scope_filter`; `hub_id` is ANDed with that scope and
never widens it, so an out-of-scope hub gives five empty columns (ADR 0020).

**P13 (docs/API_CONTRACT_P13.md §6).** Further optional filters, all ANDed
server-side with the scope, `hub_id` and `region` (§3 semantics): `q` (a
case-insensitive substring of name or `external_code`, at most 100
characters, matched literally as a bound parameter), `category`, `type`,
`status_` and `leader_engineer_id`. Each column's `count`, `design_weeks`
and `lab_weeks` follow the filtered set; the weeks are each card's remaining
design / lab load in the active run
(`services.capacity_priority.remaining_run_load_by_project`).

**P25-T03 (ADR 0036, docs/API_CONTRACT_P25.md §5).** Each card also serves
`external_code` and the P1 capacity fill (`suggested_band` promoted,
`score_band`, `capacity_fill`, `capacity_fill_reason`), from the Matrix's
loader (`services.priority_capacity_fill`). Columns stay keyed by the
committed `Project.priority`, so counts and weeks do not change.

There is no write here: a drop calls the existing `POST
/projects/{id}/priority` (ADR 0015) or, inside a column, `POST
/projects/{id}/band-rank` (ADR 0050), which owns RBAC, the hard-gate 409,
audit, the recalculation and the coalesced follow-up run.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

import domain_constants as dc
from api.db import get_db
from api.deps import require_permission
from api.query_params import (
    CategoryListQuery,
    HubIdListQuery,
    LeaderListQuery,
    RegionListQuery,
    StatusListQuery,
    TypeListQuery,
)
from core.principal import Principal
from core.rbac import Action, Surface
from models.enums import (
    NON_SCHEDULABLE_STATUSES,
    ProjectPriority,
)
from models.project import Project
from schemas.priority_board import (
    PriorityBoardCard,
    PriorityBoardColumn,
    PriorityBoardResponse,
)
from services.active_run import get_active_run
from services.band_rank import band_sizes
from services.capacity_priority import remaining_run_load_by_project
from services.capacity_supply import round2
from services.categories import load_catalog
from services.category_type_filter import any_of, category_type_filter
from services.hub_scope import global_hub_filter, hub_scope_filter
from services.multi_resource import served_multi_resource
from services.plan_clock import PlanClock, get_plan_clock
from services.priority_capacity_fill import compute_capacity_fill
from services.project_cards import build_project_cards
from services.text_search import Q_MAX_LENGTH, project_search_filter

router = APIRouter(prefix="/priority-board", tags=["priority-board"])

_read = require_permission(Surface.MATRIX, Action.READ)

#: Column order, fixed by the contract.
COLUMN_ORDER: tuple[ProjectPriority, ...] = (
    ProjectPriority.P1,
    ProjectPriority.P2,
    ProjectPriority.P3,
    ProjectPriority.P4,
    ProjectPriority.Q,
)


@router.get("", response_model=PriorityBoardResponse)
async def get_priority_board(
    hub_id: HubIdListQuery = None,
    region: RegionListQuery = None,
    q: Annotated[str | None, Query(max_length=Q_MAX_LENGTH)] = None,
    category: CategoryListQuery = None,
    type_: TypeListQuery = None,
    status_: StatusListQuery = None,
    leader_engineer_id: LeaderListQuery = None,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(_read),
    clock: PlanClock = Depends(get_plan_clock),
) -> PriorityBoardResponse:
    stmt = (
        select(Project)
        .options(selectinload(Project.hub))
        .where(
            Project.priority.is_not(None),
            Project.status.not_in(NON_SCHEDULABLE_STATUSES),
        )
    )
    hub_filter = hub_scope_filter(current_user, Project.hub_id)
    if hub_filter is not None:
        stmt = stmt.where(hub_filter)
    # ADR 0020 hub / ADR 0025 country, ANDed with the scope above.
    global_filter = global_hub_filter(Project.hub_id, hub_id, region)
    if global_filter is not None:
        stmt = stmt.where(global_filter)
    # P13 (contract §6): every predicate a SQLAlchemy expression with bound
    # parameters; nothing is interpolated into SQL.
    # P31: OR within `category` / `type`, AND across; ANDed with the scope.
    selection = category_type_filter(category, type_)
    if selection is not None:
        stmt = stmt.where(selection)
    # ADR 0051: status / leader are lists (OR within, AND across).
    for column, values in (
        (Project.status, status_),
        (Project.leader_engineer_id, leader_engineer_id),
    ):
        predicate = any_of(column, values)
        if predicate is not None:
            stmt = stmt.where(predicate)
    # P51-T02: the one shared project search (`*` / `?` wildcards, the rest literal).
    search = project_search_filter(q)
    if search is not None:
        stmt = stmt.where(search)
    projects = (await db.execute(stmt)).scalars().all()

    active_run = await get_active_run(db)
    cards = await build_project_cards(db, projects, active_run, current_week=clock.week)
    remaining = await remaining_run_load_by_project(db, active_run, [p.id for p in projects])
    # P25-T03 (ADR 0036): the same one-pass loader as the Matrix, over the
    # hubs of the cards shown (already scoped). The walk itself uses every
    # project of each hub, so a card's fill matches its Matrix row.
    fill = await compute_capacity_fill(
        db, {p.hub_id for p in projects}, active_run=active_run, current_week=clock.week
    )

    # P60 (ADR 0068): hub rank over the full band, one windowed query.
    positions = await band_sizes(db)
    # P68 (ADR 0077 R68-8): the served badge, one pass.
    multi = await served_multi_resource(db, projects)
    by_column: dict[ProjectPriority, list[PriorityBoardCard]] = {p: [] for p in COLUMN_ORDER}
    design_by_column: dict[ProjectPriority, float] = {p: 0.0 for p in COLUMN_ORDER}
    lab_by_column: dict[ProjectPriority, float] = {p: 0.0 for p in COLUMN_ORDER}
    for project in projects:
        assert project.priority is not None  # filtered above
        card = cards[project.id]
        row_fill = fill.for_row(project.id, project.hub_id, card.band)
        design, lab = remaining.get(project.id, (0.0, 0.0))
        design_by_column[project.priority] += design
        lab_by_column[project.priority] += lab
        by_column[project.priority].append(
            PriorityBoardCard(
                project_id=project.id,
                name=project.name,
                external_code=project.external_code,
                hub_id=project.hub_id,
                hub=project.hub.name,
                category=project.category,
                status=project.status,
                score=card.score,
                band=card.band,
                suggested_band=row_fill.suggested_band,
                score_band=row_fill.score_band,
                capacity_fill=row_fill.capacity_fill,
                capacity_fill_reason=row_fill.capacity_fill_reason,
                hard_gated=card.hard_gated,
                is_vip=project.is_vip,
                multi_resource=multi.get(project.id, False),
                band_rank=project.band_rank,
                hub_rank=positions.hub_rank(project.id),
                hub_band_size=positions.hub_band_size(project.id),
                # P67 (ADR 0076): the continuous numbers, same read.
                **positions.overall(project.id),
                frozen=project.frozen,
                projected_end_week=card.projected_end_week,
                within_year=card.within_year,
                health=card.health,
                tracking_status=card.tracking_status,
                counts_toward_year=card.counts_toward_year,
                not_scheduled_priority=card.not_scheduled_priority,
                queued=card.counts_toward_year is False and not card.not_scheduled_priority,
                outcome_label=card.outcome_label,
            )
        )

    # P36 (ADR 0050 §6, R36-10, API_CONTRACT_P36 §1): the scheduling order's
    # keys 3a-5 + id, so the board shows the order the scheduler walks inside
    # a band: band_rank asc (null last), status ordinal, category rank from
    # the `categories` table (unknown / none last), project_id. VIP and frozen
    # are not floated (their cards carry badges). The browser never re-sorts.
    category_rank = (await load_catalog(db)).rank_by_code

    def board_key(c: PriorityBoardCard) -> tuple[bool, int, int, bool, int, str]:
        cat = category_rank.get(c.category) if c.category is not None else None
        return (
            c.band_rank is None,
            c.band_rank or 0,
            dc.SCHEDULABLE_STATUS_ORDER.get(c.status.value, len(dc.SCHEDULABLE_STATUS_ORDER)),
            cat is None,
            cat or 0,
            str(c.project_id),
        )

    columns: list[PriorityBoardColumn] = []
    for priority in COLUMN_ORDER:
        column_cards = sorted(by_column[priority], key=board_key)
        columns.append(
            PriorityBoardColumn(
                priority=priority,
                label=dc.PRIORITY_LABELS[priority.value],
                not_scheduled=priority.value in dc.NOT_SCHEDULED_PRIORITIES,
                queued_count=sum(1 for c in column_cards if c.queued),
                count=len(column_cards),
                cards=column_cards,
                design_weeks=round2(design_by_column[priority]),
                lab_weeks=round2(lab_by_column[priority]),
            )
        )
    return PriorityBoardResponse(
        run_id=active_run.id if active_run is not None else None, columns=columns
    )
