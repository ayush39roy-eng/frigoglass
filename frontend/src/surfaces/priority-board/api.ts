// Mirrors of backend/schemas/priority_board.py (P12 contract §2), reconciled
// field for field with the P12-T03 backend on 2026-10-10.

/**
 * Priority board (ADR 0018). The server groups, sorts and counts the cards and
 * serves every outcome from the active run. A drop on another column is the
 * existing P11 priority move (`POST /projects/{id}/priority`); a drop inside a
 * column is the P36 re-rank (`POST /projects/{id}/band-rank`, ADR 0050). Both
 * writes live in `lib/api/priority-move.ts` (the shared move flow calls them);
 * they are re-exported here for this surface.
 */

import { useQuery } from '@tanstack/react-query';

import type { ServedHealth } from '@/components/shared/project-outcome-chips';
import type { TrackingStatus } from '@/components/shared/tracking-status-meta';
import { apiGet } from '@/lib/api/client';
import { queryKeys, sortedKeyList, type PriorityBoardFilters } from '@/lib/query-keys';
import type { ProjectFacets } from '@/surfaces/dashboard/api/types';
import type { Id } from '@/types/common';
import { toHubFilterParams, type HubSelection } from '@/stores/hub-filter';
import type { HubName, ProjectCategory, ProjectPriority, ProjectStatus } from '@/types/enums';

export interface PriorityBoardCard {
  project_id: Id;
  name: string;
  hub_id: Id;
  hub: HubName;
  category: ProjectCategory | null;
  status: ProjectStatus;
  /** P25-T03: the project's external code, null if none (tells similar names apart in the List layout). */
  external_code: string | null;
  /** Weighted priority score, as the Matrix serves it. */
  score: number | null;
  /** The stored score band; kept for existing clients, always equal to `score_band` (P25-T03). */
  band: ProjectPriority | null;
  /** P25-T03 (ADR 0036): the suggested band AFTER the hub's P1 capacity fill, as on Matrix rows. */
  suggested_band: ProjectPriority | null;
  /** P25-T03: the pure score band. */
  score_band: ProjectPriority | null;
  /** P25-T03: promoted to P1 by the hub's capacity fill. */
  capacity_fill: boolean;
  /** P25-T03: the served reason, shown verbatim in the tooltip. */
  capacity_fill_reason: string | null;
  /** True ⇒ pinned to P1, not draggable out (ADR 0018 §4). */
  hard_gated: boolean;
  is_vip: boolean;
  /** P68 (ADR 0077, R68-8): more than one resource, scheduled first like a VIP. Served. */
  multi_resource?: boolean;
  projected_end_week: number | null;
  within_year: boolean | null;
  health: ServedHealth | null;
  tracking_status: TrackingStatus;
  /** P36 (ADR 0050): the position inside the FULL band, 1..n, served (filters never change it);
   *  null only for a project the server does not rank. Drives scheduling (key 3a). */
  band_rank: number | null;
  /** P60 (ADR 0068): read-only, derived. Position among the projects of the SAME
   *  hub in the same band, in `band_rank` order (1..`hub_band_size`); null exactly
   *  when `band_rank` is null. Shown first everywhere a rank is shown. */
  hub_rank: number | null;
  /** P60: the number of ranked projects of this hub in the band; null with no hub rank. */
  hub_band_size: number | null;
  /** P67 (ADR 0076 R67-2): read-only, derived. The rank number running on
   *  across the bands P1, P2, P3, P4, Q (full band, every hub): if P1's last is
   *  32, P2's first is 33. Null exactly when `band_rank` is null. Shown in place
   *  of `band_rank` everywhere (the global number, on hover). */
  overall_rank: number | null;
  /** P67 (R67-4): this band's range in overall numbers ("P2 ranks are 33–60"). */
  overall_rank_first: number | null;
  overall_rank_last: number | null;
  /** P67 (R67-3): the same inside the project's hub, shown in place of `hub_rank`. */
  hub_overall_rank: number | null;
  /** P67 (R67-4): the hub's range in its band, in hub overall numbers. */
  hub_overall_rank_first: number | null;
  hub_overall_rank_last: number | null;
  /** P36 (R36-2): frozen projects schedule first whatever their board position (dates locked). */
  frozen: boolean;
  /** P42 (API_CONTRACT_P42 §2): the stored flags; null when not in the active run. */
  counts_toward_year?: boolean | null;
  not_scheduled_priority?: boolean | null;
  /** P42 (R42-7): the "Queued" badge — the stored bucket is QUEUED. The board
   *  keeps rank order; the scheduler walks every started P3 before every queued
   *  one (key 1a), so this badge is what tells them apart. */
  queued?: boolean;
  /** P42: the served non-counting text ("Queued — fits by W40", "Not
   *  scheduled (P4)"); null for a counting card. */
  outcome_label?: string | null;
}

