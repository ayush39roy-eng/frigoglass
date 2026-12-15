import * as React from 'react';
import { ArrowDown, ArrowUp, Crown, X } from 'lucide-react';

import { NoLeaderLabel } from '@/components/shared/no-leader-label';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { LEADER_TEAM_COPY, MAX_LEADERS, addLeader, moveLeader, type LeaderTeamMember } from '@/lib/leader-team';
import { cn } from '@/lib/utils';

import type { EngineerOption } from '../api/engineers-api';

/**
 * P66 (ADR 0075, R66-1…R66-3): the project form's "Leaders" field. An ordered
 * list of engineers; the first is the main leader. Members can be removed,
 * moved up / down or made main; new ones are added from the same eligible
 * list the single Leader picker used (`GET /engineers?hub_id=`). At most 8, no
 * duplicates; the server validates (422 `LEADER_*`). An empty list is "No
 * leader". Controlled; the form sends the list as `leader_engineer_ids`.
 */
export function LeadersField({
  id,
  value,
  onChange,
  options,
  loading = false,
  served,
  hubSelected,
  invalid = false,
}: {
  /** The add select's id; the field's label points at it. */
  id: string;
  value: readonly string[];
  onChange: (next: string[]) => void;
  /** The eligible engineers of the picked hub (undefined while loading / no hub). */
  options: readonly EngineerOption[] | undefined;
  loading?: boolean;
  /** The served team, to name a member the eligible list no longer holds. */
  served: readonly LeaderTeamMember[];
  hubSelected: boolean;
  invalid?: boolean;
}): React.JSX.Element {
  const helpId = `${id}-help`;
  const triggerRef = React.useRef<HTMLButtonElement | null>(null);
  const full = value.length >= MAX_LEADERS;
  const available = (options ?? []).filter((e) => !value.includes(e.id));
  const nameOf = (engineerId: string): string =>
    options?.find((e) => e.id === engineerId)?.name ??
    served.find((m) => m.engineer_id === engineerId)?.name ??
    LEADER_TEAM_COPY.nameUnavailable;
  const placeholder = !hubSelected
    ? LEADER_TEAM_COPY.noHub
    : full
      ? LEADER_TEAM_COPY.full
      : LEADER_TEAM_COPY.addPlaceholder;

  const remove = (index: number): void => {
    onChange(value.filter((_, i) => i !== index));
    // The removed row's buttons are gone: keep focus inside the field.
    requestAnimationFrame(() => triggerRef.current?.focus());
  };

  return (
    <div className="flex flex-col gap-1.5" data-testid="reg-leaders">
      {value.length === 0 ? (
        <NoLeaderLabel className="text-xs" />
      ) : (
        <ol aria-label={LEADER_TEAM_COPY.label} className="flex flex-col gap-1" data-testid="reg-leaders-list">
          {value.map((engineerId, i) => {
            const name = nameOf(engineerId);
            const main = i === 0;
            return (
              <li
                key={engineerId}
                className={cn(
                  'flex min-w-0 items-center gap-1.5 rounded-md border px-2 py-1 text-xs',
                  main ? 'border-primary/40 bg-primary-subtle/40' : 'border-border bg-surface',
                )}
                data-testid="reg-leaders-item"
              >
                <span className="w-4 shrink-0 text-right tabular-nums text-text-muted" aria-hidden="true">
                  {i + 1}.
                </span>
                <span className="min-w-0 truncate font-medium text-text">{name}</span>
                {main ? (
                  <Badge tone="primary" className="shrink-0 whitespace-nowrap">
                    {LEADER_TEAM_COPY.main}
                  </Badge>
                ) : null}
                <span className="ml-auto flex shrink-0 items-center gap-0.5">
                  {main ? null : (
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon"
                      className="size-7"
                      aria-label={`Make ${name} the main leader`}
                      title="Make main leader"
                      onClick={() => onChange(moveLeader(value, i, 0))}
                    >
                      <Crown />
                    </Button>
                  )}
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    className="size-7"
                    aria-label={`Move ${name} up`}
                    title="Move up"
                    disabled={main}
                    onClick={() => onChange(moveLeader(value, i, i - 1))}
                  >
                    <ArrowUp />
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    className="size-7"
                    aria-label={`Move ${name} down`}
                    title="Move down"
                    disabled={i === value.length - 1}
                    onClick={() => onChange(moveLeader(value, i, i + 1))}
                  >
                    <ArrowDown />
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    className="size-7"
                    aria-label={`Remove ${name}`}
                    title="Remove"
                    onClick={() => remove(i)}
                  >
                    <X />
                  </Button>
                </span>
              </li>
            );
          })}
        </ol>
      )}
      {/* Controlled at "": picking an engineer adds them and the select resets. */}
      <Select value="" onValueChange={(next) => onChange(addLeader(value, next))} disabled={!hubSelected || full}>
        <SelectTrigger
          ref={triggerRef}
          id={id}
          className="h-8"
          aria-describedby={helpId}
          aria-invalid={invalid ? true : undefined}
          aria-busy={loading && hubSelected ? true : undefined}
        >
          <SelectValue placeholder={placeholder} />
        </SelectTrigger>
        <SelectContent>
          {available.map((e) => (
            <SelectItem key={e.id} value={e.id}>
              {e.name}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      <p id={helpId} className="text-2xs text-text-subtle" data-testid="reg-leaders-help">
        {LEADER_TEAM_COPY.help}
      </p>
    </div>
  );
}
