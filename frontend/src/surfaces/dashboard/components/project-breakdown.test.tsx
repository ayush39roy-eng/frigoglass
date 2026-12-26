import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest';
import { act, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { UseQueryResult } from '@tanstack/react-query';

import { renderWithProviders } from '@/test/render';
import { permissionsFrom } from '@/test/session';
import { useHubFilterStore } from '@/stores/hub-filter';
import type { ProjectFilterParams, ProjectFilterResult, ProjectFilterRow, RegionSummary } from '../api/types';

const useDashboardProjects = vi.fn();
const useProjectFacets = vi.fn();
const useRegionSummary = vi.fn();
const useHubs = vi.fn();

vi.mock('../hooks/use-dashboard', () => ({
  useDashboardProjects: (params: ProjectFilterParams) => useDashboardProjects(params),
  useProjectFacets: (...a: unknown[]) => useProjectFacets(...a),
  useRegionSummary: (...a: unknown[]) => useRegionSummary(...a),
}));
vi.mock('@/lib/api/reference', () => ({
  useHubs: () => useHubs(),
}));
// The register is virtualised; jsdom has no layout, so render every row.
vi.mock('@tanstack/react-virtual', () => ({
  useVirtualizer: ({ count }: { count: number }) => ({
    getVirtualItems: () => Array.from({ length: count }, (_, index) => ({ index, start: index * 60, key: index })),
    getTotalSize: () => count * 60,
    measureElement: () => undefined,
  }),
}));

import { ProjectBreakdown } from './project-breakdown';

const HUBS = [
  { id: 'hub-greece', name: 'R&D-Greece', lab_region: 'Greece', is_oem: false, capacity_hub_id: null, capacity_hub_name: null },
  { id: 'hub-pdin', name: 'PD-India', lab_region: 'India', is_oem: false, capacity_hub_id: null, capacity_hub_name: null },
  { id: 'hub-ro', name: 'PD-Romania', lab_region: 'Romania', is_oem: false, capacity_hub_id: null, capacity_hub_name: null },
];

function row(over: Partial<ProjectFilterRow> = {}): ProjectFilterRow {
  return {
    leaders: [],
    priority_applicable: true,
    project_id: 'p-1',
    project_name: 'Ice cooler ICOOL-7',
    hub: 'PD-India',
    category: 'A',
    status: 'In Development',
    priority: 'P1',
    is_vip: false,
    tracking_status: 'idle',
    external_code: '24-00221_1',
    type: 'CO',
    region: 'India',
    leader_name: 'Rishi',
    leader_engineer_id: 'eng-1',
    current_step_code: 'PDD-E',
    current_step_name: 'Design Detailing',
    end_week: 43,
    outcome: 'WITHIN_YEAR',
    reg_year: 2026,
    carry_over: false,
    priority_rank: 1,
    plant: null,
    requesting_department: null,
    product_type: null,
    design_effort_weeks: null,
    lab_effort_weeks: null,
    design_weeks_calculated: 0,
    lab_weeks_calculated: 0,
    expected_status: null,
    status_mismatch: false,
    band_rank: null,
    band_size: null,
    hub_rank: null,
    hub_band_size: null, overall_rank: null, overall_rank_first: null, overall_rank_last: null, hub_overall_rank: null, hub_overall_rank_first: null, hub_overall_rank_last: null,
    actual_start_week: null,
    actual_end_week: null,
    priority_label: null,
    counts_toward_year: null,
    not_scheduled_priority: null,
    ...over,
  };
}

function ok(rows: ProjectFilterRow[], total = rows.length): UseQueryResult<ProjectFilterResult> {
  return {
    data: { total_count: total, rows },
    isPending: false,
    isError: false,
    refetch: vi.fn(),
  } as unknown as UseQueryResult<ProjectFilterResult>;
}

const SUMMARY: RegionSummary = {
  total_count: 236,
  regions: [
    {
      region: 'Greece',
      total_count: 30,
      share_pct: 12.71,
      spillover_count: 9,
      newly_registered_count: 21,
      unregistered_count: 0,
      spillover_share_pct: 0,
      newly_registered_share_pct: 0,
      unregistered_share_pct: 0,
      status_counts: { Commercialized: 4, 'Under Industrialization': 6, 'In Development': 8, 'In Queue': 12 },
      status_share_pct: {},
    },
    {
      region: 'India',
      total_count: 182,
      share_pct: 77.12,
      spillover_count: 59,
      newly_registered_count: 123,
      unregistered_count: 0,
      spillover_share_pct: 0,
      newly_registered_share_pct: 0,
      unregistered_share_pct: 0,
      status_counts: { Commercialized: 11, 'Under Industrialization': 50, 'In Development': 33, 'In Queue': 97 },
      status_share_pct: {},
    },
    {
      region: 'Romania',
      total_count: 24,
      share_pct: 10.17,
      spillover_count: 4,
      newly_registered_count: 20,
      unregistered_count: 0,
      spillover_share_pct: 0,
      newly_registered_share_pct: 0,
      unregistered_share_pct: 0,
      status_counts: { Commercialized: 2, 'Under Industrialization': 3, 'In Development': 9, 'In Queue': 10 },
      status_share_pct: {},
    },
  ],
};

beforeEach(() => {
  vi.clearAllMocks();
  useHubFilterStore.getState().setSelection([], []);
  useHubs.mockReturnValue({ data: HUBS });
  useProjectFacets.mockReturnValue({
    data: {
      leaders: [{ id: 'eng-1', name: 'Rishi' }],
      steps: [{ code: 'PDD-E', name: 'Design Detailing' }],
    },
  });
  useRegionSummary.mockReturnValue({ data: SUMMARY });
});
afterEach(() => {
  vi.useRealTimers();
  useHubFilterStore.getState().setSelection([], []);
});

describe('All registered projects register (P13, ADR 0025 §5)', () => {
  it('requests the unfiltered list on first render (same params as before P13)', () => {
    useDashboardProjects.mockReturnValue(ok([]));
    renderWithProviders(<ProjectBreakdown />);
    expect(useDashboardProjects).toHaveBeenCalledWith({
      hub_id: undefined,
      category: undefined,
      status_: undefined,
      priority: undefined,
    });
    expect(useProjectFacets).toHaveBeenLastCalledWith({ hubIds: [], regions: [] }, expect.objectContaining({ categories: [], types: [] }));
    expect(useRegionSummary).toHaveBeenLastCalledWith({ hubIds: [], regions: [] }, expect.objectContaining({ categories: [], types: [] }));
  });

  it('shows the served total_count and every contract column; workbook columns off by default; no Delete', () => {
    useDashboardProjects.mockReturnValue(ok([row()], 236));
    renderWithProviders(<ProjectBreakdown />);
    expect(screen.getByTestId('register-total')).toHaveTextContent('236 projects');
    const headers = screen.getAllByRole('columnheader').map((h) => h.textContent);
    expect(headers).toEqual([
      '#',
      'Hub',
      'Cat',
      'Type',
      'Status',
      'Project',
      'Leader',
      'End wk',
      'Current step',
      'Priority',
      'Actions',
    ]);
    const table = screen.getByRole('table', { name: 'All registered projects' });
    const cells = within(table).getAllByRole('cell').map((c) => c.textContent);
    expect(cells).toEqual(
      expect.arrayContaining(['1', 'PD-India', 'CO', 'Rishi', 'W43 \'26', 'PDD-EDesign Detailing']),
    );
    expect(screen.queryByText(/Plant/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Req\. dept/)).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Delete/i })).not.toBeInTheDocument();
  });

  it('P24-T02: Workbook fields adds Plant / Req. dept / Product type with the served values (ADR 0035)', async () => {
    const user = userEvent.setup();
    useDashboardProjects.mockReturnValue(ok([row({ plant: 'Kato Achaia', requesting_department: 'Marketing', product_type: null })]));
    renderWithProviders(<ProjectBreakdown />);
    await user.click(screen.getByRole('button', { name: 'Workbook fields' }));
    const headers = screen.getAllByRole('columnheader').map((h) => h.textContent);
    expect(headers.slice(7, 10)).toEqual(['Plant', 'Req. dept', 'Product type']);
    const table = screen.getByRole('table', { name: 'All registered projects' });
    const cells = within(table).getAllByRole('cell').map((c) => c.textContent);
    expect(cells).toEqual(expect.arrayContaining(['Kato Achaia', 'Marketing', 'Not set']));
  });

  it('P24-T02: a null leader reads "No leader"; with a served LEFT_OUT outcome it adds the hint', () => {
    useDashboardProjects.mockReturnValue(
      ok([
        row({ project_id: 'p-1', leader_name: null, leader_engineer_id: null, outcome: 'LEFT_OUT' }),
        row({ project_id: 'p-2', leader_name: null, leader_engineer_id: null, outcome: 'WITHIN_YEAR' }),
      ]),
    );
    renderWithProviders(<ProjectBreakdown />);
    const labels = screen.getAllByTestId('no-leader');
    expect(labels).toHaveLength(2);
    expect(within(labels[0]!).getByText('No leader assigned')).toHaveClass('sr-only');
    expect(within(labels[0]!).getByTestId('no-leader-left-out')).toHaveTextContent('Left out: no leader assigned');
    expect(within(labels[1]!).queryByTestId('no-leader-left-out')).not.toBeInTheDocument();
  });

  it('prints a finish past W52 as its next-year week (owner rule 2026-11-18) and a missing week as a dash', () => {
    useDashboardProjects.mockReturnValue(
      ok([row({ project_id: 'a', end_week: 60 }), row({ project_id: 'b', project_name: 'B', end_week: null })]),
    );
    renderWithProviders(<ProjectBreakdown />);
    expect(screen.getByText("W8 '27")).toHaveAttribute('title', 'Week 8 of 2027');
  });

  it('Open always links to the workspace; Edit only with Registration write', () => {
    useDashboardProjects.mockReturnValue(ok([row()]));
    const { unmount } = renderWithProviders(<ProjectBreakdown />, {
      session: { permissions: permissionsFrom({ dashboard: 'r', project_registration: 'r' }) },
    });
    expect(screen.getByRole('link', { name: 'Open Ice cooler ICOOL-7' })).toHaveAttribute('href', '/projects/p-1');
    expect(screen.queryByRole('link', { name: 'Edit Ice cooler ICOOL-7' })).not.toBeInTheDocument();
    unmount();

    renderWithProviders(<ProjectBreakdown />, {
      session: { permissions: permissionsFrom({ dashboard: 'r', project_registration: 'rw' }) },
    });
    expect(screen.getByRole('link', { name: 'Edit Ice cooler ICOOL-7' })).toHaveAttribute(
      'href',
      '/projects?edit=p-1',
    );
  });

  it('renders the per-country summary row from region-summary (Comm. / Ind. / Dev. / Que)', () => {
    useDashboardProjects.mockReturnValue(ok([]));
    renderWithProviders(<ProjectBreakdown />);
    const summary = screen.getByTestId('register-region-summary');
    const items = within(summary).getAllByRole('listitem');
    expect(items).toHaveLength(3);
    expect(items[1]).toHaveTextContent('India');
    expect(items[1]).toHaveTextContent('Comm. 11');
    expect(items[1]).toHaveTextContent('Ind. 50');
    expect(items[1]).toHaveTextContent('Dev. 33');
    expect(items[1]).toHaveTextContent('Que 97');
  });

  it('sends type, status, leader and current step to the server (multi-select: several statuses)', async () => {
    useDashboardProjects.mockReturnValue(ok([]));
    const user = userEvent.setup();
    renderWithProviders(<ProjectBreakdown />);

    // P31: Type is a multi-select chip group (the Dashboard-wide selection).
    const types = screen.getByRole('group', { name: 'Type' });
    await user.click(within(types).getByRole('button', { name: 'Cost Optimization' }));
    await user.click(within(types).getByRole('button', { name: 'Unmapped' }));
    await user.click(screen.getByRole('button', { name: 'Status' }));
    await user.click(await screen.findByRole('option', { name: 'On Hold' }));
    await user.click(screen.getByRole('option', { name: 'In Queue' }));
    await user.keyboard('{Escape}');
    expect(screen.getByRole('button', { name: 'Status' })).toHaveAccessibleDescription('2 statuses');
    await user.click(screen.getByRole('button', { name: 'Leader' }));
    await user.click(await screen.findByRole('option', { name: 'Rishi' }));
    await user.keyboard('{Escape}');
    await user.click(screen.getByRole('button', { name: 'Current step' }));
    await user.click(await screen.findByRole('option', { name: 'PDD-E · Design Detailing' }));
    await user.keyboard('{Escape}');

    expect(useDashboardProjects).toHaveBeenLastCalledWith(
      expect.objectContaining({
        type: ['CO', 'Unmapped'],
        // Option order, whatever the click order.
        status_: ['In Queue', 'On Hold'],
        leader_engineer_id: ['eng-1'],
        current_step: ['PDD-E'],
      }),
    );
  });

  it('debounces the search and sends it as q', async () => {
    useDashboardProjects.mockReturnValue(ok([]));
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime.bind(vi) });
    renderWithProviders(<ProjectBreakdown />);
    await user.type(screen.getByRole('searchbox', { name: 'Search' }), 'icool');
    expect(useDashboardProjects).not.toHaveBeenCalledWith(expect.objectContaining({ q: 'icoo' }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(400);
    });
    expect(useDashboardProjects).toHaveBeenLastCalledWith(expect.objectContaining({ q: 'icool' }));
  });

  it('follows the global country filter; its Hub multi-select adds hubs to the global selection (unioned)', async () => {
    useHubFilterStore.getState().setSelection([], ['India']);
    useDashboardProjects.mockReturnValue(ok([]));
    const user = userEvent.setup();
    renderWithProviders(<ProjectBreakdown />);
    expect(useDashboardProjects).toHaveBeenLastCalledWith(expect.objectContaining({ region: ['India'] }));
    expect(useProjectFacets).toHaveBeenLastCalledWith({ hubIds: [], regions: ['India'] }, expect.objectContaining({ categories: [], types: [] }));

    await user.click(screen.getByRole('button', { name: 'Hub' }));
    const options = (await screen.findAllByRole('option')).map((o) => o.textContent);
    expect(options[0]).toBe('All hubs');
    expect(options).toContain('PD-India');
    await user.click(screen.getByRole('option', { name: 'PD-India' }));
    expect(useHubFilterStore.getState()).toMatchObject({ hubIds: ['hub-pdin'], regions: ['India'] });
    expect(useDashboardProjects).toHaveBeenLastCalledWith(
      expect.objectContaining({ hub_id: ['hub-pdin'], region: ['India'] }),
    );
  });

  it('renders an error state with retry when the list fails to load', () => {
    useDashboardProjects.mockReturnValue({
      data: undefined,
      isPending: false,
      isError: true,
      refetch: vi.fn(),
    } as unknown as UseQueryResult<ProjectFilterResult>);
    renderWithProviders(<ProjectBreakdown />);
    expect(screen.getByRole('alert')).toHaveTextContent(/could not be loaded/i);
  });

  it('shows a filtered-empty message once a filter is applied and nothing matches', async () => {
    useDashboardProjects.mockReturnValue(ok([]));
    const user = userEvent.setup();
    renderWithProviders(<ProjectBreakdown />);

    const cats = screen.getByRole('group', { name: 'Category' });
    await user.click(within(cats).getByRole('button', { name: 'A+' }));
    await user.click(within(cats).getByRole('button', { name: 'B' }));

    expect(useDashboardProjects).toHaveBeenLastCalledWith(expect.objectContaining({ category: ['A+', 'B'] }));
    // Facets and the country summary follow the same selection.
    expect(useProjectFacets).toHaveBeenLastCalledWith({ hubIds: [], regions: [] }, expect.objectContaining({ categories: ['A+', 'B'] }));
    expect(screen.getByText(/No projects match these filters/i)).toBeInTheDocument();
    // "All" clears the category selection.
    await user.click(within(cats).getByRole('button', { name: 'All' }));
    expect(useDashboardProjects).toHaveBeenLastCalledWith(expect.objectContaining({ category: undefined }));
  });

  it('ADR 0028: a leader id with no name renders as "Name unavailable" and stays a distinct filter option', async () => {
    useDashboardProjects.mockReturnValue(ok([row({ leader_name: null, leader_engineer_id: 'eng-abcd1234' })]));
    useProjectFacets.mockReturnValue({
      data: {
        leaders: [
          { id: 'eng-abcd1234', name: null },
          { id: 'eng-ffff9999', name: null },
        ],
        steps: [],
      },
    });
    const user = userEvent.setup();
    renderWithProviders(<ProjectBreakdown />);
    expect(screen.getByText('Name unavailable')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Leader' }));
    const options = (await screen.findAllByRole('option')).map((o) => o.textContent);
    expect(options).toEqual(['All leaders', 'Leader (name unavailable) · 1234', 'Leader (name unavailable) · 9999']);
    await user.click(screen.getByRole('option', { name: 'Leader (name unavailable) · 9999' }));
    expect(useDashboardProjects).toHaveBeenLastCalledWith(
      expect.objectContaining({ leader_engineer_id: ['eng-ffff9999'] }),
    );
  });

  it('Table/Cards tabs: aria-controls only on the active tab, and it resolves to the mounted panel (P13-R01)', async () => {
    useDashboardProjects.mockReturnValue(ok([row()]));
    const user = userEvent.setup();
    renderWithProviders(<ProjectBreakdown />);
    const tableTab = screen.getByRole('tab', { name: 'Table' });
    const cardsTab = screen.getByRole('tab', { name: 'Cards' });
    const check = (active: HTMLElement, inactive: HTMLElement) => {
      const id = active.getAttribute('aria-controls');
      expect(id).toBeTruthy();
      const panel = document.getElementById(id ?? '');
      expect(panel).toHaveAttribute('role', 'tabpanel');
      expect(panel).toHaveAttribute('aria-labelledby', active.id);
      expect(inactive).not.toHaveAttribute('aria-controls');
    };
    check(tableTab, cardsTab);
    await user.click(cardsTab);
    check(cardsTab, tableTab);
  });

  it('P31: a legacy single-value link and repeated params both seed the chips; the export carries the lists', async () => {
    useDashboardProjects.mockReturnValue(ok([]));
    renderWithProviders(<ProjectBreakdown />, { route: '/?category=A&type=NM&type=RC' });
    expect(useDashboardProjects).toHaveBeenLastCalledWith(
      expect.objectContaining({ category: ['A'], type: ['NM', 'RC'] }),
    );
    expect(within(screen.getByRole('group', { name: 'Category' })).getByRole('button', { name: 'A' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(
      within(screen.getByRole('group', { name: 'Type' })).getByRole('button', { name: 'Regulatory / Business Compliance' }),
    ).toHaveAttribute('aria-pressed', 'true');
  });
});
