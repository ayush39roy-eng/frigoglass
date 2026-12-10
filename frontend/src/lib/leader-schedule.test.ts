import { describe, expect, it } from 'vitest';

import {
  addLeaderRow,
  blankLeaderRow,
  LEADER_ROW_COPY,
  MAX_LEADER_ROWS,
  removeLeaderRow,
  toWriteRows,
  validateLeaderRows,
  type LeaderDraftRow,
} from './leader-schedule';

/* P65-T04 (ADR 0074, R65-2): the browser mirror of the PUT's 422 checks. */

function row(engineer_id: string, from: number | null, to: number | null, extra: Partial<LeaderDraftRow> = {}): LeaderDraftRow {
  return blankLeaderRow({ engineer_id, from_week: from, to_week: to, open: to === null, ...extra });
}

function codes(rows: LeaderDraftRow[], inactive: string[] = []) {
  const v = validateLeaderRows(rows, new Set(inactive));
  return Object.fromEntries(Object.entries(v.rows).map(([i, errs]) => [i, errs.map((e) => `${e.field}:${e.code}`)]));
}

describe('validateLeaderRows (R65-2 mirror)', () => {
  it('accepts a clean handover with an open last row and an empty list', () => {
    expect(validateLeaderRows([row('a', 10, 14), row('b', 15, null)]).ok).toBe(true);
    expect(validateLeaderRows([row('a', 10, 14), row('b', 20, 22)]).ok).toBe(true); // gap allowed
    expect(validateLeaderRows([row('a', 10, 14), row('a', 20, null)]).ok).toBe(true); // same engineer twice
    expect(validateLeaderRows([]).ok).toBe(true);
  });

  it('flags overlapping ranges (LEADER_RANGES_OVERLAP) on the later row', () => {
    expect(codes([row('a', 10, 15), row('b', 15, null)])).toEqual({ 1: ['from_week:LEADER_RANGES_OVERLAP'] });
  });

  it('judges order by From week, as the server sorts', () => {
    // Entered out of order: still no overlap, open row is last by weeks.
    expect(validateLeaderRows([row('b', 15, null), row('a', 10, 14)]).ok).toBe(true);
    // An open row that is not last by weeks (LEADER_OPEN_NOT_LAST).
    expect(codes([row('a', 10, null), row('b', 20, 25)])).toEqual({
      0: ['to_week:LEADER_OPEN_NOT_LAST'],
      1: ['from_week:LEADER_RANGES_OVERLAP'],
    });
  });

  it('flags bad ranges and % of time (LEADER_BAD_RANGE)', () => {
    expect(codes([row('a', null, 12, { open: false })])).toEqual({ 0: ['from_week:LEADER_BAD_RANGE'] });
    expect(codes([row('a', 12, 10)])).toEqual({ 0: ['to_week:LEADER_BAD_RANGE'] });
    expect(codes([row('a', 12, null, { open: false })])).toEqual({ 0: ['to_week:LEADER_BAD_RANGE'] });
    expect(codes([row('a', Number.NaN, 14)])).toEqual({ 0: ['from_week:LEADER_BAD_RANGE'] });
    for (const pct of [0, 101, 50.5, null, Number.NaN]) {
      expect(codes([row('a', 10, null, { time_pct: pct })])).toEqual({ 0: ['time_pct:LEADER_BAD_RANGE'] });
    }
    expect(validateLeaderRows([row('a', 10, 10, { time_pct: 1 })]).ok).toBe(true);
  });

  it('needs a leader, and an active one', () => {
    expect(codes([row('', 10, null)])).toEqual({ 0: ['engineer_id:LEADER_UNKNOWN'] });
    expect(codes([row('gone', 10, null)], ['gone'])).toEqual({ 0: ['engineer_id:LEADER_INACTIVE'] });
    expect(validateLeaderRows([row('', 10, null)]).rows[0]?.[0]?.message).toBe(LEADER_ROW_COPY.noLeader);
  });

  it('refuses more than 8 rows (LEADER_TOO_MANY)', () => {
    const rows = Array.from({ length: MAX_LEADER_ROWS + 1 }, (_, i) => row('a', i * 2 + 1, i * 2 + 1));
    const v = validateLeaderRows(rows);
    expect(v.ok).toBe(false);
    expect(v.general).toEqual([LEADER_ROW_COPY.tooMany]);
  });
});

describe('row editing helpers', () => {
  it('Add leader closes the previous open row and starts the week after a known end', () => {
    const one = [row('a', 10, null)];
    const two = addLeaderRow(one);
    expect(two).toHaveLength(2);
    expect(two[0]?.open).toBe(false);
    expect(two[1]).toMatchObject({ engineer_id: '', from_week: null, open: true, time_pct: 100 });
    const three = addLeaderRow([row('a', 10, 14), row('b', 15, 20)]);
    expect(three[2]?.from_week).toBe(21);
  });

  it('never adds past 8 rows; remove drops one row', () => {
    const full = Array.from({ length: MAX_LEADER_ROWS }, (_, i) => row('a', i + 1, i + 1));
    expect(addLeaderRow(full)).toHaveLength(MAX_LEADER_ROWS);
    expect(removeLeaderRow(full, 0)).toHaveLength(MAX_LEADER_ROWS - 1);
  });

  it('toWriteRows sends the list sorted by From week, open as to_week null', () => {
    expect(toWriteRows([row('b', 15, null, { time_pct: 50 }), row('a', 10, 14)])).toEqual([
      { engineer_id: 'a', from_week: 10, to_week: 14, time_pct: 100 },
      { engineer_id: 'b', from_week: 15, to_week: null, time_pct: 50 },
    ]);
  });
});
