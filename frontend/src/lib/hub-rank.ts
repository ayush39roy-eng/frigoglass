/**
 * P60 (ADR 0068) + P67 (ADR 0076): the rank display rule, shared by every
 * surface that shows a rank (Priority board, Projects register, Registration
 * form / Workspace).
 *
 * P67: the numbers shown are the CONTINUOUS ones — they run on across the bands
 * P1, P2, P3, P4, Q, so if P1's last is 32, P2's first is 33.
 *
 * - Primary: the SERVED `hub_overall_rank` ("#35"), titled
 *   "#35 in PD-India · P2 · ranks 33–44".
 * - Hub / country filter active on the screen: the hub number only.
 * - No hub filter: the hub number, plus the served `overall_rank` on hover
 *   ("Global: #120 in P2, all hubs · ranks 100–160") and a small muted globe
 *   marker.
 *
 * Copy only: every number is a served field printed verbatim (I9). Nothing here
 * derives a rank, a range or an order.
 */

export interface RankFacts {
  /** The band (the project's set priority). */
  priority: string | null;
  /** The hub name, e.g. "PD-India"; null when the caller does not know it. */
  hub: string | null;
  hub_overall_rank?: number | null | undefined;
  hub_overall_rank_first?: number | null | undefined;
  hub_overall_rank_last?: number | null | undefined;
  overall_rank?: number | null | undefined;
  overall_rank_first?: number | null | undefined;
  overall_rank_last?: number | null | undefined;
}

/** Picks the six served P67 fields off any row that carries them. */
export function rankFactsOf(
  row: {
    hub_overall_rank?: number | null | undefined;
    hub_overall_rank_first?: number | null | undefined;
    hub_overall_rank_last?: number | null | undefined;
    overall_rank?: number | null | undefined;
    overall_rank_first?: number | null | undefined;
    overall_rank_last?: number | null | undefined;
  },
  priority: string | null,
  hub: string | null,
): RankFacts {
  return {
    priority,
    hub,
    hub_overall_rank: row.hub_overall_rank,
    hub_overall_rank_first: row.hub_overall_rank_first,
    hub_overall_rank_last: row.hub_overall_rank_last,
    overall_rank: row.overall_rank,
    overall_rank_first: row.overall_rank_first,
    overall_rank_last: row.overall_rank_last,
  };
}

/** "PD-India · P1" (or the band alone without a hub name). */
export function hubRankScope(hub: string | null, band: string): string {
  return hub ? `${hub} · ${band}` : band;
}

/** "33–60" (en dash) from two served numbers; null when either is missing. */
export function rankRange(first: number | null | undefined, last: number | null | undefined): string | null {
  if (typeof first !== 'number' || typeof last !== 'number') return null;
  return `${String(first)}–${String(last)}`;
}

function rangeSuffix(first: number | null | undefined, last: number | null | undefined): string {
  const range = rankRange(first, last);
  return range ? ` · ranks ${range}` : '';
}

/**
 * The form / register hint: "P2 ranks are 33–60" (all hubs) or, for the hub
 * number, "P2 ranks in PD-India are 33–44". Null without a served range.
 */
export function rankRangeHint(facts: RankFacts, which: 'hub' | 'global'): string | null {
  if (facts.priority === null) return null;
  if (which === 'global') {
    const range = rankRange(facts.overall_rank_first, facts.overall_rank_last);
    return range ? `${facts.priority} ranks are ${range}` : null;
  }
  const range = rankRange(facts.hub_overall_rank_first, facts.hub_overall_rank_last);
  if (!range) return null;
  return `${facts.priority} ranks in ${facts.hub ?? 'this hub'} are ${range}`;
}

/** "#35 in PD-India · P2 · ranks 33–44"; null without a served hub number or band. */
export function hubRankText(facts: RankFacts): string | null {
  if (facts.priority === null || typeof facts.hub_overall_rank !== 'number') return null;
  return `#${String(facts.hub_overall_rank)} in ${hubRankScope(facts.hub, facts.priority)}${rangeSuffix(
    facts.hub_overall_rank_first,
    facts.hub_overall_rank_last,
  )}`;
}

/** "Global: #120 in P2, all hubs · ranks 100–160"; null without a served overall number. */
export function globalRankText(facts: RankFacts): string | null {
  if (facts.priority === null || typeof facts.overall_rank !== 'number') return null;
  return `Global: #${String(facts.overall_rank)} in ${facts.priority}, all hubs${rangeSuffix(
    facts.overall_rank_first,
    facts.overall_rank_last,
  )}`;
}

/** The tooltip: the hub line, plus the global line only when no hub filter is active. */
export function rankTooltip(facts: RankFacts, hubFiltered: boolean): string | null {
  const hub = hubRankText(facts);
  if (hub === null) return null;
  const global = hubFiltered ? null : globalRankText(facts);
  return global ? `${hub}\n${global}` : hub;
}

/** True when the hub number is the first of its served range (↑ disabled). */
export function isFirstInHub(facts: Pick<RankFacts, 'hub_overall_rank' | 'hub_overall_rank_first'>): boolean {
  return (
    typeof facts.hub_overall_rank === 'number' &&
    typeof facts.hub_overall_rank_first === 'number' &&
    facts.hub_overall_rank <= facts.hub_overall_rank_first
  );
}

/** True when the hub ↓ step is known to be last in its hub from served data. */
export function isLastInHub(facts: Pick<RankFacts, 'hub_overall_rank' | 'hub_overall_rank_last'>): boolean {
  return (
    typeof facts.hub_overall_rank === 'number' &&
    typeof facts.hub_overall_rank_last === 'number' &&
    facts.hub_overall_rank >= facts.hub_overall_rank_last
  );
}
