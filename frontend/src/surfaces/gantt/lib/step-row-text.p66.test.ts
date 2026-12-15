import { describe, expect, it } from 'vitest';

import { leaderTeamPhrase, NO_LEADER_WEEKS_TEXT, stepBarTitle } from './step-row-text';
import type { GanttStepRow } from '../api/types';

/* P66-T04 (ADR 0075, R66-8): the step hover text lists the leader team. */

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
    leader_team: null,
    no_leader: false,
    ...overrides,
  } as GanttStepRow;
}

describe('leader team in the Gantt step tooltip', () => {
  it('lists the served team, main leader first: "Leaders: Anna (main), Ben, Chris"', () => {
    const s = step({
      leader_team: [
        { engineer_id: 'a', name: 'Anna' },
        { engineer_id: 'b', name: 'Ben' },
        { engineer_id: 'c', name: 'Chris' },
      ],
    });
    expect(leaderTeamPhrase(s)).toBe('Leaders: Anna (main), Ben, Chris');
    expect(stepBarTitle(s, { startWeek: 10, endWeek: 11 }, null, fmt)).toContain('Leaders: Anna (main), Ben, Chris');
  });

  it('a member with no resolvable name reads "Name unavailable"', () => {
    const s = step({ leader_team: [{ engineer_id: 'a', name: 'Anna' }, { engineer_id: 'b', name: null }] });
    expect(leaderTeamPhrase(s)).toBe('Leaders: Anna (main), Name unavailable');
  });

  it('adds nothing for a single leader (no team served)', () => {
    expect(leaderTeamPhrase(step({ leader_team: null }))).toBeNull();
    expect(leaderTeamPhrase(step({ leader_team: [] }))).toBeNull();
    expect(stepBarTitle(step({}), { startWeek: 10, endWeek: 18 }, null, fmt)).not.toContain('Leader');
  });

  it('says "No leader in some weeks" for a served no_leader row, and nothing otherwise', () => {
    expect(NO_LEADER_WEEKS_TEXT).toBe('No leader in some weeks');
    expect(stepBarTitle(step({ no_leader: true }), { startWeek: 10, endWeek: 18 }, null, fmt)).toContain('No leader in some weeks');
    expect(stepBarTitle(step({}), { startWeek: 10, endWeek: 18 }, null, fmt)).not.toContain('No leader');
  });
});
