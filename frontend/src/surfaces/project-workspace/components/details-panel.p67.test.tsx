import { describe, expect, it, vi } from 'vitest';
import { screen } from '@testing-library/react';

import { renderWithProviders } from '@/test/render';

vi.mock('@/lib/api/reference', async () => {
  const actual = await vi.importActual<typeof import('@/lib/api/reference')>('@/lib/api/reference');
  return { ...actual, useHubs: () => ({ data: [] }) };
});

import { workspaceFixture } from '../test-fixtures';
import { DetailsPanel } from './details-panel';

/**
 * P67 (ADR 0076): the Workspace "Rank" field prints the served continuous hub
 * number, the overall number on hover and as the globe marker. Nothing derived.
 */
function data(over: Partial<ReturnType<typeof workspaceFixture>['project']> = {}) {
  const base = workspaceFixture();
  return { ...base, project: { ...base.project, ...over } };
}

describe('Workspace Details — P67 continuous rank', () => {
  it('P2 first after P1 last 32: hub #11, overall 33 on hover and as the marker', () => {
    renderWithProviders(
      <DetailsPanel
        data={data({
          priority: 'P2',
          hub: 'PD-India',
          band_rank: 1,
          hub_rank: 1,
          overall_rank: 33,
          overall_rank_first: 33,
          overall_rank_last: 60,
          hub_overall_rank: 11,
          hub_overall_rank_first: 11,
          hub_overall_rank_last: 14,
        })}
        canEditDetails={false}
        canEditScores={false}
        financialsVisible={false}
      />,
    );
    const rank = screen.getByTestId('details-hub-rank');
    expect(rank).toHaveTextContent('#11 in PD-India · P2');
    expect(rank).toHaveAttribute('title', '#11 in PD-India · P2 · ranks 11–14\nGlobal: #33 in P2, all hubs · ranks 33–60');
    expect(screen.getByTestId('global-rank-marker')).toHaveTextContent('33');
  });

  it('unranked (R67-5): "—"', () => {
    renderWithProviders(
      <DetailsPanel data={data({ priority: 'P2' })} canEditDetails={false} canEditScores={false} financialsVisible={false} />,
    );
    expect(screen.queryByTestId('details-hub-rank')).toBeNull();
  });
});
