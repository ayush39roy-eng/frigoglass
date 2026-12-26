/**
 * P68 (ADR 0077, DOMAIN_RULES "Step helpers and multi-resource priority"
 * R68-1…R68-3): extra engineers ("helpers") on one design step of a project,
 * for a number of weeks or days.
 *
 * Served as `step_helpers` on every project read and written as the FULL list
 * `step_helpers: [{step_id, engineer_id, amount, unit}]` through the project's
 * normal create / PATCH (the same `base` conflict path as the leader team). The
 * browser keeps the rows and sends them; every rule (design step, active,
 * not a leader, ranges, at most 8 per step, duplicates) is the server's 422.
 * Nothing here works out a span, a booking or a priority.
 */

import { withServedLeaderIds, type LeaderTeamMember } from '@/lib/leader-team';
import type { Id } from '@/types/common';

export type StepHelperUnit = 'weeks' | 'days';

/** `StepHelperWrite`: one helper as typed. */
export interface StepHelperWrite {
  step_id: string;
  engineer_id: Id;
  /** 1..104 for weeks, 1..520 for days (422 `HELPER_AMOUNT_RANGE`). */
  amount: number;
  unit: StepHelperUnit;
}

/** `StepHelperRead`: one stored helper, served sorted by (step_id, engineer_id). */
export interface StepHelperRead {
  step_id: string;
  step_name: string;
  engineer_id: Id;
  engineer_name: string;
  /** As typed: weeks for `unit = weeks`, else days. */
  amount: number;
  unit: StepHelperUnit;
  /** The stored days (weeks × 5). Served; not shown. */
  help_days: number;
  /** The plan-clock week the row was created or its amount last changed (server-set). */
  added_week: number;
}

export const STEP_HELPER_COPY = {
  legend: 'Step helpers',
  hint: 'Helpers speed up the step; the step waits until they are free. A project with more than one resource is scheduled first, like a VIP.',
  add: 'Add a helper',
  none: 'No helpers.',
  step: 'Step',
  engineer: 'Engineer',
  amount: 'Amount',
  unit: 'Unit',
  weeks: 'Weeks',
  days: 'Days',
  pickStep: 'Choose a step',
  pickEngineer: 'Choose an engineer',
  noDesignSteps: 'This project has no design steps to help on.',
  incomplete: 'Fill in the step, the engineer and a whole number for every helper row, or remove the row.',
  stepsUnavailable: "The project's steps could not be loaded, so helpers cannot be changed now.",
} as const;

/** R68-2 / R68-1: the 422 codes of a refused helper list, shown on the field. */
export const STEP_HELPER_ERROR_CODES = [
  'HELPER_AMOUNT_RANGE',
  'HELPER_DUPLICATE',
  'HELPER_LIMIT',
  'HELPER_STEP_NOT_DESIGN',
  'UNKNOWN_HELPER',
  'HELPER_INACTIVE',
  'HELPER_IS_LEADER',
] as const;

export function isStepHelperError(code: string | null | undefined): boolean {
  return typeof code === 'string' && (STEP_HELPER_ERROR_CODES as readonly string[]).includes(code);
}

function compareHelpers(a: StepHelperWrite, b: StepHelperWrite): number {
  return a.step_id.localeCompare(b.step_id) || a.engineer_id.localeCompare(b.engineer_id);
}

/** A helper list in the served order (step_id, engineer_id), as written. */
export function canonicalHelpers(list: readonly StepHelperWrite[]): StepHelperWrite[] {
  return list
    .map((h) => ({ step_id: h.step_id, engineer_id: h.engineer_id, amount: h.amount, unit: h.unit }))
    .sort(compareHelpers);
}

/** The served helpers in the write shape (the value `base.step_helpers` carries). */
export function servedStepHelpers(project: { step_helpers?: readonly StepHelperRead[] | null | undefined }): StepHelperWrite[] {
  return canonicalHelpers(project.step_helpers ?? []);
}

