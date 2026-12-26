import { describe, expect, it } from 'vitest';

import { placementBody, placementTargetRank } from './priority-move';

/** P67 (ADR 0076 R67-6): the continuous-number targets go on the wire alone. */
describe('band-rank placement bodies (P67)', () => {
  it('to_overall_rank and to_hub_overall_rank carry only their own key', () => {
    expect(placementBody({ to_overall_rank: 33 })).toEqual({ to_overall_rank: 33 });
    expect(placementBody({ to_hub_overall_rank: 11 })).toEqual({ to_hub_overall_rank: 11 });
    expect(placementTargetRank({ to_overall_rank: 33 })).toBe(33);
    expect(placementTargetRank({ to_hub_overall_rank: 11 })).toBe(11);
  });

  it('the earlier forms are unchanged (drag stays relative)', () => {
    expect(placementBody({ to_rank: 2 })).toEqual({ to_rank: 2 });
    expect(placementBody({ hub_rank: 2 })).toEqual({ hub_rank: 2 });
    expect(placementBody({ before_project_id: 'a', after_project_id: null })).toEqual({ before_project_id: 'a', after_project_id: null });
    expect(placementTargetRank({ before_project_id: 'a', after_project_id: null })).toBeNull();
  });
});
