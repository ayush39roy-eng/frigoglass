import { ApiError } from './client';
import { EditConflictDismissedError } from './edit-conflict';

/**
 * Readable text for the machine-readable `code` on the P9 error envelope
 * (`{"detail", "code"?}` — backend `api/errors.py`). Surfaces branch on the
 * code, never on `detail` wording. Unknown codes fall back to the server's
 * `detail` (flattened when it is a FastAPI field-error list), then to the
 * caller's fallback.
 */
/** 429 copy without a usable `Retry-After` (also used for a 429 with no known code). */
export const RATE_LIMITED_MESSAGE = "You're commenting too fast. Try again in a minute.";

/** 429 copy (P9-R02): "Try again in N s", N from the `Retry-After` header. */
export function rateLimitedMessage(retryAfterSeconds: number | undefined): string {
  return retryAfterSeconds === undefined
    ? RATE_LIMITED_MESSAGE
    : `You're commenting too fast. Try again in ${String(Math.max(1, retryAfterSeconds))} s.`;
}

/** 429 copy for the weekly check-in (P12-R04, qa-inspector P12 gate item E):
 *  `POST /check-ins` is rate-limited too, and the comment copy above was
 *  wrong there. Same `Retry-After` rule as `rateLimitedMessage`. */
export const CHECK_IN_RATE_LIMITED_MESSAGE = 'Too many check-ins in a row — wait a few seconds and submit again.';

export function checkInRateLimitedMessage(retryAfterSeconds: number | undefined): string {
  return retryAfterSeconds === undefined
    ? CHECK_IN_RATE_LIMITED_MESSAGE
    : `Too many check-ins in a row — wait ${String(Math.max(1, retryAfterSeconds))} s and submit again.`;
}

/** P36-R03: code + copy for 503 `BAND_RANK_BUSY` (API_CONTRACT_P36 §5 wording). */
export const BAND_RANK_BUSY = 'BAND_RANK_BUSY';
export const BAND_RANK_BUSY_MESSAGE = 'Another priority change is being saved. Please try again in a moment.';

export function isBandRankBusy(err: unknown): boolean {
  return err instanceof ApiError && err.code === BAND_RANK_BUSY;
}

