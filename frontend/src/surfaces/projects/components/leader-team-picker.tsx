import * as React from 'react';
import { ChevronDown, Crown } from 'lucide-react';

import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { LEADER_TEAM_COPY, MAX_LEADERS, addLeader, moveLeader, type LeaderTeamMember } from '@/lib/leader-team';
import { cn } from '@/lib/utils';

import type { EngineerOption } from '@/surfaces/registration/api/engineers-api';

import { CHANGED, EDIT_INPUT } from './register-edit-cells';

/**
 * P66-T04b (ADR 0075, R66-1…R66-3): the register grid's compact leader-team
 * picker (inline row edit and the bulk bar). The trigger reads "Main +2"; the
 * popover lists the eligible engineers of the row's hub (served
 * `GET /engineers?hub_id=`) as checkboxes. Ticking appends, so the order of
 * the picks is kept; the first is the main leader, and "Make main" moves
 * another member to the front. At most 8; no duplicates (a ticked engineer
 * is one entry). The server validates (422 `LEADER_*`). Controlled.
 */
export function LeaderTeamPicker({
  value,
  onChange,
  options,
  loading,
  served,
  label,
  changed = false,
  invalid = false,
  emptyText = 'Unassigned',
  triggerId,
  testId = 'leader-team-picker',
  className,
}: {
  /** The team, in order; `null` = nothing chosen yet (bulk bar "Choose…"). */
  value: readonly string[] | null;
  onChange: (next: string[]) => void;
  options: readonly EngineerOption[] | undefined;
  loading: boolean;
  /** The served team, to name a member the eligible list no longer holds. */
  served: readonly LeaderTeamMember[];
  /** The project (or "ticked rows"), for the accessible name. */
  label: string;
  changed?: boolean;
  invalid?: boolean;
  emptyText?: string;
  triggerId?: string;
  testId?: string;
  className?: string;
}): React.JSX.Element {
  const ids = React.useId();
  const team = value ?? [];
  const full = team.length >= MAX_LEADERS;
  const nameOf = (id: string): string =>
    options?.find((e) => e.id === id)?.name ??
    served.find((m) => m.engineer_id === id)?.name ??
    LEADER_TEAM_COPY.nameUnavailable;
  // Members the list no longer holds stay listed, so they can be unticked.
  const listed: { id: string; name: string }[] = [
    ...(options ?? []).map((e) => ({ id: e.id, name: e.name })),
    ...team.filter((id) => !(options ?? []).some((e) => e.id === id)).map((id) => ({ id, name: nameOf(id) })),
  ];
  const summary =
    value === null
      ? 'Choose…'
      : team.length === 0
        ? emptyText
        : `${nameOf(team[0] as string)}${team.length > 1 ? ` +${String(team.length - 1)}` : ''}`;
  const fullText =
    value === null ? 'not chosen' : team.length === 0 ? emptyText : team.map((id, i) => (i === 0 && team.length > 1 ? `${nameOf(id)} (main)` : nameOf(id))).join(', ');

  const toggle = (id: string, on: boolean): void => {
    onChange(on ? addLeader(team, id) : team.filter((m) => m !== id));
  };

  return (
    <span className={cn('flex min-w-0 p-0.5', changed && CHANGED, className)}>
      <Popover>
        <PopoverTrigger asChild>
          <button
            type="button"
            id={triggerId}
            className={cn(EDIT_INPUT, 'flex w-full cursor-pointer items-center justify-between gap-1 text-left')}
            aria-label={`Leaders of ${label}: ${fullText}`}
            aria-invalid={invalid ? true : undefined}
            aria-busy={loading ? true : undefined}
            data-changed={changed ? 'true' : undefined}
            data-testid={testId}
            title={team.length > 1 ? `Leaders: ${fullText}` : undefined}
          >
            <span className="truncate">{summary}</span>
            <ChevronDown className="size-3.5 shrink-0 text-text-muted" aria-hidden="true" />
          </button>
        </PopoverTrigger>
        <PopoverContent align="start" className="w-72 p-3" aria-label={`Leaders of ${label}`} data-testid={`${testId}-popover`}>
          <p className="mb-2 text-2xs text-text-subtle">{LEADER_TEAM_COPY.help}</p>
          {team.length > 1 ? (
            <ol aria-label="Leader order" className="mb-2 flex flex-col gap-0.5" data-testid={`${testId}-order`}>
              {team.map((id, i) => (
                <li key={id} className="flex min-w-0 items-center gap-1.5 text-xs">
                  <span className="w-4 shrink-0 text-right tabular-nums text-text-muted" aria-hidden="true">
                    {i + 1}.
                  </span>
                  <span className="min-w-0 truncate font-medium">{nameOf(id)}</span>
                  {i === 0 ? (
                    <span className="ml-auto shrink-0 rounded-pill bg-primary-subtle px-1.5 text-2xs font-semibold text-primary-subtle-fg">
                      Main
                    </span>
                  ) : (
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      className="ml-auto h-6 shrink-0 px-1.5 text-2xs"
                      aria-label={`Make ${nameOf(id)} the main leader`}
                      onClick={() => onChange(moveLeader(team, i, 0))}
                    >
                      <Crown aria-hidden="true" />
                      Make main
                    </Button>
                  )}
                </li>
              ))}
            </ol>
          ) : null}
          <fieldset>
            <legend className="mb-1 text-2xs font-semibold uppercase tracking-wide text-text-muted">Engineers</legend>
            {loading && listed.length === 0 ? (
              <p className="text-2xs text-text-muted">Loading the design resources…</p>
            ) : listed.length === 0 ? (
              <p className="text-2xs text-text-muted">No engineer in this hub.</p>
            ) : (
              <ul className="flex max-h-56 flex-col gap-0.5 overflow-y-auto scrollbar-thin">
                {listed.map((e) => {
                  const pos = team.indexOf(e.id);
                  const on = pos >= 0;
                  const id = `${ids}-${e.id}`;
                  return (
                    <li key={e.id} className="flex items-center gap-2 rounded px-1 py-0.5 text-xs hover:bg-surface-sunken">
                      <Checkbox
                        id={id}
                        checked={on}
                        disabled={!on && full}
                        onCheckedChange={(next) => toggle(e.id, next === true)}
                      />
                      <label htmlFor={id} className="min-w-0 flex-1 cursor-pointer truncate">
                        {e.name}
                      </label>
                      {pos === 0 ? <span className="text-2xs font-semibold text-primary-subtle-fg">Main</span> : null}
                    </li>
                  );
                })}
              </ul>
            )}
          </fieldset>
          <div className="mt-2 flex items-center justify-between gap-2 text-2xs text-text-muted">
            <span data-testid={`${testId}-count`}>
              {full ? LEADER_TEAM_COPY.full : `${String(team.length)} of ${String(MAX_LEADERS)}`}
            </span>
            <Button type="button" variant="ghost" size="sm" className="h-6 px-1.5 text-2xs" disabled={team.length === 0 && value !== null} onClick={() => onChange([])}>
              {emptyText === 'Unassigned' ? 'Clear (Unassigned)' : 'Clear'}
            </Button>
          </div>
        </PopoverContent>
      </Popover>
    </span>
  );
}
