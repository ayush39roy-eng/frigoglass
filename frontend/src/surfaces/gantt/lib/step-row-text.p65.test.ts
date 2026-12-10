import { beforeEach, describe, expect, it } from 'vitest';

import { seedSession } from '@/test/session';

import { leaderSegmentsPhrase, NO_LEADER_WEEKS_TEXT, stepBarTitle } from './step-row-text';
import type { GanttStepRow } from '../api/types';

/* P65-T04 (ADR 0074, R65-8): the step hover text names the leader per segment. */

const fmt = (w: number) => `W${String(w)}`;

function step(overrides: Partial<GanttStepRow>): GanttStepRow {
  return {
    step_name: 'Detailed design',
    kind: 'design',
    skipped: false,
    passed: false,
    duration_weeks: null,
    gap_weeks: 0,
    lab_hold_weeks: null,
    room_start_week: null,
    room_end_week: null,
    span_fte: null,
    own_effort: false,
    effort_weeks: null,
    leader_segments: null,
    no_leader: false,
    ...overrides,
  } as GanttStepRow;
}

describe('leader segments in the Gantt step tooltip', () => {
  beforeEach(() => {
    seedSession({}); // plan year 2026: week 53 is W1 '27
  });

  it('lists every served segment: "Leader: A (W10–W14), B (W15–W18)"', () => {
    const s = step({
      leader_segments: [
        { engineer_id: 'a', engineer_name: 'Anna', from_week: 10, to_week: 14 },
        { engineer_id: 'b', engineer_name: 'Ben', from_week: 15, to_week: 18 },
      ],
    });
    expect(leaderSegmentsPhrase(s, fmt)).toBe('Leader: Anna (W10–W14), Ben (W15–W18)');
    expect(stepBarTitle(s, { startWeek: 10, endWeek: 18 }, null, fmt)).toContain('Leader: Anna (W10–W14), Ben (W15–W18)');
  });

  it('names a one-week segment once and uses the year format by default', () => {
    const s = step({
      leader_segments: [
        { engineer_id: 'a', engineer_name: 'Anna', from_week: 52, to_week: 52 },
        { engineer_id: 'b', engineer_name: 'Ben', from_week: 53, to_week: 54 },
      ],
    });
    expect(leaderSegmentsPhrase(s, fmt)).toBe('Leader: Anna (W52), Ben (W53–W54)');
    expect(leaderSegmentsPhrase(s)).toMatch(/^Leader: Anna \(W52( '26)?\), Ben \(W1 '27–W2 '27\)$/);
  });

  it('adds nothing when the step has no segments (one leader)', () => {
    expect(leaderSegmentsPhrase(step({ leader_segments: null }))).toBeNull();
    expect(leaderSegmentsPhrase(step({ leader_segments: [] }))).toBeNull();
    expect(stepBarTitle(step({}), { startWeek: 10, endWeek: 18 }, null, fmt)).not.toContain('Leader:');
  });

  it('says "No leader in some weeks" for a served no_leader row (R65-9), and nothing otherwise', () => {
    expect(NO_LEADER_WEEKS_TEXT).toBe('No leader in some weeks');
    expect(stepBarTitle(step({ no_leader: true }), { startWeek: 10, endWeek: 18 }, null, fmt)).toContain('No leader in some weeks');
    expect(stepBarTitle(step({}), { startWeek: 10, endWeek: 18 }, null, fmt)).not.toContain('No leader');
  });
});
