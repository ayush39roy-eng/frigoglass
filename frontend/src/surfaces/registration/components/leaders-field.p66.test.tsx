import { describe, expect, it, vi, beforeEach } from 'vitest';
import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import axe from 'axe-core';

import { renderWithProviders } from '@/test/render';
import { ApiError } from '@/lib/api/client';
import { API_ERROR_MESSAGES } from '@/lib/api/error-messages';
import type { Hub } from '@/lib/api/reference';
import { addLeader, extraLeadersText, leaderTeamText, MAX_LEADERS, moveLeader, servedLeaderIds } from '@/lib/leader-team';

import type { ProjectRead } from '../api/types';

const hooks = { useEngineerOptions: vi.fn() };
vi.mock('../hooks/use-registration', () => ({
  useEngineerOptions: (hubId: string | undefined) => hooks.useEngineerOptions(hubId),
}));

import { ProjectForm, ProjectFormDialog } from './project-form';

/**
 * P66-T04 (ADR 0075, R66-1…R66-3): the project form's "Leaders" field replaces
 * the single Leader picker. Ordered, the first is the main leader; add from
 * the hub's eligible list, remove, move up / down, make main; at most 8, no
 * duplicates; sent as `leader_engineer_ids`. A 422 `LEADER_*` lands on it.
 */
vi.setConfig({ testTimeout: 30_000 });

const hubs: Hub[] = [
  { id: 'hub-1', name: 'R&D-Greece', lab_region: 'Greece', is_oem: false, capacity_hub_id: null, capacity_hub_name: null },
];

const ENGINEERS = [
  { id: 'eng-a', name: 'Anna Ioannou', hub_id: 'hub-1' },
  { id: 'eng-b', name: 'Ben Rao', hub_id: 'hub-1' },
  { id: 'eng-c', name: 'Chris Pappas', hub_id: 'hub-1' },
  ...Array.from({ length: 7 }, (_, i) => ({ id: `eng-x${String(i)}`, name: `Extra ${String(i)}`, hub_id: 'hub-1' })),
];

function project(overrides: Partial<ProjectRead> = {}): ProjectRead {
  return {
    leaders: [
      { engineer_id: 'eng-a', name: 'Anna Ioannou' },
      { engineer_id: 'eng-b', name: 'Ben Rao' },
    ],
    priority_applicable: true,
    id: 'p-1', name: 'Cooler A', external_code: null, hub_id: 'hub-1', leader_engineer_id: 'eng-a',
    leader_is_provisional: false, category: 'A', type: 'NM', priority: 'P2', status: 'In Queue', frozen: false,
    actual_start_week: 10, actual_end_week: null, delay_weeks: 0, reg_year: 2026, carry_over: false, comments: null, customer_name: null,
    tcogs_eur: null, selling_price_eur: null, gross_margin_pct: null, capex_keur: null, rm_savings_keur: null,
    target_end_week: null, certification_testing_required: true, estimated_design_weeks: null, estimated_lab_weeks: null, design_effort_weeks: null, lab_effort_weeks: null, safety_lab_weeks: null, actual_design_weeks: null, actual_testing_weeks: null, safety_certification_required: false, capacity_flag: false,
    plant: null, requesting_department: null, product_type: null, scoring_tags: [], tag_dimension_keys: [],
    schedule_stale: false, workflow_id: 'PDD', created_at: '', updated_at: '', band_rank: null, band_size: null, hub_rank: null, hub_band_size: null, overall_rank: null, overall_rank_first: null, overall_rank_last: null, hub_overall_rank: null, hub_overall_rank_first: null, hub_overall_rank_last: null,
    ...overrides,
  };
}

async function allAxeViolations(node: Element): Promise<string[]> {
  const result = await axe.run(node, {
    rules: { 'color-contrast': { enabled: false }, region: { enabled: false } },
    resultTypes: ['violations'],
  });
  return result.violations.map((v) => `${v.id} (${v.impact ?? 'unknown'}): ${v.nodes.map((n) => n.target.join(' ')).join(', ')}`);
}

function renderEdit(p: ProjectRead, onSubmit = vi.fn().mockResolvedValue(undefined)) {
  renderWithProviders(<ProjectForm mode="edit" project={p} hubs={hubs} variant="inline" onOpenChange={vi.fn()} onSubmit={onSubmit} />);
  return onSubmit;
}

const items = (): string[] => screen.getAllByTestId('reg-leaders-item').map((li) => li.textContent ?? '');

