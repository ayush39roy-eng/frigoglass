import * as React from 'react';

import type { PriorityMoveApi } from '@/components/shared/priority-move/priority-move-context';
import { BandRankInput } from '@/surfaces/priority-board/components/band-rank-controls';
import { GlobalRankMarker } from '@/components/shared/global-rank-marker';
import { HubRankFlag } from '@/components/shared/hub-rank-flag';
import { hubRankScope, rankFactsOf, rankRangeHint, rankTooltip } from '@/lib/hub-rank';
import type { ProjectPriority } from '@/types/enums';

import { RANK_WHEN_SAVED, useRequestBandRank, type TypedRankKind } from './band-rank-request';

/**
 * P54 (ADR 0064): change a project's rank inside its priority band from
 * Project Registration — the register's Rank column and the edit form's
 * "Rank in P1: n of m". The same typed input as the Priority board
 * (`BandRankInput`) and the same request. P60 (ADR 0068): the rank shown and
 * edited is the HUB rank (the global rank is on hover). P67 (ADR 0076): both are
 * the continuous numbers (`hub_overall_rank` / `overall_rank`, P2 starts where
 * P1 ends), the typed one sent as `{ to_hub_overall_rank }`, with the served
 * range as a hint ("P2 ranks in PD-India are 33–44"). It goes through the
 * page's shared priority-move host, which opens the preview side panel; Confirm
 * applies and recalculates, exactly as on the board (P47 conflicts and the P49
 * reload hold live in that shared flow). The server converts the number and
 * answers 422 `RANK_OUTSIDE_BAND` (naming the range) outside the band.
 */

/** The six served P67 numbers a rank control reads (any project row has them). */
export interface ServedRanks {
  hub_overall_rank: number | null;
  hub_overall_rank_first: number | null;
  hub_overall_rank_last: number | null;
  overall_rank: number | null;
  overall_rank_first: number | null;
  overall_rank_last: number | null;
}

/**
 * The served rank as the board's input; `pending` from the request until the
 * flow settles. Read-only text when the caller may not move priorities.
 */
export function EditableBandRank({
  host,
  canMove,
  projectId,
  projectName,
  status,
  band,
  rank,
  dense = false,
  scope,
  tooltip = null,
  hint = null,
  hintVisible = false,
  kind = 'hub',
  marker = null,
}: {
  host: PriorityMoveApi | null;
  canMove: boolean;
  projectId: string;
  projectName: string;
  status: string | null;
  band: ProjectPriority;
  /** P60 (ADR 0068) / P67 (ADR 0076): the served continuous HUB number (`hub_overall_rank`). */
  rank: number;
  dense?: boolean;
  /** P60: "PD-India · P1" — where the hub rank counts. */
  scope?: string;
  /** P60: the served rank tooltip (hub line, plus the global line without a hub filter). */
  tooltip?: string | null;
  /** P67: the served range, "P2 ranks in PD-India are 33–44"; the input's description. */
  hint?: string | null;
  /** P67: show the hint as text (the form); otherwise it is for screen readers only. */
  hintVisible?: boolean;
  /** P67: which number `rank` is — the hub one (default) or the overall one. */
  kind?: TypedRankKind;
  /** Rendered right after the number, before the hint (the form's globe marker). */
  marker?: React.ReactNode;
}): React.JSX.Element {
  const request = useRequestBandRank(host);
  const hintId = React.useId();
  const hintNode = hint ? (
    <span id={hintId} className={hintVisible ? 'whitespace-nowrap text-text-muted' : 'sr-only'} data-testid="band-rank-hint">
      {hint}
    </span>
  ) : null;
  const [pending, setPending] = React.useState(false);
  const mounted = React.useRef(true);
  React.useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  if (!canMove || host === null) {
    return (
      <>
        <span
          className="font-mono text-2xs font-semibold tabular-nums text-text"
          data-numeric=""
          data-testid="band-rank-readonly"
          title={tooltip ?? undefined}
        >
          {rank}
        </span>
        {marker}
        {hintVisible ? hintNode : null}
      </>
    );
  }
  return (
    <>
      <BandRankInput
        name={projectName}
        band={band}
        rank={rank}
        inert={host.busy}
        pending={pending}
        dense={dense}
        {...(scope ? { scope } : {})}
        tooltip={tooltip}
        {...(hintNode ? { describedBy: hintId } : {})}
        onSubmit={(toRank) => {
          setPending(true);
          request(
            { projectId, projectName, priority: band, status },
            rank,
            toRank,
            () => {
              if (mounted.current) setPending(false);
            },
            scope,
            kind,
          );
        }}
      />
      {marker}
      {hintNode}
    </>
  );
}

