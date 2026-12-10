import type { EditConflict } from '@/lib/api/edit-conflict';
import type { ProjectLeaderRow } from '@/lib/api/project-leaders';
import { formatWeek } from '@/lib/format';

/** P65 (ADR 0074): the Leaders section's words. */
export const LEADERS_COPY = {
  title: 'Leaders',
  help: "Leaders hand over by week. Each leader works full time on this project's design steps during their weeks; a leader on two projects at once does their steps one after the other. % of time is recorded but doesn't change the plan yet.",
  saved: 'Leaders saved, press Recalculate to update the plan.',
  addSchedule: 'Add a leader schedule',
  edit: 'Edit leaders',
  addRow: 'Add leader',
  save: 'Save leaders',
  cancel: 'Cancel',
  open: 'Open',
  noLeader: 'No leader',
  loadFailed: 'The leader schedule could not be loaded.',
  fixErrors: 'Fix the highlighted fields, then save again.',
  saveFailed: 'The leaders could not be saved. Nothing was changed. Please try again.',
  dismissed: 'Nothing was saved: someone else changed the leaders while you were editing. Save again to choose whose list to keep.',
  theirs: 'Their saved leader schedule was kept; it is shown now.',
  readOnly: 'Only a Super Admin can change the leaders.',
  emptyList: 'No leaders: the project goes back to one leader when saved.',
} as const;

/** The conflict dialog's text for a leader-schedule value (a served row list,
 *  or the opaque version). Display only. */
export function leaderConflictValue(conflict: EditConflict, value: unknown): string | null {
  if (!['leaders', 'leader_schedule', 'rows', 'version', 'base_version'].includes(conflict.field)) return null;
  if (!Array.isArray(value)) return conflict.field.endsWith('version') ? 'another saved list' : null;
  if (value.length === 0) return 'one leader (no schedule)';
  return value
    .map((v) => {
      const r = (v ?? {}) as Partial<ProjectLeaderRow>;
      const name = typeof r.engineer_name === 'string' ? r.engineer_name : 'Leader';
      const from = typeof r.from_week === 'number' ? formatWeek(r.from_week) : '?';
      const to = typeof r.to_week === 'number' ? formatWeek(r.to_week) : LEADERS_COPY.open;
      return `${name} (${from}–${to})`;
    })
    .join(', ');
}

export function versionFrom(conflicts: readonly EditConflict[]): string | null {
  for (const c of conflicts) {
    if ((c.field === 'version' || c.field === 'base_version') && typeof c.current_value === 'string') return c.current_value;
  }
  return null;
}