beforeEach(() => {
  vi.clearAllMocks();
  hooks.useEngineerOptions.mockReturnValue({ data: ENGINEERS, isPending: false });
});

describe('lib/leader-team', () => {
  it('reads the served team; a single leader with no rows is a team of one', () => {
    expect(servedLeaderIds(project())).toEqual(['eng-a', 'eng-b']);
    expect(servedLeaderIds(project({ leaders: [], leader_engineer_id: 'eng-c' }))).toEqual(['eng-c']);
    expect(servedLeaderIds(project({ leaders: [], leader_engineer_id: null }))).toEqual([]);
  });

  it('texts: "A (main), B, C", a team of one is the name, "+2"', () => {
    const team = [
      { engineer_id: 'a', name: 'A' },
      { engineer_id: 'b', name: 'B' },
      { engineer_id: 'c', name: 'C' },
    ];
    expect(leaderTeamText(team)).toBe('A (main), B, C');
    expect(leaderTeamText(team.slice(0, 1))).toBe('A');
    expect(leaderTeamText([])).toBeNull();
    expect(extraLeadersText(team)).toBe('+2');
    expect(extraLeadersText(team.slice(0, 1))).toBeNull();
  });

  it('move / add keep the order, refuse duplicates and stop at 8', () => {
    expect(moveLeader(['a', 'b', 'c'], 2, 0)).toEqual(['c', 'a', 'b']);
    expect(moveLeader(['a', 'b', 'c'], 0, 1)).toEqual(['b', 'a', 'c']);
    expect(moveLeader(['a', 'b'], 0, 5)).toEqual(['a', 'b']);
    expect(addLeader(['a'], 'a')).toEqual(['a']);
    const eight = Array.from({ length: MAX_LEADERS }, (_, i) => String(i));
    expect(addLeader(eight, 'z')).toEqual(eight);
  });
});