export interface PriorityBoardColumn {
  priority: ProjectPriority;
  /** P42 (R42-1): the band label, e.g. "Must do this year". Q is still shown as "Q". */
  label: string;
  /** P42: true for P4 and Q — their (non-frozen) projects are never scheduled. Cards keep their ranks. */
  not_scheduled: boolean;
  /** P42: cards of this column with `queued` true. Served; never counted here. */
  queued_count: number;
  /** Served; equals `cards.length`. */
  count: number;
  /** P13-T12 (API_CONTRACT_P13 §6): the column's REMAINING design work from
   *  the current week, in weeks (2 dp), server-side, for the filtered set. Not
   *  the total planned load, so it differs from Capacity's load. Never summed
   *  from the cards. */
  design_weeks: number;
  /** P13-T12: the column's remaining lab work from the current week, in weeks. */
  lab_weeks: number;
  /** P36 (API_CONTRACT_P36 §1): sorted by `band_rank` (nulls last), then status,
   *  category rank, project id — the scheduling order, by the server. Never re-sorted here. */
  cards: PriorityBoardCard[];
}

export interface PriorityBoardResponse {
  /** The active run used for finish/health; null = none yet. */
  run_id: Id | null;
  /** Always five, in order P1, P2, P3, P4, Q. */
  columns: PriorityBoardColumn[];
}

export type { PriorityBoardFilters } from '@/lib/query-keys';
export {
  moveProjectBandRank,
  previewProjectBandRank,
  type BandRankAnchorPlacement,
  type BandRankPlacement,
} from '@/lib/api/priority-move';

/** True when no toolbar filter is set (the key then keeps its P12 shape). */
export function isEmptyBoardFilters(filters: PriorityBoardFilters | undefined): boolean {
  return (
    !filters ||
    Object.values(filters).every((v) => v === undefined || v === '' || (Array.isArray(v) && v.length === 0))
  );
}

/** P31 / multi-select: the key form — every list sorted, so press order never splits the cache. */
function keyBoardFilters(filters: PriorityBoardFilters): PriorityBoardFilters {
  return {
    ...filters,
    category: sortedKeyList(filters.category),
    type: sortedKeyList(filters.type),
    status_: sortedKeyList(filters.status_),
    leader_engineer_id: sortedKeyList(filters.leader_engineer_id),
  };
}

export function fetchPriorityBoard(
  hub: HubSelection,
  signal?: AbortSignal,
  filters?: PriorityBoardFilters,
): Promise<PriorityBoardResponse> {
  const hubParams = toHubFilterParams(hub.hubIds, hub.regions);
  return apiGet<PriorityBoardResponse>('/priority-board', {
    query: {
      // Multi-select contract §2: repeated, UNIONED by the server.
      hub_id: hubParams.hub_id,
      region: hubParams.region,
      // P13-T12: every filter is applied by the server (§3 semantics); the
      // column counts and D/L weeks follow the filtered set.
      q: filters?.q || undefined,
      // P31: repeated params (OR within, AND across); an empty list sends nothing.
      category: filters?.category && filters.category.length > 0 ? filters.category : undefined,
      type: filters?.type && filters.type.length > 0 ? filters.type : undefined,
      status_: filters?.status_ && filters.status_.length > 0 ? filters.status_ : undefined,
      leader_engineer_id:
        filters?.leader_engineer_id && filters.leader_engineer_id.length > 0 ? filters.leader_engineer_id : undefined,
    },
    signal,
  });
}

/** P13 (ADR 0025), multi-select: `hub` is the global hub / country selection,
 *  keyed as sorted lists. P13-T12: `filters` are the toolbar's server-side filters. */
export function usePriorityBoard(hub: HubSelection, filters?: PriorityBoardFilters) {
  const keyFilters = isEmptyBoardFilters(filters) || filters === undefined ? undefined : keyBoardFilters(filters);
  const key = queryKeys.priorityBoard(hub, keyFilters);
  const hubKeyJson = JSON.stringify(key[1]);
  return useQuery({
    queryKey: key,
    queryFn: ({ signal }) => fetchPriorityBoard(hub, signal, keyFilters),
    // Keep the board on screen while a new search / filter loads — but only
    // for the same hub / country selection, never another selection's columns.
    placeholderData: (previous, previousQuery) =>
      previousQuery !== undefined && JSON.stringify(previousQuery.queryKey[1]) === hubKeyJson ? previous : undefined,
  });
}

/** The leader list of `GET /dashboard/projects/facets` (API_CONTRACT_P13 §3) —
 *  the same endpoint, type and cache entry as the Dashboard register's filters
 *  (`ProjectFacets`, already pinned by the backend contract test).
 *  GDPR (OQ #8): `name` is null unless the leader is the caller. */
type BoardLeaderFacets = Pick<ProjectFacets, 'leaders'>;

/** P13-T12: Leader filter options. Every role that can read the board
 *  (`matrix`) can read the Dashboard; `enabled` still guards it. */
export function useBoardLeaderFacets(hub: HubSelection, enabled: boolean) {
  return useQuery({
    queryKey: queryKeys.dashboardProjectFacets(hub),
    queryFn: ({ signal }) =>
      apiGet<BoardLeaderFacets>('/dashboard/projects/facets', {
        query: { ...toHubFilterParams(hub.hubIds, hub.regions) },
        signal,
      }),
    enabled,
    staleTime: 60_000,
    retry: false,
  });
}
