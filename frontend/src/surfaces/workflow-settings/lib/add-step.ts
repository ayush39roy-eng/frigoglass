/**
 * P64 (ADR 0073, R64-3): the "Add step" dialog's defaults and request body.
 *
 * Only the dialog's DEFAULTS are worked out here — which step the new one waits
 * for, and which steps wait for it — read straight from the served precedence
 * (`predecessor_ids`). Every rule (cycles, names, codes, week ranges, the id and
 * position of the new step) is the server's; its 422 codes are shown as
 * plain text (`lib/api/error-messages.ts`).
 */

import type { WorkflowStepKind } from '@/types/enums';

import type { StepCreateRequest, WorkflowStepSetting } from '../api/types';

export const ADD_STEP_COPY = {
  help:
    "Existing projects get this step at 0 weeks, so their plans don't change until you set the weeks on a project or apply the template. New projects get the category weeks.",
  precedenceWarning: "This can move existing projects' plans after the next Recalculate.",
  nameRequired: 'Enter a name for the step.',
  overlap: 'A step cannot both come before and wait for the new step. Untick it in one of the two lists.',
  weeksRange: 'Weeks must be whole numbers from 0 to 104.',
  roomRange: 'Room weeks must be a whole number from 0 to the step’s weeks, or empty for Full.',
  failed: 'The step could not be added. Nothing was changed.',
} as const;

export const MAX_STEP_WEEKS = 104;

/** "Step <name> added to <n> projects" (singular for one). */
export function stepAddedMessage(name: string, projects: number): string {
  return `Step ${name} added to ${String(projects)} ${projects === 1 ? 'project' : 'projects'}`;
}

/** The served fields the defaults read. P69 (ADR 0078): a project's own steps
 *  (`ProjectStepRead`) have them too, so the project dialog shares these. */
export interface PrecedenceStep {
  step_id: string;
  sequence_order: number;
  predecessor_ids: readonly string[];
}

/** Steps in the served display order. */
export function orderedSteps<T extends PrecedenceStep = WorkflowStepSetting>(steps: readonly T[]): T[] {
  return [...steps].sort((a, b) => a.sequence_order - b.sequence_order);
}

/** R64-3 default predecessors: the step it is placed after. */
export function defaultPredecessors(afterId: string): string[] {
  return afterId === '' ? [] : [afterId];
}

/** R64-3 default successors: every step that waits for the "after" step, in display order. */
export function defaultSuccessors(steps: readonly PrecedenceStep[], afterId: string): string[] {
  return orderedSteps(steps)
    .filter((s) => s.predecessor_ids.includes(afterId))
    .map((s) => s.step_id);
}

export function sameSet(a: readonly string[], b: readonly string[]): boolean {
  if (a.length !== b.length) return false;
  const set = new Set(a);
  return b.every((x) => set.has(x));
}

export interface AddStepForm {
  name: string;
  code: string;
  kind: WorkflowStepKind;
  afterId: string;
  predecessors: string[];
  successors: string[];
  /** category → typed weeks (text, so a cleared field can be shown). */
  weeks: Record<string, string>;
  /** category → typed room weeks; '' = Full. Lab only. */
  roomWeeks: Record<string, string>;
}

/** Whether the precedence differs from the R64-3 defaults (the I69 warning). */
export function precedenceIsDefault(steps: readonly PrecedenceStep[], form: Pick<AddStepForm, 'afterId' | 'predecessors' | 'successors'>): boolean {
  return (
    sameSet(form.predecessors, defaultPredecessors(form.afterId)) &&
    sameSet(form.successors, defaultSuccessors(steps, form.afterId))
  );
}

/** Steps ticked in both lists (the server refuses that; shown before sending). */
export function overlappingSteps(form: Pick<AddStepForm, 'predecessors' | 'successors'>): string[] {
  const preds = new Set(form.predecessors);
  return form.successors.filter((s) => preds.has(s));
}

