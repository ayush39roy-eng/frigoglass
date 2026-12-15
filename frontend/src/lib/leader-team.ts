/**
 * P66 (ADR 0075, DOMAIN_RULES "Leader team" R66-1…R66-3): a project's leader
 * team. All leaders work on the project together; more leaders make the
 * design steps shorter (the server schedules it, nothing here does).
 *
 * The team is served as `leaders` (ordered, the first is the main leader,
 * `leader_engineer_id`) and written as `leader_engineer_ids` through the
 * project's normal create / PATCH. The browser only keeps the order, refuses
 * duplicates and stops at 8 for early feedback; the server decides (422
 * `LEADER_DUPLICATE` / `LEADER_TEAM_TOO_LARGE` / `LEADER_INACTIVE`).
 */

import type { Id } from '@/types/common';

/** One served team member. `name` null only when the id has no resolvable name. */
export interface LeaderTeamMember {
  engineer_id: Id;
  name: string | null;
}

/** R66-1 / R66-2: at most 8 leaders. */
export const MAX_LEADERS = 8;

export const LEADER_TEAM_COPY = {
  label: 'Leaders',
  main: 'Main leader',
  help: 'All leaders work on this project together; more leaders make design steps shorter.',
  add: 'Add a leader',
  addPlaceholder: 'Add a leader',
  noHub: 'Select a hub first',
  full: `Up to ${String(MAX_LEADERS)} leaders`,
  noLeader: 'No leader',
  nameUnavailable: 'Name unavailable',
  notListed: 'Current leader',
} as const;

/**
 * The served team as ids, in order. A project served without `leaders` (an
 * older reader) or with an empty list but a main leader counts as a team of
 * that one leader.
 */
export function servedLeaderIds(project: {
  leader_engineer_id: Id | null;
  leaders?: readonly LeaderTeamMember[] | null | undefined;
}): Id[] {
  const team = project.leaders ?? [];
  if (team.length > 0) return team.map((m) => m.engineer_id);
  return project.leader_engineer_id === null ? [] : [project.leader_engineer_id];
}

/** The project with its served team as `leader_engineer_ids`: the field the
 *  form sends, so a changed team is compared and carried as `base` (ADR 0059). */
export function withServedLeaderIds<P extends { leader_engineer_id: Id | null; leaders?: readonly LeaderTeamMember[] | null | undefined }>(
  project: P,
): P & { leader_engineer_ids: Id[] } {
  return { ...project, leader_engineer_ids: servedLeaderIds(project) };
}

export function sameLeaderIds(a: readonly string[], b: readonly string[]): boolean {
  return a.length === b.length && a.every((v, i) => v === b[i]);
}

function memberName(m: LeaderTeamMember): string {
  return m.name ?? LEADER_TEAM_COPY.nameUnavailable;
}

/** "Anna (main), Ben, Chris"; a team of one is just "Anna"; null when empty. */
export function leaderTeamText(leaders: readonly LeaderTeamMember[] | null | undefined): string | null {
  if (!leaders || leaders.length === 0) return null;
  if (leaders.length === 1) return memberName(leaders[0] as LeaderTeamMember);
  return leaders.map((m, i) => (i === 0 ? `${memberName(m)} (main)` : memberName(m))).join(', ');
}

/** The register cell: "+2" after the main leader's name for a team of 3. */
export function extraLeadersText(leaders: readonly LeaderTeamMember[] | null | undefined): string | null {
  const n = (leaders?.length ?? 0) - 1;
  return n > 0 ? `+${String(n)}` : null;
}

/** Moves the member at `from` to `to` (both in range), keeping the others in order. */
export function moveLeader(ids: readonly string[], from: number, to: number): string[] {
  if (from < 0 || from >= ids.length || to < 0 || to >= ids.length || from === to) return [...ids];
  const next = [...ids];
  const [moved] = next.splice(from, 1);
  next.splice(to, 0, moved as string);
  return next;
}

/** Adds `id` at the end unless it is already there or the team is full. */
export function addLeader(ids: readonly string[], id: string): string[] {
  if (ids.includes(id) || ids.length >= MAX_LEADERS) return [...ids];
  return [...ids, id];
}

/** R66-2: the 422 codes of a refused team, shown on the Leaders field. */
export const LEADER_TEAM_ERROR_CODES = [
  'LEADER_DUPLICATE',
  'LEADER_TEAM_TOO_LARGE',
  'LEADER_INACTIVE',
  // P66-R01: the other team refusals the backend sends (`services/project_leaders.py`).
  'LEADER_NOT_IN_CAPACITY_HUB',
  'LEADER_CAT_NOT_ALLOWED',
  'UNKNOWN_LEADER',
  'LEADER_IDS_MISMATCH',
] as const;

export function isLeaderTeamError(code: string | null | undefined): boolean {
  return typeof code === 'string' && (LEADER_TEAM_ERROR_CODES as readonly string[]).includes(code);
}
