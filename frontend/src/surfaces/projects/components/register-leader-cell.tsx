import * as React from 'react';

import { extraLeadersText, leaderTeamText, type LeaderTeamMember } from '@/lib/leader-team';

/**
 * P66 (ADR 0075): the register's read cell — the main leader's served name,
 * then "+2" for a team of three; the whole team ("Anna (main), Ben, Chris")
 * on hover and for screen readers. Served fields only.
 */
export function RegisterLeaderName({
  name,
  team,
}: {
  /** The served main leader's name (`leader_name`). */
  name: string;
  team: readonly LeaderTeamMember[];
}): React.JSX.Element {
  const extra = extraLeadersText(team);
  if (extra === null) return <span className="truncate text-xs font-medium text-text">{name}</span>;
  const full = leaderTeamText(team) ?? name;
  return (
    <span className="flex min-w-0 items-center gap-1 text-xs" title={`Leaders: ${full}`} data-testid="register-leader-team">
      <span className="truncate font-medium text-text" aria-hidden="true">
        {name}
      </span>
      <span className="shrink-0 rounded-pill bg-surface-sunken px-1 text-2xs font-semibold tabular-nums text-text-muted" aria-hidden="true">
        {extra}
      </span>
      <span className="sr-only">Leaders: {full}</span>
    </span>
  );
}
