import * as React from 'react';

import type {
  PriorityMoveApi,
  PriorityMoveOutcome,
  PriorityMoveTarget,
} from '@/components/shared/priority-move/priority-move-context';
import type { ProjectPriority } from '@/types/enums';

/** P54 (ADR 0064 R3 / ADR 0050 §5): the form's copy for an unsaved band. */
export const RANK_WHEN_SAVED = 'Ranked last in its band when saved';

/** P67 (ADR 0076): which continuous number is typed — the hub one (shown first
 *  everywhere, ADR 0068) or the overall one (all hubs). */
export type TypedRankKind = 'hub' | 'global';

/**
 * One request: the same guards and options as the board's `rankTo`. P60 (ADR
 * 0068) + P67 (ADR 0076): `from` / `toRank` are the continuous numbers shown;
 * the body is `{ to_hub_overall_rank }` (the hub number, default) or
 * `{ to_overall_rank }`. The server converts it to the in-band position and
 * answers 422 `RANK_OUTSIDE_BAND` (naming the range) outside the band.
 * `scope` ("PD-India · P1") is the dialog's copy.
 */
export function useRequestBandRank(host: PriorityMoveApi | null): (
  target: PriorityMoveTarget & { priority: ProjectPriority },
  from: number,
  toRank: number,
  onSettled?: (outcome: PriorityMoveOutcome) => void,
  scope?: string,
  kind?: TypedRankKind,
) => void {
  return React.useCallback(
    (target, from, toRank, onSettled, scope, kind = 'hub') => {
      if (!host || !Number.isSafeInteger(toRank) || toRank < 1 || toRank === from) {
        onSettled?.('cancelled');
        return;
      }
      host.requestRankMove(
        target,
        kind === 'global' ? { to_overall_rank: toRank } : { to_hub_overall_rank: toRank },
        { position: toRank, fromPosition: from, ...(scope ? { scope } : {}), ...(onSettled ? { onSettled } : {}) },
      );
    },
    [host],
  );
}
