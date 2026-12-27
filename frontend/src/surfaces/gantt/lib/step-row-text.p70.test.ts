import { describe, expect, it } from 'vitest';

import type { GanttStepRow } from '../api/types';
import { attachmentsPhrase, stepBarTitle } from './step-row-text';

/** P70 (ADR 0079 §10): the Gantt step's hover text says "N files, M links" when served. */
describe('attachmentsPhrase (P70)', () => {
  it('names files and links, singular and plural; null when none or not served', () => {
    expect(attachmentsPhrase({ file_count: 2, link_count: 1 })).toBe('2 files, 1 link');
    expect(attachmentsPhrase({ file_count: 1, link_count: 0 })).toBe('1 file, 0 links');
    expect(attachmentsPhrase({ file_count: 0, link_count: 0 })).toBeNull();
    expect(attachmentsPhrase({})).toBeNull();
  });

  it('is part of the step bar title', () => {
    const s = {
      step_name: 'Design Detailing', kind: 'design', skipped: false, passed: false, gap_weeks: 0, duration_weeks: null,
      room_start_week: null, room_end_week: null, lab_hold_weeks: null, no_leader: false, file_count: 3, link_count: 2,
    } as unknown as GanttStepRow;
    expect(stepBarTitle(s, null, null)).toBe('Design Detailing · 3 files, 2 links');
  });
});
