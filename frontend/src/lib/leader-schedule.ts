/**
 * P65 (ADR 0074, R65-2): the leader-schedule editor's draft rows and the
 * browser-side mirror of the server's 422 checks. The mirror only gives early,
 * field-level messages; the server's `PUT /projects/{id}/leaders` is the
 * authority and its codes are mapped in `lib/api/error-messages.ts`.
 */

import type { ProjectLeaderRow, ProjectLeaderWriteRow } from '@/lib/api/project-leaders';

/** R65-2: at most 8 rows (422 `LEADER_TOO_MANY`). */
export const MAX_LEADER_ROWS = 8;
export const DEFAULT_TIME_PCT = 100;

export interface LeaderDraftRow {
  /** Stable React key only. */
  key: string;
  /** '' = none chosen yet. */
  engineer_id: string;
  /** Absolute week; null = blank, NaN = not a week (the week input's signal). */
  from_week: number | null;
  to_week: number | null;
  /** Open-ended (`to_week` null on the wire); offered on the last row only. */
  open: boolean;
  /** Whole percent 1..100; null = blank, NaN = not a number. */
  time_pct: number | null;
}

export type LeaderRowField = 'engineer_id' | 'from_week' | 'to_week' | 'time_pct';

export interface LeaderRowError {
  field: LeaderRowField;
  /** The server code this check mirrors. */
  code:
    | 'LEADER_UNKNOWN'
    | 'LEADER_INACTIVE'
    | 'LEADER_BAD_RANGE'
    | 'LEADER_RANGES_OVERLAP'
    | 'LEADER_OPEN_NOT_LAST';
  message: string;
}

export interface LeaderValidation {
  /** By draft row index (display order). */
  rows: Record<number, LeaderRowError[]>;
  /** Errors of the list as a whole (too many rows). */
  general: string[];
  ok: boolean;
}

export const LEADER_ROW_COPY = {
  noLeader: 'Choose a leader.',
  inactive: 'This engineer is inactive. Choose an active leader.',
  noFrom: 'Enter the From week.',
  noTo: 'Enter the To week, or set Open on the last leader.',
  toBeforeFrom: 'The To week is before the From week.',
  pct: '% of time must be a whole number from 1 to 100.',
  overlap: 'These weeks overlap the previous leader’s weeks. Each leader must end before the next one starts.',
  openNotLast: 'Only the last leader (by weeks) can be open-ended.',
  tooMany: `A project can have at most ${String(MAX_LEADER_ROWS)} leaders.`,
} as const;

let seq = 0;
function nextKey(): string {
  seq += 1;
  return `leader-row-${String(seq)}`;
}

/** Draft rows from the served schedule. */
export function draftFromServed(rows: readonly ProjectLeaderRow[]): LeaderDraftRow[] {
  return rows.map((r) => ({
    key: nextKey(),
    engineer_id: r.engineer_id,
    from_week: r.from_week,
    to_week: r.to_week,
    open: r.to_week === null,
    time_pct: r.time_pct,
  }));
}

/** A new blank row (100 %), open-ended. */
export function blankLeaderRow(init: Partial<Omit<LeaderDraftRow, 'key'>> = {}): LeaderDraftRow {
  return { key: nextKey(), engineer_id: '', from_week: null, to_week: null, open: true, time_pct: DEFAULT_TIME_PCT, ...init };
}

/**
 * "Add leader": the previous last row stops being open (only the last row may
 * be), and the new row starts the week after the previous one ends when that
 * is known. Nothing is added past {@link MAX_LEADER_ROWS}.
 */
export function addLeaderRow(rows: readonly LeaderDraftRow[]): LeaderDraftRow[] {
  if (rows.length >= MAX_LEADER_ROWS) return [...rows];
  const prev = rows[rows.length - 1];
  const out = rows.map((r, i) => (i === rows.length - 1 && r.open ? { ...r, open: false } : r));
  const start = prev && isWeek(prev.to_week) && !prev.open ? prev.to_week + 1 : null;
  out.push(blankLeaderRow({ from_week: start }));
  return out;
}