describe('Project form — Leaders (P66)', () => {
  it('shows the served team in order, the first labelled "Main leader", with the help text', () => {
    renderEdit(project());
    expect(screen.getByText('Leaders', { selector: 'label' })).toBeInTheDocument();
    expect(items()).toEqual([expect.stringMatching(/^1\.Anna IoannouMain leader/), expect.stringMatching(/^2\.Ben Rao/)]);
    expect(within(screen.getAllByTestId('reg-leaders-item')[1]!).queryByText('Main leader')).toBeNull();
    expect(screen.getByTestId('reg-leaders-help')).toHaveTextContent(
      'All leaders work on this project together; more leaders make design steps shorter.',
    );
    expect(screen.getByRole('combobox', { name: 'Leaders' })).toHaveAccessibleDescription(/All leaders work on this project together/);
  });

  it('add, move down, make main, remove: the PATCH body sends leader_engineer_ids in the new order', async () => {
    const user = userEvent.setup();
    const onSubmit = renderEdit(project());
    await user.click(screen.getByRole('combobox', { name: 'Leaders' }));
    // Members already in the team are not offered again (no duplicates).
    expect(screen.queryByRole('option', { name: 'Anna Ioannou' })).toBeNull();
    await user.click(await screen.findByRole('option', { name: 'Chris Pappas' }));
    expect(items().map((t) => t.replace(/^\d\./, ''))).toEqual([
      expect.stringMatching(/^Anna Ioannou/),
      expect.stringMatching(/^Ben Rao/),
      expect.stringMatching(/^Chris Pappas/),
    ]);
    await user.click(screen.getByRole('button', { name: 'Move Anna Ioannou down' }));
    await user.click(screen.getByRole('button', { name: 'Make Chris Pappas the main leader' }));
    expect(screen.getByRole('button', { name: 'Move Chris Pappas up' })).toBeDisabled();
    await user.click(screen.getByRole('button', { name: 'Remove Ben Rao' }));
    expect(items()).toEqual([expect.stringMatching(/^1\.Chris PappasMain leader/), expect.stringMatching(/^2\.Anna Ioannou/)]);
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await vi.waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1));
    const body = onSubmit.mock.calls[0]![0] as Record<string, unknown>;
    expect(body.leader_engineer_ids).toEqual(['eng-c', 'eng-a']);
    expect(body).not.toHaveProperty('leader_engineer_id');
  });

  it('removing every leader shows "No leader" and sends []', async () => {
    const user = userEvent.setup();
    const onSubmit = renderEdit(project());
    await user.click(screen.getByRole('button', { name: 'Remove Ben Rao' }));
    await user.click(screen.getByRole('button', { name: 'Remove Anna Ioannou' }));
    expect(screen.getByTestId('no-leader')).toHaveTextContent('No leader');
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await vi.waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1));
    expect((onSubmit.mock.calls[0]![0] as Record<string, unknown>).leader_engineer_ids).toEqual([]);
  });

  it('stops at 8 leaders: the add select is disabled and says so', async () => {
    const eight = ENGINEERS.slice(0, MAX_LEADERS).map((e) => ({ engineer_id: e.id, name: e.name }));
    renderEdit(project({ leaders: eight }));
    expect(screen.getAllByTestId('reg-leaders-item')).toHaveLength(8);
    const add = screen.getByRole('combobox', { name: 'Leaders' });
    expect(add).toBeDisabled();
    expect(add).toHaveTextContent('Up to 8 leaders');
  });

  it('a member the eligible list no longer holds keeps its served name', () => {
    renderEdit(project({ leaders: [{ engineer_id: 'eng-gone', name: 'Old Leader' }, { engineer_id: 'eng-a', name: 'Anna Ioannou' }], leader_engineer_id: 'eng-gone' }));
    expect(items()[0]).toMatch(/^1\.Old LeaderMain leader/);
  });

  it('the provisional badge shows while the saved leader alone is the team; adding a leader removes it', async () => {
    const user = userEvent.setup();
    renderEdit(project({ leaders: [], leader_engineer_id: 'eng-a', leader_is_provisional: true }));
    expect(screen.getByTestId('reg-leader-provisional')).toBeInTheDocument();
    await user.click(screen.getByRole('combobox', { name: 'Leaders' }));
    await user.click(await screen.findByRole('option', { name: 'Ben Rao' }));
    expect(screen.queryByTestId('reg-leader-provisional')).toBeNull();
  });

  it.each(['LEADER_DUPLICATE', 'LEADER_TEAM_TOO_LARGE', 'LEADER_INACTIVE'])(
    'a 422 %s is shown on the Leaders field until the team changes',
    async (code) => {
      const user = userEvent.setup();
      const onSubmit = renderEdit(project(), vi.fn().mockRejectedValue(new ApiError(422, 'x', 'raw', code)));
      await user.click(screen.getByRole('button', { name: 'Save changes' }));
      const alert = await screen.findByText(API_ERROR_MESSAGES[code]!);
      expect(alert).toHaveAttribute('role', 'alert');
      expect(screen.getByRole('combobox', { name: 'Leaders' })).toHaveAttribute('aria-invalid', 'true');
      expect(onSubmit).toHaveBeenCalledTimes(1);
      await user.click(screen.getByRole('button', { name: 'Remove Ben Rao' }));
      expect(screen.queryByText(API_ERROR_MESSAGES[code]!)).toBeNull();
    },
  );

  it('create: with no hub the add select waits for one', () => {
    renderWithProviders(
      <ProjectFormDialog mode="create" project={null} open onOpenChange={vi.fn()} hubs={hubs} onSubmit={vi.fn()} />,
    );
    const add = screen.getByRole('combobox', { name: 'Leaders' });
    expect(add).toBeDisabled();
    expect(add).toHaveTextContent('Select a hub first');
    expect(screen.getByTestId('no-leader')).toBeInTheDocument();
  });

  it('axe, every impact: a team of three, the empty state and an error shown: 0 violations', async () => {
    const user = userEvent.setup();
    const three = ENGINEERS.slice(0, 3).map((e) => ({ engineer_id: e.id, name: e.name }));
    const { unmount } = renderWithProviders(
      <ProjectForm mode="edit" project={project({ leaders: three })} hubs={hubs} variant="inline" onOpenChange={vi.fn()} onSubmit={vi.fn().mockRejectedValue(new ApiError(422, 'x', 'raw', 'LEADER_INACTIVE'))} />,
    );
    expect(await allAxeViolations(screen.getByTestId('reg-leaders'))).toEqual([]);
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await screen.findByText(API_ERROR_MESSAGES.LEADER_INACTIVE!);
    expect(await allAxeViolations(screen.getByRole('form'))).toEqual([]);
    unmount();
    renderEdit(project({ leaders: [], leader_engineer_id: null }));
    expect(await allAxeViolations(screen.getByRole('form'))).toEqual([]);
  });
});
