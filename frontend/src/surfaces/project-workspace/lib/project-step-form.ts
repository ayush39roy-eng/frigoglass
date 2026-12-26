/**
 * P69 (ADR 0078, DOMAIN_RULES "Project-only steps" R69-3 … R69-9 as ruled): the
 * project's own "Add step" / "Edit step" dialog — its defaults, the browser's
 * early checks and the request bodies.
 *
 * Only the dialog's DEFAULTS are worked out here (which step it waits for and
 * which steps wait for it, read from the served project DAG), as on the
 * workflow-wide dialog (`workflow-settings/lib/add-step.ts`). Every rule —
 * names, cycles, ranges, chambers of the region, the limit of 10 — is the
 * server's; its 422 codes are shown as plain text.
 */

import type {
  ProjectStepCreateRequest,
  ProjectStepRead,
  ProjectStepUpdateRequest,
  ProjectStepWarning,
} from '@/lib/api/project-steps';
import { MOVE_COPY } from '@/components/shared/priority-move/move-copy';
import { ApiError } from '@/lib/api/client';
import { apiErrorMessage } from '@/lib/api/error-messages';
import type { WorkflowStepKind } from '@/types/enums';
import {
  defaultPredecessors,
  defaultSuccessors,
  orderedSteps,
  overlappingSteps,
  parseRoomWeeks,
  parseWeeks,
  sameSet,
} from '@/surfaces/workflow-settings/lib/add-step';

export const PROJECT_STEP_DIALOG_COPY = {
  addTitle: 'Add step to this project',
  editTitle: 'Edit step',
  help: 'Only this project gets the step. Other projects and the workflow do not change.',
  nameRequired: 'Enter a name for the step.',
  overlap: 'A step cannot both come before and wait for this step. Untick it in one of the two lists.',
  predecessorsRequired: 'Choose at least one step this step waits for.',
  weeksRange: 'Weeks must be a whole number from 0 to 104.',
  roomRange: 'Room weeks must be a whole number from 0 to the step’s weeks, or empty for Full.',
  chambersRequired:
    'Choose at least one chamber. No chamber is set up for a step added to one project, so without one the step cannot be booked and the whole project is left out of the plan.',
  chambersWhy:
    'Required when the step has weeks and books a room: no chamber accepts a step added to one project unless you pick it here.',
  noChambers: "No chambers were found in this project's lab region.",
  chambersUnavailable: 'The chambers could not be loaded. Try again in a moment.',
  precedenceWarning: "This changes the project's plan after it is recalculated.",
  addFailed: 'The step could not be added. Nothing was changed.',
  editFailed: 'The step could not be saved. Nothing was changed.',
  removeFailed: 'The step could not be removed. Nothing was changed.',
  removeTitle: (name: string) => `Remove ${name} from this project?`,
  removeBody: "The step and its weeks, pins and helpers are removed from this project. Steps that waited for it wait for the steps before it instead.",
  removeProgressWarning:
    'Progress or actual weeks are recorded on this step. Removing it deletes them from this project.',
} as const;

/** R69-3 (as ruled): plain English for the served warnings. */
export const PROJECT_STEP_WARNING_COPY: Record<ProjectStepWarning, string> = {
  will_be_passed:
    'The project has already moved past this point, so the step will be marked as passed and books nothing.',
  skipped_certification_off:
    'Certification testing is off for this project, so this lab step is skipped (it books the full room).',
  moves_plan: "This changes the project's plan. The new dates show once the plan is recalculated.",
};

/** Readable copy for the codes this dialog can get; project-specific wording
 *  where the workflow-wide copy would mislead. Others use `apiErrorMessage`. */
export const PROJECT_STEP_ERROR_COPY: Record<string, string> = {
  DUPLICATE_STEP_NAME: 'This project already has a step with that name. Choose a different name.',
  BAD_WEEKS: 'Weeks must be a whole number from 0 to 104.',
  BAD_PREDECESSOR: 'One of the chosen steps is no longer on this project. Reload the page and try again.',
  CYCLE:
    'This order would make a loop: a step would wait for itself, or a step is both before and after this one. Change the steps it waits for or the steps that wait for it.',
  LAB_HOLD_RANGE: 'Room weeks must be between 0 and the step’s weeks, or Full.',
};

/** The recalc outcome of a write, in words (ADR 0015 statuses). */
export function recalcStatusCopy(status: string, manualMode: boolean): string {
  switch (status) {
    case 'queued':
      return 'Saved. The timeline is being recalculated.';
    case 'deferred':
      return manualMode ? MOVE_COPY.manualDeferred : MOVE_COPY.deferred;
    case 'not_needed':
      return "Saved. This project isn't in the plan, so no timeline change.";
    default:
      return 'Saved. The timeline was not recalculated. Press Recalculate schedule to update it.';
  }
}

export interface ProjectStepForm {
  name: string;
  code: string;
  kind: WorkflowStepKind;
  /** Add only: the step it is placed after. */
  afterId: string;
  predecessors: string[];
  successors: string[];
  weeks: string;
  /** '' = Full. Lab only. */
  roomWeeks: string;
  /** Lab only. */
  chamberIds: string[];
}

