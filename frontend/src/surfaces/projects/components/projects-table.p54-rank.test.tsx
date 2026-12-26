import { describe, expect, it, vi } from 'vitest';
import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import { renderWithProviders } from '@/test/render';
import { PriorityMoveContext, type PriorityMoveApi } from '@/components/shared/priority-move/priority-move-context';
import type { ProjectFilterRow } from '@/surfaces/dashboard/api/types';
import { P13_ROW_DEFAULTS } from '@/surfaces/dashboard/test-fixtures';

import { compareBandRank, formatBandRank, nextRankSort, sortByBandRank } from '../lib/band-rank';
import { ProjectsTable } from './projects-table';

// Render every row (jsdom has no layout), as in ProjectsPage.test.tsx.
vi.mock('@tanstack/react-virtual', () => ({
  useVirtualizer: ({ count }: { count: number }) => ({
    getTotalSize: () => count * 60,
    getVirtualItems: () =>
      Array.from({ length: count }, (_, index) => ({ key: index, index, start: index * 60, size: 60 })),
    measureElement: () => undefined,
    measure: () => undefined,
    scrollToIndex: () => undefined,
  }),
}));

/**
 * P67 (ADR 0076): served continuous numbers. P1 has 32 ranked projects (all
 * hubs; 10 of them R&D-Greece), so P2's overall numbers start at 33 and its
 * R&D-Greece hub numbers at 11. Printed verbatim; the test supplies them.
 */
const OFFSET: Record<string, { all: number; hub: number; range: [number, number]; hubRange: [number, number] }> = {
  P1: { all: 0, hub: 0, range: [1, 32], hubRange: [1, 10] },
  P2: { all: 32, hub: 10, range: [33, 60], hubRange: [11, 14] },
};

function row(id: string, name: string, priority: ProjectFilterRow['priority'], bandRank: number | null): ProjectFilterRow {
  const o = priority !== null && bandRank !== null ? OFFSET[priority] : undefined;
  return {
    ...P13_ROW_DEFAULTS,
    project_id: id,
    project_name: name,
    hub: 'R&D-Greece',
    category: null,
    status: 'In Development',
    priority,
    is_vip: false,
    tracking_status: 'idle',
    band_rank: bandRank,
    band_size: bandRank === null ? null : 12,
    hub_rank: bandRank,
    hub_band_size: bandRank === null ? null : 12,
    overall_rank: o && bandRank !== null ? bandRank + o.all : null,
    overall_rank_first: o ? o.range[0] : null,
    overall_rank_last: o ? o.range[1] : null,
    hub_overall_rank: o && bandRank !== null ? bandRank + o.hub : null,
    hub_overall_rank_first: o ? o.hubRange[0] : null,
    hub_overall_rank_last: o ? o.hubRange[1] : null,
  } as ProjectFilterRow;
}

const ROWS = [row('a', 'Alpha', 'P2', 1), row('b', 'Bravo', 'P1', 3), row('c', 'Charlie', null, null), row('d', 'Delta', 'P1', 1)];

function host(): PriorityMoveApi {
  return { requestMove: vi.fn(), requestRankMove: vi.fn(), followPatch: vi.fn(), busy: false };
}

function renderTable(api: PriorityMoveApi | null, canEdit = true): void {
  renderWithProviders(
    <PriorityMoveContext.Provider value={api}>
      <ProjectsTable rows={ROWS} canEdit={canEdit} highlightId={null} />
    </PriorityMoveContext.Provider>,
  );
}

function names(): string[] {
  return screen.getAllByTestId('projects-row').map((r) => r.getAttribute('data-project-id') ?? '');
}