/** Removes a row; the new last row keeps its own Open state. */
export function removeLeaderRow(rows: readonly LeaderDraftRow[], index: number): LeaderDraftRow[] {
  return rows.filter((_, i) => i !== index);
}

function isWeek(v: number | null): v is number {
  return v !== null && Number.isInteger(v) && v >= 1;
}

function isPct(v: number | null): v is number {
  return v !== null && Number.isInteger(v) && v >= 1 && v <= 100;
}

/**
 * Mirrors R65-2. `inactiveIds`: engineers the server reported inactive (the
 * served rows' `engineer_active`); the picker offers active engineers only.
 */
export function validateLeaderRows(
  rows: readonly LeaderDraftRow[],
  inactiveIds: ReadonlySet<string> = new Set(),
): LeaderValidation {
  const out: Record<number, LeaderRowError[]> = {};
  const general: string[] = [];
  const push = (i: number, e: LeaderRowError) => {
    (out[i] ??= []).push(e);
  };
  if (rows.length > MAX_LEADER_ROWS) general.push(LEADER_ROW_COPY.tooMany);

  rows.forEach((r, i) => {
    if (r.engineer_id === '') push(i, { field: 'engineer_id', code: 'LEADER_UNKNOWN', message: LEADER_ROW_COPY.noLeader });
    else if (inactiveIds.has(r.engineer_id))
      push(i, { field: 'engineer_id', code: 'LEADER_INACTIVE', message: LEADER_ROW_COPY.inactive });
    if (!isWeek(r.from_week)) push(i, { field: 'from_week', code: 'LEADER_BAD_RANGE', message: LEADER_ROW_COPY.noFrom });
    if (!r.open) {
      if (!isWeek(r.to_week)) push(i, { field: 'to_week', code: 'LEADER_BAD_RANGE', message: LEADER_ROW_COPY.noTo });
      else if (isWeek(r.from_week) && r.to_week < r.from_week)
        push(i, { field: 'to_week', code: 'LEADER_BAD_RANGE', message: LEADER_ROW_COPY.toBeforeFrom });
    }
    if (!isPct(r.time_pct)) push(i, { field: 'time_pct', code: 'LEADER_BAD_RANGE', message: LEADER_ROW_COPY.pct });
  });

  // Order and overlap are judged by From week, as the server sorts (R65-2),
  // over rows whose weeks are readable.
  const order = rows
    .map((r, i) => ({ r, i }))
    .filter(({ r }) => isWeek(r.from_week) && (r.open || isWeek(r.to_week)))
    .sort((a, b) => (a.r.from_week ?? 0) - (b.r.from_week ?? 0) || a.i - b.i);
  order.forEach(({ r, i }, k) => {
    if (r.open && k < order.length - 1) {
      push(i, { field: 'to_week', code: 'LEADER_OPEN_NOT_LAST', message: LEADER_ROW_COPY.openNotLast });
    }
    const prev = order[k - 1];
    if (!prev) return;
    const prevEnd = prev.r.open ? Number.POSITIVE_INFINITY : (prev.r.to_week ?? 0);
    if ((r.from_week ?? 0) <= prevEnd) {
      push(i, { field: 'from_week', code: 'LEADER_RANGES_OVERLAP', message: LEADER_ROW_COPY.overlap });
    }
  });

  return { rows: out, general, ok: general.length === 0 && Object.keys(out).length === 0 };
}

/** The PUT body's rows, sorted by From week (call after a clean validation). */
export function toWriteRows(rows: readonly LeaderDraftRow[]): ProjectLeaderWriteRow[] {
  return rows
    .map((r) => ({
      engineer_id: r.engineer_id,
      from_week: r.from_week ?? 0,
      to_week: r.open ? null : r.to_week,
      time_pct: r.time_pct ?? DEFAULT_TIME_PCT,
    }))
    .sort((a, b) => a.from_week - b.from_week);
}
