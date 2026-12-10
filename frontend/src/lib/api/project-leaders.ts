/**
 * P65 (ADR 0074, DOMAIN_RULES "Several leaders by week range" R65-1…R65-10):
 * a project's leader schedule.
 *
 *   GET /projects/{id}/leaders   every role that can read the project
 *   PUT /projects/{id}/leaders   Super Admin only; replaces the whole list
 *
 * Weeks are absolute week-line indices (ADR 0063). The server validates the
 * list (422 `LEADER_*`), checks `base_version` (409 `EDIT_CONFLICT`), sets
 * the project's current leader (R65-3) and marks the plan stale. The browser
 * only mirrors the checks for early messages; it decides nothing.
 */

import { useQuery } from '@tanstack/react-query';

import { queryKeys } from '@/lib/query-keys';
import type { Id } from '@/types/common';

import { apiGet, apiSend, type ApiRequestOptions } from './client';

/** One row of the served schedule. `to_week` null = open-ended (last row only). */
export interface ProjectLeaderRow {
  engineer_id: Id;
  engineer_name: string;
  engineer_active: boolean;
  from_week: number;
  to_week: number | null;
  /** 1..100. Stored and shown; not scheduled (R65-7, OQ #128). */
  time_pct: number;
}

export interface ProjectLeadersResponse {
  project_id: Id;
  /** The project's current leader (R65-3), set by the server. */
  current_leader_engineer_id: Id | null;
  /** Opaque; sent back as `base_version` on the next PUT. */
  version: string | null;
  rows: ProjectLeaderRow[];
}

export interface ProjectLeaderWriteRow {
  engineer_id: Id;
  from_week: number;
  to_week: number | null;
  time_pct: number;
}

export interface ProjectLeadersPutRequest {
  base_version: string | null;
  rows: ProjectLeaderWriteRow[];
}

export function leadersPath(projectId: string): string {
  return `/projects/${encodeURIComponent(projectId)}/leaders`;
}

export function fetchProjectLeaders(
  projectId: string,
  options: Pick<ApiRequestOptions, 'signal'> = {},
): Promise<ProjectLeadersResponse> {
  return apiGet<ProjectLeadersResponse>(leadersPath(projectId), options);
}

export function putProjectLeaders(projectId: string, body: ProjectLeadersPutRequest): Promise<ProjectLeadersResponse> {
  return apiSend<ProjectLeadersResponse>('PUT', leadersPath(projectId), body);
}

/** `GET /projects/{id}/leaders` through the cache (no retry: a missing
 *  endpoint or a refusal simply leaves the single-leader edit as it is). */
export function useProjectLeaders(projectId: string | null | undefined, enabled = true) {
  return useQuery({
    queryKey: queryKeys.projectLeaders(projectId ?? ''),
    queryFn: ({ signal }) => fetchProjectLeaders(projectId ?? '', { signal }),
    enabled: enabled && !!projectId,
    retry: false,
    staleTime: 30_000,
  });
}

/** The hint on every single-leader control of a project with a schedule (R65-1). */
export const LEADER_SCHEDULE_LOCK_HINT = 'Set by the leader schedule';

/** The project page's Leaders section (anchor `#leaders`). */
export function leadersSectionHref(projectId: string): string {
  return `/projects/${encodeURIComponent(projectId)}#leaders`;
}