/** Same helper list, order ignored (the server compares it as a set). */
export function sameHelpers(a: readonly StepHelperWrite[], b: readonly StepHelperWrite[]): boolean {
  return JSON.stringify(canonicalHelpers(a)) === JSON.stringify(canonicalHelpers(b));
}

/** One helper row being edited; `amount` is the typed text. */
export interface StepHelperDraft {
  key: string;
  stepId: string;
  engineerId: string;
  amount: string;
  unit: StepHelperUnit;
}

let draftSeq = 0;
function nextKey(): string {
  draftSeq += 1;
  return `helper-${String(draftSeq)}`;
}

export function draftsFromServed(list: readonly StepHelperRead[] | null | undefined): StepHelperDraft[] {
  return (list ?? []).map((h) => ({
    key: nextKey(),
    stepId: h.step_id,
    engineerId: h.engineer_id,
    amount: String(h.amount),
    unit: h.unit,
  }));
}

/** A new empty row: weeks, the only design step pre-picked when there is one. */
export function newHelperDraft(stepId = ''): StepHelperDraft {
  return { key: nextKey(), stepId, engineerId: '', amount: '', unit: 'weeks' };
}

/** Whether a row can be sent: step and engineer chosen, a whole number typed.
 *  The range is the server's (422 `HELPER_AMOUNT_RANGE`). */
export function draftComplete(d: StepHelperDraft): boolean {
  return d.stepId !== '' && d.engineerId !== '' && /^\d+$/.test(d.amount.trim());
}

/** The rows as the request list, in the served order; null when a row is incomplete. */
export function draftsToWrite(drafts: readonly StepHelperDraft[]): StepHelperWrite[] | null {
  if (!drafts.every(draftComplete)) return null;
  return canonicalHelpers(
    drafts.map((d) => ({ step_id: d.stepId, engineer_id: d.engineerId, amount: Number(d.amount.trim()), unit: d.unit })),
  );
}

/** The drafts compared with the served list (an incomplete row counts as a change). */
export function helperDraftsChanged(drafts: readonly StepHelperDraft[], served: readonly StepHelperWrite[]): boolean {
  const list = draftsToWrite(drafts);
  return list === null || !sameHelpers(list, served);
}

/** "2 weeks" / "1 day": the amount as typed, with its unit. */
export function helperAmountText(h: { amount: number; unit: StepHelperUnit }): string {
  const one = h.amount === 1;
  return `${String(h.amount)} ${h.unit === 'weeks' ? (one ? 'week' : 'weeks') : one ? 'day' : 'days'}`;
}

/** "Ben, 2 weeks": one served helper in a list. */
export function helperText(h: Pick<StepHelperRead, 'engineer_name' | 'amount' | 'unit'>): string {
  return `${h.engineer_name}, ${helperAmountText(h)}`;
}

/** The served helpers of one step. */
export function helpersOfStep(list: readonly StepHelperRead[] | null | undefined, stepId: string): StepHelperRead[] {
  return (list ?? []).filter((h) => h.step_id === stepId);
}

export const MULTI_RESOURCE_COPY = {
  label: 'Multi-resource',
  title: 'Scheduled first, like VIP',
  /** R68-8 (as ruled): "schedules first" only while the project counts toward the year. */
  notCountingTitle: 'More than one resource. It does not count toward this year (queued or not scheduled), so it is not moved ahead.',
} as const;

/**
 * The project with its served list-valued edit fields in the shape the form
 * sends: `leader_engineer_ids` (P66) and `step_helpers` (P68). A changed field
 * is compared against these and its `base` (ADR 0059) is read from them.
 */
export function withServedEditFields<
  P extends {
    leader_engineer_id: Id | null;
    leaders?: readonly LeaderTeamMember[] | null | undefined;
    step_helpers?: readonly StepHelperRead[] | null | undefined;
  },
>(project: P): Omit<P, 'step_helpers'> & { leader_engineer_ids: Id[]; step_helpers: StepHelperWrite[] } {
  return { ...withServedLeaderIds(project), step_helpers: servedStepHelpers(project) };
}