function parseWhole(text: string): number | null {
  const t = text.trim();
  if (!/^\d+$/.test(t)) return null;
  return Number(t);
}

/** A typed weeks value as sent, or null when it is not 0..104 whole weeks. */
export function parseWeeks(text: string): number | null {
  const n = parseWhole(text === '' ? '0' : text);
  return n !== null && n <= MAX_STEP_WEEKS ? n : null;
}

/** A typed room-weeks value: 'full' (empty), a number 0..weeks, or 'invalid'. */
export function parseRoomWeeks(text: string, weeks: number | null): number | 'full' | 'invalid' {
  if (text.trim() === '') return 'full';
  const n = parseWhole(text);
  if (n === null || weeks === null || n > weeks) return 'invalid';
  return n;
}

export interface AddStepFormIssues {
  name: boolean;
  overlap: string[];
  weeks: string[];
  roomWeeks: string[];
}

export function formIssues(form: AddStepForm, categories: readonly string[]): AddStepFormIssues {
  const lab = form.kind === 'lab';
  return {
    name: form.name.trim() === '',
    overlap: overlappingSteps(form),
    weeks: categories.filter((c) => parseWeeks(form.weeks[c] ?? '') === null),
    roomWeeks: lab
      ? categories.filter((c) => parseRoomWeeks(form.roomWeeks[c] ?? '', parseWeeks(form.weeks[c] ?? '')) === 'invalid')
      : [],
  };
}

export function hasIssues(issues: AddStepFormIssues): boolean {
  return issues.name || issues.overlap.length > 0 || issues.weeks.length > 0 || issues.roomWeeks.length > 0;
}

/**
 * The request body. Precedence equal to the defaults is sent as null (the
 * server's default, R64-3); room weeks only on a lab step.
 */
export function buildStepCreateRequest(
  steps: readonly WorkflowStepSetting[],
  form: AddStepForm,
  categories: readonly string[],
): StepCreateRequest {
  const sameDefaults = {
    predecessors: sameSet(form.predecessors, defaultPredecessors(form.afterId)),
    successors: sameSet(form.successors, defaultSuccessors(steps, form.afterId)),
  };
  const order = new Map(orderedSteps(steps).map((s, i) => [s.step_id, i]));
  const inOrder = (ids: readonly string[]) => [...ids].sort((a, b) => (order.get(a) ?? 0) - (order.get(b) ?? 0));
  const weeks = Object.fromEntries(categories.map((c) => [c, parseWeeks(form.weeks[c] ?? '') ?? 0]));
  const code = form.code.trim();
  const body: StepCreateRequest = {
    name: form.name.trim(),
    code: code === '' ? null : code,
    kind: form.kind,
    insert_after_step_id: form.afterId,
    predecessor_ids: sameDefaults.predecessors ? null : inOrder(form.predecessors),
    successor_ids: sameDefaults.successors ? null : inOrder(form.successors),
    weeks_by_category: weeks,
  };
  if (form.kind === 'lab') {
    body.lab_hold_weeks_by_category = Object.fromEntries(
      categories.map((c) => {
        const v = parseRoomWeeks(form.roomWeeks[c] ?? '', weeks[c] ?? 0);
        return [c, typeof v === 'number' ? v : null];
      }),
    );
  }
  return body;
}

/** The form a fresh dialog starts with: placed after the workflow's last step. */
export function initialAddStepForm(steps: readonly WorkflowStepSetting[], categories: readonly string[]): AddStepForm {
  const ordered = orderedSteps(steps);
  const afterId = ordered.at(-1)?.step_id ?? '';
  return {
    name: '',
    code: '',
    kind: 'design',
    afterId,
    predecessors: defaultPredecessors(afterId),
    successors: defaultSuccessors(steps, afterId),
    weeks: Object.fromEntries(categories.map((c) => [c, '0'])),
    roomWeeks: Object.fromEntries(categories.map((c) => [c, ''])),
  };
}