describe('P54 (ADR 0064 R2): register Rank column', () => {
  it('helpers: "P1 · 3", priority then rank, unranked last', () => {
    expect(formatBandRank('P1', 3)).toBe('P1 · 3');
    expect(formatBandRank(null, 3)).toBeNull();
    expect(formatBandRank('P1', null)).toBeNull();
    expect(compareBandRank({ priority: 'P1', band_rank: 9 }, { priority: 'P2', band_rank: 1 })).toBeLessThan(0);
    expect(sortByBandRank(ROWS, 'asc').map((r) => r.project_id)).toEqual(['d', 'b', 'a', 'c']);
    expect(sortByBandRank(ROWS, 'desc').map((r) => r.project_id)).toEqual(['a', 'b', 'd', 'c']);
    expect(sortByBandRank(ROWS, 'none')).toBe(ROWS);
    expect(nextRankSort('none')).toBe('asc');
    expect(nextRankSort('asc')).toBe('desc');
    expect(nextRankSort('desc')).toBe('none');
  });

  it('renders the continuous hub number + overall marker, "—" when unranked, read-only without the right', () => {
    renderTable(host(), false);
    const cells = screen.getAllByTestId('rank-cell').map((c) => c.textContent);
    // Alpha is P2's first: hub #11, overall 33 (P1's last is 32). Bravo / Delta are P1.
    expect(cells).toEqual(['R&D#1133', 'R&D#33', 'R&D#11']);
    const charlie = screen.getAllByTestId('projects-row').find((r) => r.getAttribute('data-project-id') === 'c');
    expect(within(charlie as HTMLElement).queryByTestId('rank-cell')).toBeNull();
    expect(screen.queryByTestId('board-rank-input')).not.toBeInTheDocument();
  });

  it('the Rank header sorts by priority then rank (asc, desc, off)', async () => {
    const user = userEvent.setup();
    renderTable(host());
    expect(names()).toEqual(['a', 'b', 'c', 'd']);
    const header = screen.getByRole('columnheader', { name: 'Rank' });
    expect(header).toHaveAttribute('aria-sort', 'none');
    await user.click(screen.getByTestId('sort-rank'));
    expect(names()).toEqual(['d', 'b', 'a', 'c']);
    expect(header).toHaveAttribute('aria-sort', 'ascending');
    await user.click(screen.getByTestId('sort-rank'));
    expect(names()).toEqual(['a', 'b', 'd', 'c']);
    await user.click(screen.getByTestId('sort-rank'));
    expect(names()).toEqual(['a', 'b', 'c', 'd']);
  });

  it('P67 boundary + hover: P2\'s first shows 33 overall after P1\'s 32; the tooltip carries both ranges', () => {
    renderTable(host(), false);
    const alpha = screen.getAllByTestId('projects-row').find((r) => r.getAttribute('data-project-id') === 'a') as HTMLElement;
    const value = within(alpha).getByTestId('rank-cell-value');
    expect(value).toHaveTextContent('#11');
    expect(value).toHaveAttribute(
      'title',
      '#11 in R&D-Greece · P2 · ranks 11–14\nGlobal: #33 in P2, all hubs · ranks 33–60',
    );
    expect(within(alpha).getByTestId('global-rank-marker')).toHaveTextContent('33');
  });

  it('typing a number opens the shared preview with { to_hub_overall_rank }; the range describes the input', async () => {
    const user = userEvent.setup();
    const api = host();
    renderTable(api);
    const input = screen.getByRole('textbox', { name: /Position of Alpha in R&D-Greece · P2/ });
    expect(input).toHaveAccessibleDescription('P2 ranks in R&D-Greece are 11–14');
    await user.clear(input);
    await user.type(input, '13{Enter}');
    expect(api.requestRankMove).toHaveBeenCalledTimes(1);
    expect(api.requestRankMove).toHaveBeenCalledWith(
      { projectId: 'a', projectName: 'Alpha', priority: 'P2', status: 'In Development' },
      { to_hub_overall_rank: 13 },
      expect.objectContaining({ position: 13, fromPosition: 11 }),
    );
  });

  it('no move host: read-only text, no input', () => {
    renderTable(null);
    expect(screen.queryByTestId('board-rank-input')).not.toBeInTheDocument();
    expect(screen.getAllByTestId('rank-cell')[1]).toHaveTextContent('#3');
  });
});
