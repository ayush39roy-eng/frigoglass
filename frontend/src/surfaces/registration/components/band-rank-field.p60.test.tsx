import { describe, expect, it, vi } from 'vitest';
import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import { renderWithProviders } from '@/test/render';
import { seriousAxeViolations } from '@/test/axe';
import type { PriorityMoveApi } from '@/components/shared/priority-move/priority-move-context';
import { globalRankText, hubRankText, rankRangeHint, rankTooltip, type RankFacts } from '@/lib/hub-rank';

import { BandRankField, type ServedRanks } from './band-rank-field';

function host(): PriorityMoveApi {
  return { requestMove: vi.fn(), requestRankMove: vi.fn(), followPatch: vi.fn(), busy: false };
}

/**
 * P67 (ADR 0076): served continuous numbers. P1 has 32 ranked projects (all
 * hubs), so this P2 project's band runs 33–60 and it is P2's first (33).
 * PD-India has 10 ranked P1 projects, so its P2 hub numbers run 11–14.
 */
const ranks: ServedRanks = {
  overall_rank: 33,
  overall_rank_first: 33,
  overall_rank_last: 60,
  hub_overall_rank: 12,
  hub_overall_rank_first: 11,
  hub_overall_rank_last: 14,
};
const facts: RankFacts = { priority: 'P2', hub: 'PD-India', ...ranks };

describe('P60 (ADR 0068) + P67 (ADR 0076) continuous rank display + edit', () => {
  it('tooltip: hub number with its range, plus the overall number only without a hub filter', () => {
    expect(rankTooltip(facts, false)).toBe('#12 in PD-India · P2 · ranks 11–14\nGlobal: #33 in P2, all hubs · ranks 33–60');
    expect(rankTooltip(facts, true)).toBe('#12 in PD-India · P2 · ranks 11–14');
  });

  it('boundary: P1 last is 32, P2 first is 33 — both printed verbatim from the served fields', () => {
    const p1Last: RankFacts = {
      priority: 'P1',
      hub: 'PD-India',
      overall_rank: 32,
      overall_rank_first: 1,
      overall_rank_last: 32,
      hub_overall_rank: 10,
      hub_overall_rank_first: 1,
      hub_overall_rank_last: 10,
    };
    expect(globalRankText(p1Last)).toBe('Global: #32 in P1, all hubs · ranks 1–32');
    expect(globalRankText(facts)).toBe('Global: #33 in P2, all hubs · ranks 33–60');
    expect(hubRankText(p1Last)).toBe('#10 in PD-India · P1 · ranks 1–10');
    expect(hubRankText(facts)).toBe('#12 in PD-India · P2 · ranks 11–14');
  });

  it('range hint: "P2 ranks are 33–60" (all hubs) and the hub range; null without a served range', () => {
    expect(rankRangeHint(facts, 'global')).toBe('P2 ranks are 33–60');
    expect(rankRangeHint(facts, 'hub')).toBe('P2 ranks in PD-India are 11–14');
    expect(rankRangeHint({ ...facts, hub: null }, 'hub')).toBe('P2 ranks in this hub are 11–14');
    expect(rankRangeHint({ priority: 'P2', hub: 'PD-India', overall_rank: null }, 'global')).toBeNull();
    // Unranked (R67-5): no number, no tooltip.
    expect(rankTooltip({ priority: 'P2', hub: 'PD-India', hub_overall_rank: null }, false)).toBeNull();
  });

  function field(hubFiltered: boolean, api: PriorityMoveApi = host()) {
    return renderWithProviders(
      <BandRankField
        mode="edit"
        savedPriority="P2"
        chosenPriority="P2"
        projectId="p9"
        projectName="Old cooler"
        status="In Development"
        ranks={ranks}
        hub="PD-India"
        hubFiltered={hubFiltered}
        host={api}
        canMove
      />,
    );
  }

  it('shows the continuous hub number, the overall number on hover and the globe marker (no hub filter)', () => {
    field(false);
    expect(screen.getByTestId('board-rank-input')).toHaveValue('12');
    expect(screen.getByTestId('reg-band-rank')).toHaveAttribute('title', expect.stringContaining('Global: #33 in P2, all hubs · ranks 33–60'));
    expect(screen.getByTestId('global-rank-marker')).toHaveTextContent('33');
    // No per-band "of n" any more: the range hint replaces it.
    expect(screen.getByTestId('reg-band-rank')).not.toHaveTextContent(/of \d/);
  });

  it('shows the served hub range as a visible hint that describes the input', () => {
    field(false);
    const hint = screen.getByTestId('band-rank-hint');
    expect(hint).toHaveTextContent('P2 ranks in PD-India are 11–14');
    expect(screen.getByTestId('board-rank-input')).toHaveAccessibleDescription('P2 ranks in PD-India are 11–14');
  });

  it('with a hub filter: hub number only, no overall number anywhere', () => {
    field(true);
    expect(screen.getByTestId('reg-band-rank').getAttribute('title')).toBe('#12 in PD-India · P2 · ranks 11–14');
    expect(screen.queryByTestId('global-rank-marker')).toBeNull();
    expect(screen.getByTestId('reg-band-rank')).not.toHaveTextContent('33');
  });

  it('typing an overall hub number sends { to_hub_overall_rank } with the hub scope', async () => {
    const api = host();
    field(false, api);
    const input = screen.getByTestId('board-rank-input');
    await userEvent.clear(input);
    await userEvent.type(input, '14{Enter}');
    expect(api.requestRankMove).toHaveBeenCalledWith(
      expect.objectContaining({ projectId: 'p9', priority: 'P2' }),
      { to_hub_overall_rank: 14 },
      expect.objectContaining({ position: 14, fromPosition: 12, scope: 'PD-India · P2' }),
    );
  });

  it('a number outside the range is still sent: the server answers RANK_OUTSIDE_BAND (no browser check)', async () => {
    const api = host();
    field(false, api);
    const input = screen.getByTestId('board-rank-input');
    await userEvent.clear(input);
    await userEvent.type(input, '3{Enter}');
    expect(api.requestRankMove).toHaveBeenCalledWith(expect.anything(), { to_hub_overall_rank: 3 }, expect.anything());
  });

  it('has no serious axe violations (editable and read-only)', async () => {
    const { container, unmount } = field(false);
    expect(await seriousAxeViolations(container)).toEqual([]);
    unmount();
    const readOnly = renderWithProviders(
      <BandRankField
        mode="edit"
        savedPriority="P2"
        chosenPriority="P2"
        projectId="p9"
        projectName="Old cooler"
        status="In Development"
        ranks={ranks}
        hub="PD-India"
        host={null}
        canMove={false}
      />,
    );
    expect(screen.getByTestId('band-rank-readonly')).toHaveTextContent('12');
    expect(screen.getByTestId('band-rank-hint')).toHaveTextContent('P2 ranks in PD-India are 11–14');
    expect(await seriousAxeViolations(readOnly.container)).toEqual([]);
  });
});