/**
 * ADR 0064 R3: the form's line next to Priority. Edit mode with the saved band
 * unchanged. P60 (ADR 0068): the hub rank, the global rank on hover and a globe
 * marker. P67 (ADR 0076): continuous numbers with the served range as a hint,
 * "Rank in PD-India · P2: 35 · P2 ranks in PD-India are 33–44". A new project,
 * or a band changed in the unsaved form: "Ranked last in its band when saved",
 * input disabled. Nothing without a chosen band.
 */
export function BandRankField({
  mode,
  savedPriority,
  chosenPriority,
  projectId,
  projectName,
  status,
  ranks,
  host,
  canMove,
  hub = null,
  hubFiltered = false,
}: {
  mode: 'create' | 'edit';
  savedPriority: ProjectPriority | null;
  chosenPriority: ProjectPriority | null;
  projectId: string | null;
  projectName: string;
  status: string | null;
  /** P67 (ADR 0076): the served continuous numbers and ranges; null for a new project. */
  ranks: ServedRanks | null;
  host: PriorityMoveApi | null;
  canMove: boolean;
  /** P60: the hub name, for "PD-India · P1". */
  hub?: string | null;
  /** P60: a hub filter is active on the screen — the hub rank only. */
  hubFiltered?: boolean;
}): React.JSX.Element | null {
  if (chosenPriority === null) return null;
  const unsaved = mode === 'create' || projectId === null || chosenPriority !== savedPriority;
  if (unsaved) {
    return (
      <div className="flex items-center gap-2 text-2xs text-text-muted" data-testid="reg-band-rank">
        <input
          type="text"
          disabled
          value="—"
          aria-label={`Position in ${chosenPriority} (set when saved)`}
          className="h-5 w-10 cursor-not-allowed rounded-sm bg-surface-sunken pr-1 text-right font-mono text-2xs text-text-subtle opacity-60 ring-1 ring-inset ring-border-strong/50"
          data-testid="reg-band-rank-disabled"
        />
        <span>{RANK_WHEN_SAVED}</span>
      </div>
    );
  }
  const scope = hubRankScope(hub, chosenPriority);
  const facts = rankFactsOf(ranks ?? {}, chosenPriority, hub);
  const rank = ranks?.hub_overall_rank ?? null;
  const tooltip = rankTooltip(facts, hubFiltered);
  const hint = rankRangeHint(facts, 'hub');
  return (
    <div className="flex items-center gap-2 text-2xs text-text-muted" data-testid="reg-band-rank" title={tooltip ?? undefined}>
      <span>Rank in {scope}:</span>
      {rank === null ? (
        <span className="text-text-subtle">—</span>
      ) : (
        <>
          <HubRankFlag hub={hub} />
          <EditableBandRank
            host={host}
            canMove={canMove}
            projectId={projectId}
            projectName={projectName}
            status={status}
            band={chosenPriority}
            rank={rank}
            scope={scope}
            tooltip={tooltip}
            hint={hint}
            hintVisible
            marker={<GlobalRankMarker rank={ranks?.overall_rank} hidden={hubFiltered} />}
          />
        </>
      )}
    </div>
  );
}
