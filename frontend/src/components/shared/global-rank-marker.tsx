import * as React from 'react';
import { Globe } from 'lucide-react';

import { cn } from '@/lib/utils';

/**
 * P60 (ADR 0068): the small muted globe number next to a hub rank — since P67
 * (ADR 0076) the served continuous `overall_rank`, shown only when no hub filter
 * is active. The full text is in the rank's tooltip, so this marker is hidden
 * from assistive tech.
 */
export function GlobalRankMarker({
  rank,
  hidden,
  className,
}: {
  /** The served `overall_rank`. */
  rank: number | null | undefined;
  /** A hub filter is active: show nothing. */
  hidden: boolean;
  className?: string;
}): React.JSX.Element | null {
  if (hidden || typeof rank !== 'number') return null;
  return (
    <span
      className={cn('inline-flex shrink-0 items-center font-mono text-2xs font-semibold leading-none tabular-nums text-text-muted', className)}
      aria-hidden="true"
      data-numeric=""
      data-testid="global-rank-marker"
      title={`Global rank #${String(rank)} (all hubs)`}
    >
      <Globe className="mr-0.5 inline size-3 align-[-2px]" aria-hidden="true" />
      {rank}
    </span>
  );
}
