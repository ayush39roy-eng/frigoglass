import * as React from 'react';

import { extraLeadersText, leaderTeamText, type LeaderTeamMember } from '@/lib/leader-team';

import { LeaderSelect } from './register-edit-cells';

/** P66 (ADR 0075): why the register's single-leader select is locked on a team. */
export const LEADER_TEAM_LOCK_HINT = "Several leaders: edit them in the project's Edit form";

/**
 * P66 (ADR 0075, R66-3): the register row's leader select in edit mode. A
 * single-leader write means "a team of exactly this one engineer", so on a
 * served team of 2 or more the select is locked (the team is edited in the
 * project's Edit form, with the other details). No request of its own.
 */
export function RegisterLeaderSelect({
  team,
  ...props
}: React.ComponentProps<typeof LeaderSelect> & { team: readonly LeaderTeamMember[] }): React.JSX.Element {
  if (team.length < 2) return <LeaderSelect {...props} />;
  return (
    <span className="flex min-w-0 flex-col" data-testid="register-leader-team-lock">
      <LeaderSelect {...props} lockedReason={LEADER_TEAM_LOCK_HINT} />
      <span className="truncate text-2xs text-text-muted">{LEADER_TEAM_LOCK_HINT}</span>
    </span>
  );
}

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
