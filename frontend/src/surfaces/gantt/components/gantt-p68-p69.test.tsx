import * as React from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { renderHook, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

import { renderWithProviders } from '@/test/render';
import { seriousAxeViolations } from '@/test/axe';
import { MULTI_RESOURCE_COPY } from '@/lib/step-helpers';

vi.mock('@/lib/api/categories', () => ({
  useCategoryCodes: () => ['A+', 'A', 'B', 'C'],
  useCategories: () => ({ categories: [] }),
}));
vi.mock('@tanstack/react-virtual', () => ({
  useVirtualizer: ({ count }: { count: number }) => ({
    getTotalSize: () => count * 44,
    getVirtualItems: () =>
      Array.from({ length: count }, (_, index) => ({ key: index, index, start: index * 44, size: 44 })),
    measureElement: () => undefined,
    measure: () => undefined,
  }),
}));

import type { GanttFacets, GanttProjectRow, GanttStepRow } from '../api/types';
import { useGanttUrlFilters } from '../hooks/use-gantt-url-filters';
import { FALLBACK_STEP_SLOT, stepColor } from '../lib/step-colors';
import { helpersPhrase, stepBarTitle } from '../lib/step-row-text';
import { P13_GANTT_ROW_DEFAULTS, P40_GANTT_STEP_PIN_DEFAULTS } from '../test-fixtures';
import { GanttChart } from './gantt-chart';
import { GanttLegend } from './gantt-legend';
import { GanttProjectDetailsDialog } from './gantt-project-details';

/**
 * P68-T05 (ADR 0077): the served "Multi-resource" badge on Gantt project rows
 * and the helpers in the step tooltip (name, weeks booked, from week).
 * P69-T04 (ADR 0078): a project-only step (`PS-<n>`, served `is_project_step`)
 * is marked "This project only" on its row, in the legend, and in the hover
 * text, takes the neutral added-step colour, and the URL step filter keeps it.
 */

function step(over: Partial<GanttStepRow> = {}): GanttStepRow {
  return {
    step_id: 'PDD-E',
    step_name: 'Design Detailing',
    kind: 'design',
    sequence_order: 5,
    skipped: false,
    status: 'Not Started',
    percent_complete: 0,
    duration_weeks: 4,
    planned_start_week: 31,
    planned_end_week: 33,
    actual_start_week: null,
    actual_end_week: null,
    assigned_engineer_name: null,
    assigned_chamber_code: null,
    eng_conflict: false,
    chamber_overlap: false,
    lead_time_weeks: 4,
    span_fte: null,
    effort_weeks: null,
    plan_weeks: 4,
    gap_weeks: 0,
    own_effort: false,
    predecessor_ids: [],
    ...P40_GANTT_STEP_PIN_DEFAULTS,
    ...over,
  };
}

const HELPED = step({
  helpers: [
    { engineer_id: 'eng-c', name: 'Chris Pappas', from_week: 31, weeks_booked: 2 },
    { engineer_id: 'eng-d', name: 'Dana Pop', from_week: 31, weeks_booked: 1 },
  ],
});
const OWN = step({
  step_id: 'PS-12',
  step_name: 'Customer sign-off',
  sequence_order: 6,
  planned_start_week: 34,
  planned_end_week: 34,
  duration_weeks: 1,
  is_project_step: true,
});

function project(over: Partial<GanttProjectRow> = {}, steps: GanttStepRow[] = [HELPED, OWN]): GanttProjectRow {
  return {
    project_id: 'p1',
    project_name: 'Cooler Alpha',
    hub: 'R&D-Greece',
    category: 'B',
    priority: 'P1',
    frozen: false,
    delay_weeks: 0,
    left_out: false,
    spillover: false,
    cat_not_allowed: false,
    target_end_week: null,
    expected_end_week: null,
    projected_end_week: null,
    unconstrained_end_week: null,
    slip_weeks: null,
    blocked: false,
    schedule_stale: false,
    workflow_id: 'PDD',
    is_vip: false,
    tracking_status: 'idle',
    ...P13_GANTT_ROW_DEFAULTS,
    steps,
    ...over,
  };
}

function desktop() {
  vi.spyOn(window, 'matchMedia').mockImplementation(
    (query: string) =>
      ({
        matches: false,
        media: query,
        onchange: null,
        addListener: vi.fn(),
        removeListener: vi.fn(),
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
        dispatchEvent: vi.fn(),
      }) as unknown as MediaQueryList,
  );
}

function renderChart(row: GanttProjectRow) {
  return renderWithProviders(
    <GanttChart
      rows={[row]}
      zoom="weeks"
      expandedIds={new Set([row.project_id])}
      onToggleExpand={() => undefined}
      onFreezeClick={() => undefined}
      canWrite
    />,
  );
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe('Gantt step tooltip — helpers (P68)', () => {
  it('lists each served helper: name, weeks booked, from week', () => {
    const fmt = (w: number) => `W${String(w)}`;
    expect(helpersPhrase(HELPED, fmt)).toBe('Helpers: Chris Pappas 2 wk from W31, Dana Pop 1 wk from W31');
    expect(helpersPhrase(step({ helpers: [HELPED.helpers![0]!] }), fmt)).toBe('Helper: Chris Pappas 2 wk from W31');
    expect(helpersPhrase(step({ helpers: null }), fmt)).toBeNull();
    expect(helpersPhrase(step(), fmt)).toBeNull();
    const title = stepBarTitle(HELPED, { startWeek: 31, endWeek: 33 }, null, fmt);
    expect(title).toContain('Helpers: Chris Pappas 2 wk from W31, Dana Pop 1 wk from W31');
    expect(stepBarTitle(step(), { startWeek: 31, endWeek: 33 }, null, fmt)).not.toMatch(/Helper/);
  });

  it('a project-only step\'s hover text says "This project only"', () => {
    expect(stepBarTitle(OWN, { startWeek: 34, endWeek: 34 }, null, (w) => `W${String(w)}`)).toContain('This project only');
    expect(stepBarTitle(HELPED, null, null)).not.toContain('This project only');
  });
});

describe('Gantt rows — Multi-resource badge and project-only steps', () => {
  it('a multi_resource row shows the badge with "Scheduled first, like VIP"; a plain row does not', async () => {
    desktop();
    const { container, unmount } = renderChart(project({ multi_resource: true }));
    const badge = screen.getByTestId('multi-resource-badge');
    expect(badge).toHaveTextContent('Multi-resource');
    expect(badge).toHaveAttribute('title', MULTI_RESOURCE_COPY.title);
    expect(await seriousAxeViolations(container)).toEqual([]);
    unmount();
    renderChart(project({ multi_resource: false }));
    expect(screen.queryByTestId('multi-resource-badge')).toBeNull();
  });

  it('the details dialog shows the badge too', () => {
    renderWithProviders(
      <GanttProjectDetailsDialog project={project({ multi_resource: true })} open onOpenChange={vi.fn()} canWrite={false} onFreezeClick={vi.fn()} />,
    );
    expect(within(screen.getByRole('dialog')).getByTestId('multi-resource-badge')).toBeInTheDocument();
  });

  it('a project-only step row is marked "This project only" and drawn in the neutral fallback colour', () => {
    desktop();
    renderChart(project());
    const marks = screen.getAllByTestId('gantt-step-project-only');
    expect(marks).toHaveLength(1);
    expect(marks[0]).toHaveTextContent('This project only');
    const c = stepColor('PS-12', 6);
    expect(c.slot).toBe(FALLBACK_STEP_SLOT);
    expect(c.letter).toBe('12');
  });

  it('the legend lists project-only steps in their own group, marked, in the fallback colour', async () => {
    renderWithProviders(<GanttLegend rows={[project()]} />);
    const own = screen.getByTestId('gantt-step-legend-ps');
    expect(own).toHaveAccessibleName('Steps of one project (this project only)');
    const item = within(own).getByRole('listitem');
    expect(item).toHaveAttribute('data-step', 'PS-12');
    expect(item).toHaveAttribute('data-step-slot', '0');
    expect(item).toHaveAttribute('title', 'PS-12 · Customer sign-off · This project only');
    // The PDD group does not list it.
    expect(within(screen.getByTestId('gantt-step-legend-pdd')).getAllByRole('listitem').map((li) => li.getAttribute('data-step'))).toEqual(['PDD-E']);
    expect(await seriousAxeViolations(screen.getByTestId('gantt-legend'))).toEqual([]);
  });
});

describe('URL step filter accepts PS-n ids (R69-2)', () => {
  function setup(route: string, facets: GanttFacets | undefined) {
    const wrapper = ({ children }: { children: React.ReactNode }) => (
      <MemoryRouter initialEntries={[route]}>{children}</MemoryRouter>
    );
    return renderHook(() => useGanttUrlFilters(facets), { wrapper });
  }

  it('keeps step=PS-12 and PS-1234567; drops PS-0, PS-012, PS-12345678 and PS-', () => {
    const { result } = setup(
      '/timeline?step=PS-12&step=PS-1234567&step=PS-0&step=PS-012&step=PS-12345678&step=PS-&step=PDD-E',
      undefined,
    );
    expect(result.current.value.currentStep).toEqual(['PS-12', 'PS-1234567', 'PDD-E']);
  });

  it('keeps step=PS-12 when the served facets list it', () => {
    const facets: GanttFacets = {
      leaders: [],
      steps: [
        { code: 'PDD-E', name: 'Design Detailing' },
        { code: 'PS-12', name: 'Customer sign-off' },
      ],
    };
    const { result } = setup('/timeline?step=PS-12', facets);
    expect(result.current.value.currentStep).toEqual(['PS-12']);
  });
});
