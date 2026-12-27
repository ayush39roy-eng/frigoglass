import * as React from 'react';
import { Link } from 'react-router-dom';
import { ArrowLeft, Pencil, RefreshCw } from 'lucide-react';

import { ProvisionalLeaderBadge } from '@/components/shared/capacity-roster-markers';
import { extraLeadersText, leaderTeamText } from '@/lib/leader-team';
import { NoLeaderLabel } from '@/components/shared/no-leader-label';
import { MultiResourceBadge } from '@/components/shared/multi-resource-badge';
import { PriorityMoveControl } from '@/components/shared/priority-move/priority-move-control';
import { BandOutcomeChip } from '@/components/shared/project-outcome-chips';
import { nonCountingOutcome } from '@/components/shared/schedule-outcome-meta';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { PROJECT_TYPE_LABELS } from '@/types/enums';

import type { WorkspaceResponse } from '../api/types';
import type { RecalcState } from '../hooks/use-recalc-flow';
import { NAME_UNAVAILABLE } from '../lib/people';
import { STEPS_RESOURCES_COPY } from '../lib/step-resources';
import { HealthBadge } from './health-badge';
import { RecalcStatus, RecalculateButton } from './recalc-status';

/**
 * Sticky header (docs/PROJECT_AND_STACK.md §2): name + ID, hub, category,
 * type, priority, health (server `health`, I13), leader and "Recalculate
 * schedule". The leader is `null` while OQ#8 withholds named-engineer data.
 */
export function WorkspaceHeader({
  data,
  canRecalculate,
  recalc,
  onEdit,
}: {
  data: WorkspaceResponse;
  canRecalculate: boolean;
  recalc: { state: RecalcState; start: () => void; busy: boolean };
  /** Register popup (owner 2026-11-17): opens the project's one "Edit" popup,
   *  the only place it opens since P44-T01 (the Projects row edits in place).
   *  Absent = no write. */
  onEdit?: ((trigger: HTMLElement) => void) | undefined;
}): React.JSX.Element {
  const p = data.project;
  const band = nonCountingOutcome(data.schedule.outcome);
  return (
    <header
      className="sticky top-0 z-20 -mx-gutter mb-stack border-b border-border bg-canvas/95 px-gutter py-s3 backdrop-blur-0"
      data-testid="workspace-header"
    >
      <div className="flex flex-wrap items-start justify-between gap-s3">
        <div className="min-w-0 space-y-1.5">
          <Link to="/timeline" className="inline-flex items-center gap-1 text-2xs text-text-muted hover:text-primary">
            <ArrowLeft className="size-3" aria-hidden="true" />
            Timeline
          </Link>
          {/* Health (and staleness, when present) is the single most important fact
              about a project — it sits beside the name, at name-line prominence,
              rather than level with the descriptive metadata chips below. */}
          <div className="flex min-w-0 flex-wrap items-center gap-2">
            <h1 className="truncate text-h1 tracking-tight text-text" title={p.name}>
              {p.name}
            </h1>
            <HealthBadge health={data.health} size="lg" />
            {/* P42 (ADR 0056): health is unchanged (I13); a queued P3 or a P4
                that is never planned also shows the served outcome text. */}
            {band ? (
              <BandOutcomeChip
                outcome={band}
                label={data.schedule.outcome_label}
                projectedEndWeek={data.schedule.projected_end_week}
                className="text-xs font-semibold"
              />
            ) : null}
            {/* P68 (ADR 0077, R68-8): served; scheduled first, like a VIP. */}
            {p.multi_resource === true ? (
              <MultiResourceBadge
                className="text-xs"
                countsTowardYear={data.schedule.counts_toward_year}
                description={STEPS_RESOURCES_COPY.explanation}
              />
            ) : null}
            {data.schedule.schedule_stale ? (
              <Badge
                tone="warning"
                className="gap-1 text-xs font-semibold"
                title="Progress or settings changed since the active schedule run — see Recalculate below"
                data-testid="header-stale-badge"
              >
                <RefreshCw className="size-3.5" aria-hidden="true" />
                Stale
              </Badge>
            ) : null}
          </div>
          <div className="flex flex-wrap items-center gap-1.5 text-2xs text-text-muted">
            <span className="font-mono" title={p.id}>
              ID {p.external_code ?? p.id.slice(0, 8)}
            </span>
            <span aria-hidden="true">·</span>
            <span>{p.hub}</span>
            {p.category ? <Badge tone="outline">{p.category}</Badge> : null}
            {p.type ? <Badge tone="neutral">{PROJECT_TYPE_LABELS[p.type]}</Badge> : null}
            {/* P11 (ADR 0015): a dropdown with Registration write, else the read-only pill. */}
            <PriorityMoveControl
              projectId={p.id}
              projectName={p.name}
              priority={p.priority}
              status={p.status}
              priorityApplicable={p.priority_applicable}
            />
            <span aria-hidden="true">·</span>
            {p.leader_engineer_id === null ? (
              // P24-T02: "No leader", plus the Left Out hint from the served `schedule.left_out`.
              <span className="inline-flex items-center gap-1">
                Leader: <NoLeaderLabel leftOut={data.schedule.left_out} inline />
              </span>
            ) : (
              <span className="inline-flex items-center gap-1" data-testid="header-leader">
                Leader: {p.leader_engineer_name ?? NAME_UNAVAILABLE}
                {/* P66 (ADR 0075): the rest of the team, named on hover and in Details. */}
                {extraLeadersText(p.leaders) !== null ? (
                  <span className="tabular-nums text-text-muted" title={leaderTeamText(p.leaders) ?? undefined} data-testid="header-leader-extra">
                    {extraLeadersText(p.leaders)}
                    <span className="sr-only"> more leaders: {leaderTeamText(p.leaders)}</span>
                  </span>
                ) : null}
                {/* P29 (ADR 0042 §7): the served flag; assigned by the data load, not a person. */}
                {p.leader_is_provisional === true ? <ProvisionalLeaderBadge /> : null}
              </span>
            )}
          </div>
        </div>
        {canRecalculate || onEdit ? (
          <div className="flex flex-col items-end gap-1">
            <div className="flex flex-wrap items-center justify-end gap-2">
              {onEdit ? (
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  aria-label={`Edit ${p.name}`}
                  title="Edit the project: registration, status, dates, times and steps"
                  onClick={(event) => onEdit(event.currentTarget)}
                  data-testid="workspace-edit"
                >
                  <Pencil aria-hidden="true" />
                  Edit
                </Button>
              ) : null}
              {canRecalculate ? <RecalculateButton onClick={recalc.start} busy={recalc.busy} /> : null}
            </div>
            {canRecalculate ? <RecalcStatus state={recalc.state} /> : null}
          </div>
        ) : null}
      </div>
    </header>
  );
}