/** Add: placed after the project's last step, default precedence, 0 weeks. */
export function initialAddForm(steps: readonly ProjectStepRead[]): ProjectStepForm {
  const afterId = orderedSteps(steps).at(-1)?.step_id ?? '';
  return {
    name: '',
    code: '',
    kind: 'design',
    afterId,
    predecessors: defaultPredecessors(afterId),
    successors: defaultSuccessors(steps, afterId),
    weeks: '0',
    roomWeeks: '',
    chamberIds: [],
  };
}

/** Edit: the served step as it is. */
export function initialEditForm(step: ProjectStepRead): ProjectStepForm {
  return {
    name: step.name,
    code: step.code,
    kind: step.kind,
    afterId: '',
    predecessors: [...step.predecessor_ids],
    successors: [...step.successor_ids],
    weeks: String(step.weeks),
    roomWeeks: step.lab_hold_weeks === null ? '' : String(step.lab_hold_weeks),
    chamberIds: [...step.chamber_ids],
  };
}

export interface ProjectStepFormIssues {
  name: boolean;
  predecessors: boolean;
  overlap: string[];
  weeks: boolean;
  roomWeeks: boolean;
  chambers: boolean;
}

/** Whether a lab step needs a chamber: weeks > 0 and a room that is not 0 (R69-3). */
export function chambersRequired(form: ProjectStepForm): boolean {
  if (form.kind !== 'lab') return false;
  const weeks = parseWeeks(form.weeks);
  const room = parseRoomWeeks(form.roomWeeks, weeks);
  return weeks !== null && weeks > 0 && room !== 0;
}

export function formIssues(form: ProjectStepForm): ProjectStepFormIssues {
  const lab = form.kind === 'lab';
  const weeks = parseWeeks(form.weeks);
  return {
    name: form.name.trim() === '',
    predecessors: form.predecessors.length === 0,
    overlap: overlappingSteps(form),
    weeks: weeks === null,
    roomWeeks: lab && parseRoomWeeks(form.roomWeeks, weeks) === 'invalid',
    chambers: chambersRequired(form) && form.chamberIds.length === 0,
  };
}

export function hasIssues(i: ProjectStepFormIssues): boolean {
  return i.name || i.predecessors || i.overlap.length > 0 || i.weeks || i.roomWeeks || i.chambers;
}

/** Whether the precedence differs from the add defaults (the plan may move). */
export function addPrecedenceIsDefault(steps: readonly ProjectStepRead[], form: ProjectStepForm): boolean {
  return (
    sameSet(form.predecessors, defaultPredecessors(form.afterId)) &&
    sameSet(form.successors, defaultSuccessors(steps, form.afterId))
  );
}

function inOrder(steps: readonly ProjectStepRead[], ids: readonly string[]): string[] {
  const order = new Map(orderedSteps(steps).map((s, i) => [s.step_id, i]));
  return [...ids].sort((a, b) => (order.get(a) ?? 0) - (order.get(b) ?? 0));
}

function roomValue(form: ProjectStepForm): number | null {
  const v = parseRoomWeeks(form.roomWeeks, parseWeeks(form.weeks));
  return typeof v === 'number' ? v : null;
}

/** `POST` body: default precedence as null (the server's default, R69-3). */
export function buildCreateRequest(steps: readonly ProjectStepRead[], form: ProjectStepForm): ProjectStepCreateRequest {
  const code = form.code.trim();
  const body: ProjectStepCreateRequest = {
    name: form.name.trim(),
    code: code === '' ? null : code,
    kind: form.kind,
    insert_after_step_id: form.afterId,
    predecessor_ids: sameSet(form.predecessors, defaultPredecessors(form.afterId)) ? null : inOrder(steps, form.predecessors),
    successor_ids: sameSet(form.successors, defaultSuccessors(steps, form.afterId)) ? null : inOrder(steps, form.successors),
    weeks: parseWeeks(form.weeks) ?? 0,
  };
  if (form.kind === 'lab') {
    body.lab_hold_weeks = roomValue(form);
    body.chamber_ids = [...form.chamberIds];
  }
  return body;
}

/** `PATCH` body: only the fields that differ from the served step. */
export function buildUpdateRequest(
  steps: readonly ProjectStepRead[],
  step: ProjectStepRead,
  form: ProjectStepForm,
): ProjectStepUpdateRequest {
  const body: ProjectStepUpdateRequest = {};
  const name = form.name.trim();
  if (name !== step.name) body.name = name;
  const code = form.code.trim();
  if (code !== '' && code !== step.code) body.code = code;
  if (form.kind !== step.kind) body.kind = form.kind;
  if (!sameSet(form.predecessors, step.predecessor_ids)) body.predecessor_ids = inOrder(steps, form.predecessors);
  if (!sameSet(form.successors, step.successor_ids)) body.successor_ids = inOrder(steps, form.successors);
  const weeks = parseWeeks(form.weeks) ?? step.weeks;
  if (weeks !== step.weeks) body.weeks = weeks;
  if (form.kind === 'lab') {
    const room = roomValue(form);
    if (room !== step.lab_hold_weeks || body.kind !== undefined) body.lab_hold_weeks = room;
    if (!sameSet(form.chamberIds, step.chamber_ids) || body.kind !== undefined) body.chamber_ids = [...form.chamberIds];
  }
  return body;
}

/** The dialog's error text: project-specific copy first, then the shared map. */
export function projectStepErrorMessage(err: unknown, fallback: string): string {
  if (err instanceof ApiError && err.code) {
    const own = PROJECT_STEP_ERROR_COPY[err.code];
    if (own) return own;
  }
  return apiErrorMessage(err, fallback);
}
