import * as React from 'react';
import { Plus, X } from 'lucide-react';

import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group';
import {
  newHelperDraft,
  STEP_HELPER_COPY,
  type StepHelperDraft,
  type StepHelperRead,
  type StepHelperUnit,
} from '@/lib/step-helpers';
import { cn } from '@/lib/utils';

import type { EngineerOption } from '../api/engineers-api';

/**
 * P68 (ADR 0077, R68-1…R68-3): the project form's "Step helpers" section.
 * Rows of (design step of this project, engineer, amount, Weeks / Days). The
 * whole list is sent as `step_helpers` with the form's PATCH; the server checks
 * every rule (422 `HELPER_*`, shown on this field). The browser only offers the
 * project's design steps and the active engineers who are not on the leader
 * team, and asks for a whole number. Controlled.
 */

const SELECT_CLASS = cn(
  'flex h-8 w-full min-w-0 rounded border border-border-strong bg-surface px-2 text-xs text-text',
  'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-canvas',
  'disabled:cursor-not-allowed disabled:opacity-60',
);

export interface HelperStepOption {
  step_id: string;
  name: string;
}

export function StepHelpersField({
  id,
  value,
  onChange,
  steps,
  stepsError = false,
  engineers,
  leaderIds,
  served,
  error,
  incomplete = false,
}: {
  /** The section's id (`<id>-help` describes every row). */
  id: string;
  value: readonly StepHelperDraft[];
  onChange: (next: StepHelperDraft[]) => void;
  /** The project's DESIGN steps, in row order (undefined while loading). */
  steps: readonly HelperStepOption[] | undefined;
  stepsError?: boolean;
  /** Every active engineer (any hub, R68-2), undefined while loading. */
  engineers: readonly EngineerOption[] | undefined;
  /** The leader team being edited: not offered as helpers (R68-2). */
  leaderIds: readonly string[];
  /** The served helpers, to name a step or engineer the lists no longer hold. */
  served: readonly StepHelperRead[];
  /** A server 422 on the field (readable copy). */
  error?: string | undefined;
  /** A row is missing its step, engineer or whole number (shown after Save). */
  incomplete?: boolean;
}): React.JSX.Element {
  const helpId = `${id}-help`;
  const errorId = `${id}-error`;
  const addRef = React.useRef<HTMLButtonElement | null>(null);
  const invalid = error !== undefined || incomplete;
  const describedBy = invalid ? `${helpId} ${errorId}` : helpId;

  const patchRow = (key: string, next: Partial<StepHelperDraft>): void => {
    onChange(value.map((r) => (r.key === key ? { ...r, ...next } : r)));
  };
  const removeRow = (key: string): void => {
    onChange(value.filter((r) => r.key !== key));
    requestAnimationFrame(() => addRef.current?.focus());
  };
  const addRow = (): void => {
    const only = steps && steps.length === 1 ? (steps[0]?.step_id ?? '') : '';
    onChange([...value, newHelperDraft(only)]);
  };

  const stepName = (stepId: string): string =>
    steps?.find((s) => s.step_id === stepId)?.name ?? served.find((h) => h.step_id === stepId)?.step_name ?? stepId;
  const engineerName = (engineerId: string): string =>
    engineers?.find((e) => e.id === engineerId)?.name ??
    served.find((h) => h.engineer_id === engineerId)?.engineer_name ??
    'Name unavailable';
  const offered = (engineers ?? []).filter((e) => !leaderIds.includes(e.id));
  const noSteps = steps !== undefined && steps.length === 0;

  return (
    <fieldset className="space-y-2 border-t border-border pt-5" data-testid="step-helpers-field" aria-describedby={describedBy}>
      <legend className="text-2xs font-semibold uppercase tracking-wide text-text-muted">{STEP_HELPER_COPY.legend}</legend>
      <p id={helpId} className="text-2xs text-text-subtle" data-testid="step-helpers-hint">
        {STEP_HELPER_COPY.hint}
      </p>
      {stepsError ? (
        <p className="text-2xs text-warning-subtle-fg" role="status">
          {STEP_HELPER_COPY.stepsUnavailable}
        </p>
      ) : null}
      {value.length === 0 ? (
        <p className="text-xs text-text-muted" data-testid="step-helpers-empty">
          {noSteps ? STEP_HELPER_COPY.noDesignSteps : STEP_HELPER_COPY.none}
        </p>
      ) : (
        <ol className="flex flex-col gap-2" aria-label={STEP_HELPER_COPY.legend} data-testid="step-helpers-list">
          {value.map((row, i) => {
            const n = String(i + 1);
            const rowId = `${id}-${row.key}`;
            const knownStep = steps?.some((s) => s.step_id === row.stepId) ?? false;
            const knownEngineer = offered.some((e) => e.id === row.engineerId);
            return (
              <li
                key={row.key}
                className="grid grid-cols-1 items-end gap-2 rounded-md border border-border bg-surface px-2 py-2 sm:grid-cols-[minmax(0,1.4fr)_minmax(0,1.2fr)_5rem_auto_auto]"
                data-testid="step-helper-row"
              >
                <div className="flex min-w-0 flex-col gap-0.5">
                  <label htmlFor={`${rowId}-step`} className="text-2xs text-text-muted">
                    {STEP_HELPER_COPY.step}
                    <span className="sr-only">{` (helper ${n})`}</span>
                  </label>
                  <select
                    id={`${rowId}-step`}
                    className={SELECT_CLASS}
                    value={row.stepId}
                    disabled={steps === undefined && row.stepId === ''}
                    aria-invalid={invalid && row.stepId === '' ? true : undefined}
                    aria-describedby={describedBy}
                    onChange={(e) => patchRow(row.key, { stepId: e.target.value })}
                    data-testid="step-helper-step"
                  >
                    <option value="">{STEP_HELPER_COPY.pickStep}</option>
                    {(steps ?? []).map((s) => (
                      <option key={s.step_id} value={s.step_id}>
                        {s.name}
                      </option>
                    ))}
                    {row.stepId !== '' && !knownStep ? <option value={row.stepId}>{stepName(row.stepId)}</option> : null}
                  </select>
                </div>
                <div className="flex min-w-0 flex-col gap-0.5">
                  <label htmlFor={`${rowId}-engineer`} className="text-2xs text-text-muted">
                    {STEP_HELPER_COPY.engineer}
                    <span className="sr-only">{` (helper ${n})`}</span>
                  </label>
                  <select
                    id={`${rowId}-engineer`}
                    className={SELECT_CLASS}
                    value={row.engineerId}
                    aria-invalid={invalid && row.engineerId === '' ? true : undefined}
                    aria-describedby={describedBy}
                    aria-busy={engineers === undefined ? true : undefined}
                    onChange={(e) => patchRow(row.key, { engineerId: e.target.value })}
                    data-testid="step-helper-engineer"
                  >
                    <option value="">{STEP_HELPER_COPY.pickEngineer}</option>
                    {offered.map((e) => (
                      <option key={e.id} value={e.id}>
                        {e.name}
                      </option>
                    ))}
                    {/* A served helper the list no longer offers (inactive, or now a leader)
                        stays named so it can be changed or removed; the server decides. */}
                    {row.engineerId !== '' && !knownEngineer ? (
                      <option value={row.engineerId}>{engineerName(row.engineerId)}</option>
                    ) : null}
                  </select>
                </div>
                <div className="flex min-w-0 flex-col gap-0.5">
                  <label htmlFor={`${rowId}-amount`} className="text-2xs text-text-muted">
                    {STEP_HELPER_COPY.amount}
                    <span className="sr-only">{` (helper ${n}, ${row.unit})`}</span>
                  </label>
                  <Input
                    id={`${rowId}-amount`}
                    type="number"
                    inputMode="numeric"
                    min={1}
                    max={row.unit === 'weeks' ? 104 : 520}
                    step={1}
                    className="h-8 tnum"
                    value={row.amount}
                    aria-invalid={invalid && !/^\d+$/.test(row.amount.trim()) ? true : undefined}
                    aria-describedby={describedBy}
                    onChange={(e) => patchRow(row.key, { amount: e.target.value })}
                    data-testid="step-helper-amount"
                  />
                </div>
                <ToggleGroup
                  type="single"
                  size="sm"
                  value={row.unit}
                  onValueChange={(next) => {
                    // Radix sends '' when the pressed item is pressed again: keep the unit.
                    if (next === 'weeks' || next === 'days') patchRow(row.key, { unit: next as StepHelperUnit });
                  }}
                  aria-label={`${STEP_HELPER_COPY.unit} (helper ${n})`}
                  data-testid="step-helper-unit"
                >
                  <ToggleGroupItem value="weeks" data-testid="step-helper-unit-weeks">
                    {STEP_HELPER_COPY.weeks}
                  </ToggleGroupItem>
                  <ToggleGroupItem value="days" data-testid="step-helper-unit-days">
                    {STEP_HELPER_COPY.days}
                  </ToggleGroupItem>
                </ToggleGroup>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  className="size-8"
                  aria-label={`Remove helper ${n}${row.engineerId ? ` (${engineerName(row.engineerId)})` : ''}`}
                  title="Remove"
                  onClick={() => removeRow(row.key)}
                  data-testid="step-helper-remove"
                >
                  <X />
                </Button>
              </li>
            );
          })}
        </ol>
      )}
      {error !== undefined || incomplete ? (
        <p id={errorId} role="alert" className="text-2xs text-danger" data-testid="step-helpers-error">
          {error ?? STEP_HELPER_COPY.incomplete}
        </p>
      ) : null}
      <Button
        ref={addRef}
        type="button"
        variant="secondary"
        size="sm"
        onClick={addRow}
        disabled={noSteps}
        data-testid="step-helpers-add"
      >
        <Plus aria-hidden="true" />
        {STEP_HELPER_COPY.add}
      </Button>
    </fieldset>
  );
}
