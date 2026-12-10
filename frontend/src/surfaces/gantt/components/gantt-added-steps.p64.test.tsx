import * as React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { render, renderHook, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

import { seedSession } from '@/test/session';
import { renderWithProviders } from '@/test/render';
import { seriousAxeViolations } from '@/test/axe';

vi.mock('@/lib/api/categories', () => ({
  useCategoryCodes: () => ['A+', 'A', 'B', 'C'],
  useCategories: () => ({ categories: [] }),
}));

import type { GanttFacets, GanttProjectRow, GanttStepRow } from '../api/types';
import { useGanttUrlFilters } from '../hooks/use-gantt-url-filters';
import { makeWeekScale } from '../lib/gantt-coordinates';
import { buildVisualRows } from '../lib/gantt-rows';
import { FALLBACK_STEP_SLOT, compareStepCodes, stepColor, stepHatchId } from '../lib/step-colors';
import { P13_GANTT_ROW_DEFAULTS, P40_GANTT_STEP_PIN_DEFAULTS } from '../test-fixtures';
import { GanttHatchDefs } from './gantt-bars';
import { GanttLegend } from './gantt-legend';
import { GanttProjectLine } from './gantt-project-line';
import { StepBarGraphic } from './gantt-step-row';
import { StepCountChips } from './step-count-chips';

/**
 * P64-T04 (ADR 0073, R64-11): a step a Super Admin added (PDD-O, placed after
 * PDD-E, so `sequence_order` 6 and F..N shifted to 7..15) renders everywhere on
 * the Timeline: the neutral fallback colour (slot 0) with its own letter, the
 * legend and step-count chips in the served `sequence_order`, and `step=PDD-O`
 * survives the URL filter.
 */

const scale = makeWeekScale('weeks');
const LETTERS = 'ABCDEFGHIJKLMN'.split('');

function step(id: string, seq: number, over: Partial<GanttStepRow> = {}): GanttStepRow {
  const start = 31 + seq * 2;
  return {
    step_id: id,
    step_name: id === 'PDD-O' ? 'Customer sign-off' : `Step ${id.slice(-1)}`,
    kind: 'design',
    sequence_order: seq,
    skipped: false,
    status: 'Not Started',
    percent_complete: 0,
    duration_weeks: 2,
    planned_start_week: start,
    planned_end_week: start + 1,
    actual_start_week: null,
    actual_end_week: null,
    assigned_engineer_name: null,
    assigned_chamber_code: null,
    eng_conflict: false,
    chamber_overlap: false,
    lead_time_weeks: 2,
    span_fte: null,
    effort_weeks: null,
    plan_weeks: 2,
    gap_weeks: 0,
    own_effort: false,
    predecessor_ids: [],
    ...P40_GANTT_STEP_PIN_DEFAULTS,
    current_length_weeks: 2,
    passed: false,
    ...over,
  };
}

/** A..N plus PDD-O after E (R64-4: later steps shift +1). Listed out of order on purpose. */
function stepsWithAdded(): GanttStepRow[] {
  const base = LETTERS.map((l, i) => step(`PDD-${l}`, i < 5 ? i + 1 : i + 2));
  return [step('PDD-O', 6), ...base.reverse()];
}

function project(steps: GanttStepRow[]): GanttProjectRow {
  return {
    project_id: 'p1',
    project_name: 'Coffee and vending cooler combo',
    hub: 'R&D-India',
    category: 'A',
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
  };
}

describe('Timeline with an added step PDD-O (P64)', () => {
  beforeEach(() => {
    seedSession({});
  });
  afterEach(() => {
    seedSession(null);
  });

  it('PDD-O takes the neutral fallback colour and its own letter; A..N keep their slots', () => {
    const o = stepColor('PDD-O', 6);
    expect(o.slot).toBe(FALLBACK_STEP_SLOT);
    expect(o.fill).toBe('hsl(var(--step-0))');
    expect(o.ink).toBe('hsl(var(--step-ink-0))');
    expect(o.letter).toBe('O');
    expect(stepColor('OEM-Z').letter).toBe('Z');
    // Never the slot of the step it displaced in the order (F = 6).
    expect(stepColor('PDD-F', 7).slot).toBe(6);
    expect(stepColor('PDD-N', 15).slot).toBe(14);
  });

  it('the expanded step bar of PDD-O is drawn in the fallback colour', () => {
    const o = step('PDD-O', 6);
    const { container } = render(
      <svg>
        <GanttHatchDefs slots={[FALLBACK_STEP_SLOT]} />
        <StepBarGraphic project={project([o])} step={o} scale={scale} height={24} />
      </svg>,
    );
    const bar = container.querySelector('rect[data-bar="planned"]');
    expect(bar).toHaveAttribute('data-step-slot', '0');
    expect(container.querySelector(`#${stepHatchId(0)}`)).toBeTruthy();
  });

  it('the project line draws PDD-O with letter "O" in the fallback slot', () => {
    const p = project(stepsWithAdded());
    const { container } = render(
      <svg>
        <GanttProjectLine project={p} scale={scale} rowHeight={58} planned={null} plannedEndWeek={null} delayedEndWeek={null} title="x" />
      </svg>,
    );
    const seg = container.querySelector('rect[data-step="PDD-O"]');
    expect(seg).toHaveAttribute('data-step-slot', '0');
    expect(seg).toHaveAttribute('fill', 'hsl(var(--step-0))');
    const order = [...container.querySelectorAll('rect[data-bar="planned"]')].map((r) => r.getAttribute('data-step'));
    expect(order.slice(4, 7)).toEqual(['PDD-E', 'PDD-O', 'PDD-F']);
    const letters = screen.getAllByTestId('gantt-step-letter').map((t) => t.textContent);
    expect(letters).toContain('O');
  });

  it('expanded rows: 15 step rows in sequence_order', () => {
    const rows = buildVisualRows([project(stepsWithAdded())], new Set(['p1']));
    const ids = rows.filter((r) => r.kind === 'step').map((r) => (r.kind === 'step' ? r.step.step_id : ''));
    expect(ids).toHaveLength(15);
    expect(ids.slice(4, 7)).toEqual(['PDD-E', 'PDD-O', 'PDD-F']);
    expect(ids.at(-1)).toBe('PDD-N');
  });

  it('the legend lists PDD-O after E in its served order, in the fallback colour, with its served name', async () => {
    renderWithProviders(<GanttLegend rows={[project(stepsWithAdded())]} />);
    const pdd = screen.getByTestId('gantt-step-legend-pdd');
    const items = within(pdd).getAllByRole('listitem');
    expect(items).toHaveLength(15);
    expect(items.map((li) => li.getAttribute('data-step')).slice(4, 7)).toEqual(['PDD-E', 'PDD-O', 'PDD-F']);
    const o = items[5]!;
    expect(o).toHaveAttribute('data-step-slot', '0');
    expect(o).toHaveTextContent('OCustomer sign-off');
    expect(o).toHaveAttribute('title', 'PDD-O · Customer sign-off');
    expect(await seriousAxeViolations(screen.getByTestId('gantt-legend'))).toEqual([]);
  });

  it('the step-count chips show PDD-O in the served order (and without one, after N)', () => {
    const order = new Map(stepsWithAdded().map((s) => [s.step_id, s.sequence_order]));
    const { unmount } = render(
      <StepCountChips counts={{ 'PDD-F': 1, 'PDD-O': 2, 'PDD-A': 3, 'OEM-B': 1 }} week={31} order={order} />,
    );
    const chips = screen.getAllByRole('listitem');
    expect(chips.map((c) => c.getAttribute('data-step'))).toEqual(['PDD-A', 'PDD-O', 'PDD-F', 'OEM-B']);
    expect(chips[1]).toHaveAttribute('data-step-slot', '0');
    expect(chips[1]).toHaveAttribute('data-count', '2');
    unmount();
    render(<StepCountChips counts={{ 'PDD-O': 2, 'PDD-N': 1 }} week={31} />);
    expect(screen.getAllByRole('listitem').map((c) => c.getAttribute('data-step'))).toEqual(['PDD-N', 'PDD-O']);
  });

  it('sort without a served order: workflow, then A..N by slot, then added steps by letter', () => {
    expect(['OEM-O', 'PDD-P', 'PDD-O', 'PDD-N', 'OEM-A'].sort(compareStepCodes)).toEqual([
      'PDD-N',
      'PDD-O',
      'PDD-P',
      'OEM-A',
      'OEM-O',
    ]);
  });
});

describe('URL filter accepts added steps (R64-2)', () => {
  function setup(route: string, facets: GanttFacets | undefined) {
    const wrapper = ({ children }: { children: React.ReactNode }) => (
      <MemoryRouter initialEntries={[route]}>{children}</MemoryRouter>
    );
    return renderHook(() => useGanttUrlFilters(facets), { wrapper });
  }

  it('keeps step=PDD-O and step=OEM-Z without facets; still drops malformed codes', () => {
    const { result } = setup('/timeline?step=PDD-O&step=OEM-Z&step=PDD-1&step=PDD-OO', undefined);
    expect(result.current.value.currentStep).toEqual(['PDD-O', 'OEM-Z']);
  });

  it('keeps step=PDD-O when the served facets list it', () => {
    const facets: GanttFacets = {
      leaders: [],
      steps: [
        { code: 'PDD-E', name: 'Design Detailing' },
        { code: 'PDD-O', name: 'Customer sign-off' },
      ],
    };
    const { result } = setup('/timeline?step=PDD-O&step=PDD-E', facets);
    expect(result.current.value.currentStep).toEqual(['PDD-E', 'PDD-O']);
  });
});