export const API_ERROR_MESSAGES: Record<string, string> = {
  // Project code is unique across the portfolio (`projects.external_code`).
  DUPLICATE_EXTERNAL_CODE: 'Another project already uses this project code.',
  // Session / users (ADR 0010)
  LAST_SUPER_ADMIN: 'This change would leave no active Super Admin. Promote another user to Super Admin first.',
  ADMIN_ACCOUNT_REQUIRES_SUPER_ADMIN: 'Only a Super Admin can change an Admin or Super Admin account or grant those roles.',
  // P46 (ADR 0058 D1): a destructive action reserved to Super Admin. Re-exported as
  // `SUPER_ADMIN_ONLY_MESSAGE` by `lib/auth/super-admin.ts`.
  SUPER_ADMIN_ONLY: 'Only a Super Admin can do this. Ask a Super Admin to make this change.',
  // Manager delegation (ADR 0012, P10-T02 `PATCH /users/{id}`'s `manager_id`)
  MANAGER_SELF_CYCLE: 'A user cannot be their own manager.',
  UNKNOWN_MANAGER: "That manager account could not be found. Refresh the page and try again.",
  MANAGER_CYCLE: 'This manager assignment would create a reporting-line cycle — the chosen manager already reports up to this user.',
  // P10-F01 remediation: an Engineer-only account may not be given
  // unrestricted "all hubs" scope (it silently disabled that role's
  // own-assignment row-scoping) — reachable from this form whenever the
  // Roles selection is Engineer-only and "All hubs" is checked.
  ENGINEER_HUB_SCOPE_ALL_NOT_ALLOWED: 'An Engineer-only account cannot have "All hubs" scope. Either add another role or limit this user to specific hubs.',
  // Project access grants (ADR 0012, P10-T02/T03)
  ACTIVE_GRANT_EXISTS: 'This user already has an active grant on this project. Revoke it first, then grant the new role.',
  // Workflow settings (ADRs 0007 / 0009)
  CYCLE: 'These predecessors form a cycle — a step would have to finish before itself.',
  SELF_REFERENCE: 'A step cannot depend on itself.',
  BAD_PREDECESSOR: 'A predecessor is not a step of this workflow.',
  EMPTY_PREDECESSORS: 'Every step except the first must start after at least one other step.',
  BAD_STEP_SET: 'The save must list every step of this workflow. Reload and try again.',
  // P64 (ADR 0073): Super Admin adds a step (`POST /workflow-settings/steps/{workflow_id}`).
  STEP_LIMIT: 'This workflow already has 26 steps (A to Z), so no more steps can be added.',
  DUPLICATE_STEP_NAME: 'This workflow already has a step with that name. Choose a different name.',
  BAD_CODE: 'The step code must start with a capital letter and use only capital letters, digits and underscores (up to 30 characters).',
  UNKNOWN_CATEGORY: 'One of the categories is not part of this workflow. Reload the page and try again.',
  BAD_WEEKS: 'Weeks must be whole numbers from 0 to 104 for every category.',
  LAB_HOLD_NOT_LAB: 'Room weeks can only be set on a lab step.',
  LAB_HOLD_RANGE: 'Room weeks must be between 0 and the step’s weeks for that category, or Full.',
  KIND_IN_USE: 'This step is still listed as an allowed stage on a chamber. Remove it from those chambers (Capacity Planning) before changing its kind away from Lab.',
  WORKFLOW_CHANGE_WITH_PROGRESS: 'Projects already have progress recorded on this workflow, so this change is refused. Clear or finish that progress first, or leave the step as it is.',
  BAD_CALENDAR: 'The leave and holiday days add up to the whole year. Reduce them so at least some working weeks remain.',
  // P65 (ADR 0074, R65-1 / R65-2): the leader schedule (`PUT /projects/{id}/leaders`)
  // and the single-leader edit on a project that has one.
  LEADER_SCHEDULE_SET:
    'This project has a leader schedule, so its leader is set there. A Super Admin changes it in the Leaders section of the project page.',
  LEADER_RANGES_OVERLAP: 'The leaders’ weeks overlap. Each leader must end before the next one starts.',
  LEADER_OPEN_NOT_LAST: 'Only the last leader (by weeks) can be open-ended.',
  LEADER_BAD_RANGE:
    'Each leader needs a From week, a To week on or after it (or Open on the last leader), and a % of time from 1 to 100.',
  LEADER_INACTIVE: 'One of the leaders is inactive. Choose an active engineer.',
  LEADER_UNKNOWN: 'One of the leaders could not be found. Reload the page and choose again.',
  LEADER_TOO_MANY: 'A project can have at most 8 leaders.',
  // Projects (P9 §6)
  CATEGORY_WORKFLOW_MISMATCH: "That category does not belong to this hub's workflow (OEM hubs use A-OEM / B-OEM / C-OEM).",
  // Workspace (P9 §7)
  STAGE_INCONSISTENT: 'These progress values contradict each other.',
  STAGE_SKIPPED: 'This stage is skipped for the project and has no progress of its own.',
  RUN_IN_PROGRESS: 'A recalculation is already running. Wait for it to finish, then try again.',
  // Priority move (ADR 0015 §2, P11 contract §1/§2): hard gates pin P1.
  HARD_GATE_FORCES_P1: 'This project has a hard gate (regulatory / certification / safety), so it must stay P1.',
  // Run-to-run changes (P11 contract §3).
  RUN_NOT_COMPLETED: 'That schedule run has not finished yet, so its changes are not available.',
  // Priority move preview / confirm (P14, ADR 0026).
  PREVIEW_STALE: 'The plan changed since this preview was calculated, so nothing was applied. Review the refreshed preview.',
  PREVIEW_TIMEOUT: 'The preview took too long to calculate. Nothing was changed — try again in a moment.',
  // Workspace Recalculate (P14): no solver worker/broker reachable; nothing was started.
  SOLVER_UNAVAILABLE: 'The scheduler is unavailable right now, so the recalculation was not started. Try again in a moment.',
  // VIP board (P14, ADR 0027 §5).
  VIP_PROJECT_AREA_MISMATCH: "A linked project must be in your scope and in one of this area's hubs.",
  FILE_TOO_LARGE: 'Files are limited to 50 MB.',
  UNSUPPORTED_FILE_TYPE: "That file type isn't allowed, or its contents don't match its extension.",
  NOT_AUTHOR: 'Only the author can edit this comment.',
  EDIT_LOCKED: 'The 15-minute edit window has closed — this comment is now locked.',
  // P9-R02 / DOMAIN_RULES remediation ruling 3: stage PATCH on a frozen project.
  PROJECT_FROZEN: 'This project is frozen. Unfreeze on the Gantt to record stage progress.',
  // P9-R02 / security S-02: comment creation is rate-limited per user (429).
  RATE_LIMITED: RATE_LIMITED_MESSAGE, // Retry-After-aware copy: rateLimitedMessage()
  // P36-R03: 503 + Retry-After 5 while another priority / rank write holds the
  // band-rank lock (API_CONTRACT_P36 §5). Nothing was written; the user retries.
  BAND_RANK_BUSY: BAND_RANK_BUSY_MESSAGE,
};



/** Flatten a `detail` that the client stored as JSON text (a FastAPI
 *  `[{loc, msg, type}]` list) into "field: message; …". */
export function flattenDetail(detail: string | undefined): string | undefined {
  if (!detail?.startsWith('[')) return detail;
  try {
    const items = JSON.parse(detail) as { loc?: unknown[]; msg?: string }[];
    return items
      .map((i) => {
        const field = Array.isArray(i.loc) ? i.loc.filter((p) => p !== 'body').join('.') : '';
        return field ? `${field}: ${i.msg ?? ''}` : (i.msg ?? '');
      })
      .join('; ');
  } catch {
    return detail;
  }
}

export function apiErrorMessage(err: unknown, fallback: string): string {
  // P47 (ADR 0059): a conflict dialog closed without a choice; nothing saved.
  if (err instanceof EditConflictDismissedError) return err.message;
  if (!(err instanceof ApiError)) return fallback;
  // 429 first: its copy depends on Retry-After, not just on the code.
  if (err.status === 429) return rateLimitedMessage(err.retryAfterSeconds);
  const known = err.code ? API_ERROR_MESSAGES[err.code] : undefined;
  const detail = flattenDetail(err.detail);
  if (known) {
    // Field-level detail adds information for the two multi-field codes.
    return (err.code === 'STAGE_INCONSISTENT' || err.code === 'BAD_CALENDAR') && detail ? `${known} ${detail}` : known;
  }
  if (err.isForbidden) return 'Your role cannot make this change.';
  return detail ?? fallback;
}
