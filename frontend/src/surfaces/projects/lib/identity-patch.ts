/**
 * Register popup (owner 2026-11-17): the identity part of the one Save. Of
 * the registration form's body, only the fields that changed are sent through
 * `PATCH /projects/{id}` (a key present is an explicit set server-side). The
 * register fields the popup saves in the `POST /projects/register-edits`
 * batch are never in it, so one Save is one recalculation for them.
 *
 * Commercially sensitive values (customer, TCOGS, selling price, gross
 * margin) may be in the body: nothing here logs or prints them.
 */

import { withServedEditFields } from '@/lib/step-helpers';
import type { ProjectCreateRequest, ProjectRead, ProjectUpdateRequest } from '@/surfaces/registration/api/types';

/** Saved in the register batch by the popup, never in its PATCH. P66 (ADR
 *  0075): the leader team (`leader_engineer_ids`) is not one of them: the form
 *  sends it, and it goes through the PATCH like the other detail fields. */
export const REGISTER_BATCH_KEYS = [
  'hub_id',
  'leader_engineer_id',
  'actual_start_week',
  'certification_testing_required',
  'design_effort_weeks',
  'lab_effort_weeks',
] as const;

const SKIP = new Set<string>(REGISTER_BATCH_KEYS);

function same(a: unknown, b: unknown): boolean {
  if (Array.isArray(a) || Array.isArray(b)) {
    // P68: a list of objects (step helpers) compares by value, in order (both
    // sides are in the served order).
    return (
      Array.isArray(a) &&
      Array.isArray(b) &&
      a.length === b.length &&
      a.every((v, i) => (typeof v === 'object' && v !== null ? JSON.stringify(v) === JSON.stringify(b[i]) : v === b[i]))
    );
  }
  // A textarea turns CRLF into LF; empty and unset are the same "unset".
  const norm = (v: unknown): unknown => {
    if (typeof v === 'string') {
      const t = v.replace(/\r\n/g, '\n');
      return t === '' ? null : t;
    }
    return v ?? null;
  };
  return norm(a) === norm(b);
}

export function identityChanges(
  body: Partial<ProjectCreateRequest>,
  project: ProjectRead,
  /** P47: the workspace Details form PATCHes every field it changed, the
   *  register ones included (`false`). */
  skipRegisterKeys = true,
): ProjectUpdateRequest {
  const out: Record<string, unknown> = {};
  // P66 / P68: the served team as `leader_engineer_ids` and the served helpers
  // as `step_helpers` (write shape), so an unchanged list is not sent.
  const served = withServedEditFields(project) as unknown as Record<string, unknown>;
  for (const [key, value] of Object.entries(body)) {
    if ((skipRegisterKeys && SKIP.has(key)) || value === undefined) continue;
    if (!same(value, served[key])) out[key] = value;
  }
  return out as ProjectUpdateRequest;
}
