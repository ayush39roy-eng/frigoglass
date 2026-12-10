import * as React from 'react';

import { LEADER_SCHEDULE_LOCK_HINT } from '@/lib/api/project-leaders';

import { LeaderSelect } from './register-edit-cells';

/**
 * P65 (ADR 0074, R65-1): the register row's leader select in edit mode, locked
 * with "Set by the leader schedule" when the served row says the project has a
 * leader schedule (`has_leader_schedule`). No request of its own.
 */
export function RegisterLeaderSelect({
  locked,
  ...props
}: React.ComponentProps<typeof LeaderSelect> & { locked: boolean }): React.JSX.Element {
  if (!locked) return <LeaderSelect {...props} />;
  return (
    <span className="flex min-w-0 flex-col" data-testid="register-leader-schedule-lock">
      <LeaderSelect {...props} lockedReason={LEADER_SCHEDULE_LOCK_HINT} />
      <span className="truncate text-2xs text-text-muted">{LEADER_SCHEDULE_LOCK_HINT}</span>
    </span>
  );
}
