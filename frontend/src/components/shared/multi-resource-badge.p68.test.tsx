import { describe, expect, it, vi } from 'vitest';
import { screen, within } from '@testing-library/react';

import { renderWithProviders } from '@/test/render';
import { seriousAxeViolations } from '@/test/axe';
import { MULTI_RESOURCE_COPY } from '@/lib/step-helpers';
import type { PriorityBoardCard } from '@/surfaces/priority-board/api';
import { BoardCard } from '@/surfaces/priority-board/components/board-card';
import { BoardListRow } from '@/surfaces/priority-board/components/board-list-row';
import type { ProjectFilterRow } from '@/surfaces/dashboard/api/types';
import { P13_ROW_DEFAULTS } from '@/surfaces/dashboard/test-fixtures';
import { ProjectsTable } from '@/surfaces/projects/components/projects-table';

import { MultiResourceBadge } from './multi-resource-badge';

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
 * P68-T05 (ADR 0077 R68-6): "Multi-resource" — tooltip "Scheduled first, like
 * VIP" — wherever the project shows: Priority board card and list row, the
 * Projects register. It reads the served `multi_resource` flag only.
 */

function card(multi: boolean | undefined): PriorityBoardCard {
  return {
    project_id: 'p1', name: 'Cooler Alpha', hub_id: 'h', hub: 'R&D-Greece', category: 'A',
    status: 'In Queue', external_code: null, score: null, band: 'P1', suggested_band: null, score_band: null,
    capacity_fill: false, capacity_fill_reason: null, hard_gated: false, is_vip: false, projected_end_week: null,
    within_year: null, health: null, tracking_status: 'live', band_rank: 1, hub_rank: 1, hub_band_size: null, overall_rank: 1, overall_rank_first: null, overall_rank_last: null, hub_overall_rank: 1, hub_overall_rank_first: null, hub_overall_rank_last: null, frozen: false,
    ...(multi === undefined ? {} : { multi_resource: multi }),
  };
}

const handlers = {
  draggable: false, lifted: false, instructionsId: 'i',
  onPointerDragStart: vi.fn(), onPointerDragEnd: vi.fn(), onHandleKeyDown: vi.fn(), onHandleBlur: vi.fn(),
};

function row(id: string, multi: boolean): ProjectFilterRow {
  return {
    ...P13_ROW_DEFAULTS,
    project_id: id, project_name: `Project ${id}`, hub: 'R&D-Greece', category: null, status: 'In Development',
    priority: 'P1', is_vip: false, tracking_status: 'idle', band_rank: null, band_size: null, hub_rank: null,
    hub_band_size: null, overall_rank: null, overall_rank_first: null, overall_rank_last: null,
    hub_overall_rank: null, hub_overall_rank_first: null, hub_overall_rank_last: null,
    multi_resource: multi,
  } as ProjectFilterRow;
}

describe('MultiResourceBadge (P68)', () => {
  it('label "Multi-resource", tooltip "Scheduled first, like VIP", also read out; compact hides the label visually', async () => {
    const { container, unmount } = renderWithProviders(<MultiResourceBadge />);
    const badge = screen.getByTestId('multi-resource-badge');
    expect(badge).toHaveTextContent('Multi-resource');
    expect(badge).toHaveTextContent('Scheduled first, like VIP');
    expect(badge).toHaveAttribute('title', 'Scheduled first, like VIP');
    expect(await seriousAxeViolations(container)).toEqual([]);
    unmount();
    renderWithProviders(<MultiResourceBadge compact countsTowardYear={false} />);
    const compact = screen.getByTestId('multi-resource-badge');
    expect(within(compact).getByText('Multi-resource')).toHaveClass('sr-only');
    expect(compact).toHaveAttribute('title', MULTI_RESOURCE_COPY.notCountingTitle);
  });

  it('Priority board card: shown for a served multi_resource card only', () => {
    const { unmount } = renderWithProviders(
      <BoardCard item={{ card: card(true), servedPriority: 'P1', pending: false }} {...handlers} />,
    );
    expect(screen.getByTestId('multi-resource-badge')).toHaveAttribute('title', MULTI_RESOURCE_COPY.title);
    unmount();
    const r = renderWithProviders(<BoardCard item={{ card: card(false), servedPriority: 'P1', pending: false }} {...handlers} />);
    expect(screen.queryByTestId('multi-resource-badge')).toBeNull();
    r.unmount();
    renderWithProviders(<BoardCard item={{ card: card(undefined), servedPriority: 'P1', pending: false }} {...handlers} />);
    expect(screen.queryByTestId('multi-resource-badge')).toBeNull();
  });

  it('Priority board list row: compact badge for a served multi_resource card', () => {
    renderWithProviders(
      <ul>
        <BoardListRow item={{ card: card(true), servedPriority: 'P1', pending: false }} position={1} {...handlers} />
      </ul>,
    );
    const badge = screen.getByTestId('multi-resource-badge');
    expect(within(badge).getByText('Multi-resource')).toHaveClass('sr-only');
  });

  it('Projects register: on the multi_resource row only', () => {
    renderWithProviders(<ProjectsTable rows={[row('a', true), row('b', false)]} canEdit={false} highlightId={null} />);
    const badges = screen.getAllByTestId('multi-resource-badge');
    expect(badges).toHaveLength(1);
    expect(badges[0]!.closest('[role="row"], tr')).toHaveTextContent('Project a');
  });
});
