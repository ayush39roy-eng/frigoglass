import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { render, screen, within } from '@testing-library/react';

import { seedSession } from '@/test/session';
import { renderWithProviders } from '@/test/render';
import { seriousAxeViolations } from '@/test/axe';

import type { GanttProjectRow, GanttStepRow } from '../api/types';
import { stepStatusLabels } from '../lib/gantt-status-labels';
import { makeWeekScale, weekToX } from '../lib/gantt-coordinates';
import { stepBarTitle } from '../lib/step-row-text';
import { P13_GANTT_ROW_DEFAULTS, P40_GANTT_STEP_PIN_DEFAULTS } from '../test-fixtures';
import { GanttHatchDefs, PASSED_MARKER_WIDTH } from './gantt-bars';
import { StepRowBadges } from './gantt-badges';
import { GanttLegend } from './gantt-legend';
import { GanttProjectLine } from './gantt-project-line';
import { StepBarGraphic, StepLeftCell } from './gantt-step-row';
import { StepPinCell } from './step-pin-cell';
import { StepPinEditProvider, type StepPinEditApi } from '../hooks/use-step-pin-edit';

/** P63 (ADR 0072, API_CONTRACT_P63 §2): a passed step on the Timeline. */
const scale = makeWeekScale('weeks');
const PASSED_TEXT = 'Passed (not recorded) — the project has already moved past this step';

function step(over: Partial<GanttStepRow> = {}): GanttStepRow {
  return {
    step_id: 'PDD-H',
    step_name: 'Prototype build',
    kind: 'design',
    sequence_order: 8,
    skipped: false,
    status: 'Not Started',
    percent_complete: 0,
    duration_weeks: 0,
    planned_start_week: 41,
    planned_end_week: 41,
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
    gap_weeks: -4,
    own_effort: false,
    predecessor_ids: [],
    ...P40_GANTT_STEP_PIN_DEFAULTS,
    current_length_weeks: 4,
    passed: true,
    ...over,
  };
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

function renderBar(s: GanttStepRow) {
  return render(
    <svg>
      <GanttHatchDefs />
      <StepBarGraphic project={project([s])} step={s} scale={scale} height={24} />
    </svg>,
  );
}

describe('Gantt passed steps (P63)', () => {
  beforeEach(() => {
    seedSession({});
  });
  afterEach(() => {
    seedSession(null);
  });

  it('draws a small hatched marker at the marker week, not a 1-week bar', () => {
    const { container } = renderBar(step());
    expect(container.querySelector('rect[data-bar="planned"]')).toBeNull();
    const marker = screen.getByTestId('gantt-passed-marker');
    expect(marker).toHaveAttribute('data-week', '41');
    expect(marker).toHaveAttribute('role', 'img');
    expect(marker.getAttribute('aria-label')).toContain(PASSED_TEXT);
    const rect = container.querySelector('rect[data-bar="passed"]');
    expect(rect).toHaveAttribute('x', String(weekToX(41, scale)));
    expect(Number(rect?.getAttribute('width'))).toBeLessThanOrEqual(PASSED_MARKER_WIDTH);
    expect(Number(rect?.getAttribute('width'))).toBeLessThan(scale.weekWidthPx + 1);
    expect(rect?.getAttribute('fill')).toBe('url(#gantt-passed-pattern)');
    expect(container.querySelector('#gantt-passed-pattern')).toBeTruthy();
  });

  it('tooltip names the status and the marker week with its year, no week count', () => {
    const title = stepBarTitle(step(), { startWeek: 41, endWeek: 41 }, null);
    expect(title).toBe(`Prototype build · ${PASSED_TEXT} · marker W41 '26`);
    expect(title).not.toMatch(/wks? of work|planned W/);
    // Absolute week 67 is W15 of 2027 (P62 year format kept).
    expect(stepBarTitle(step({ planned_start_week: 67, planned_end_week: 67 }), null, null)).toContain("marker W15 '27");
  });

  it('a marker off the axis draws nothing', () => {
    const { container } = renderBar(step({ planned_start_week: 500, planned_end_week: 500 }));
    expect(container.querySelector('[data-testid="gantt-passed-marker"]')).toBeNull();
  });

  it('left cell: "Passed" instead of weeks, no gap chip; status chip and labels say Passed', () => {
    render(<StepLeftCell step={step()} />);
    const word = screen.getByTestId('gantt-step-passed');
    expect(word).toHaveTextContent('Passed');
    expect(word).toHaveAttribute('title', PASSED_TEXT);
    expect(screen.queryByTestId('step-gap-chip')).toBeNull();
    expect(stepStatusLabels(step())).toEqual(['Passed (not recorded)']);
    expect(stepStatusLabels(step({ passed: false }))).toEqual([]);
    render(<StepRowBadges step={step()} />);
    expect(screen.getByTestId('passed-chip')).toHaveAttribute('title', PASSED_TEXT);
  });

  it('pin cell: the word "Passed" replaces the week boxes; a pinned passed step keeps them', () => {
    const api: StepPinEditApi = {
      minWeek: 40,
      maxWeek: 52,
      drafts: new Map(),
      serverErrors: new Map(),
      locked: false,
      setStart: () => undefined,
      setEnd: () => undefined,
      clear: () => undefined,
    };
    const s = step();
    const { unmount } = render(
      <StepPinEditProvider value={api}>
        <StepPinCell project={project([s])} step={s} />
      </StepPinEditProvider>,
    );
    expect(screen.getByTestId('step-pin-passed')).toHaveTextContent('Passed');
    expect(screen.queryByTestId('step-pin-start')).toBeNull();
    unmount();
    const pinned = step({ manual_start_week: 44, manual_end_week: 47 });
    render(
      <StepPinEditProvider value={api}>
        <StepPinCell project={project([pinned])} step={pinned} />
      </StepPinEditProvider>,
    );
    expect(screen.queryByTestId('step-pin-passed')).toBeNull();
    expect(screen.getByTestId('step-pin-start')).toBeInTheDocument();
  });

  it('narrow layout shows the "Passed" word, not a warning flag', () => {
    render(<StepLeftCell step={step()} narrow />);
    expect(screen.getByTestId('gantt-step-passed')).toBeInTheDocument();
    expect(screen.queryByTestId('gantt-step-flag')).toBeNull();
  });

  it('a non-passed step is unchanged', () => {
    const s = step({ passed: false, duration_weeks: 4, planned_start_week: 30, planned_end_week: 33, gap_weeks: 0 });
    const { container } = renderBar(s);
    expect(container.querySelector('rect[data-bar="planned"]')).toBeTruthy();
    expect(container.querySelector('[data-testid="gantt-passed-marker"]')).toBeNull();
    render(<StepLeftCell step={s} />);
    expect(screen.queryByTestId('gantt-step-passed')).toBeNull();
  });

  it('the project line draws no segment for a passed step', () => {
    const live = step({ step_id: 'PDD-J', step_name: 'Pre-Production', sequence_order: 10, passed: false, planned_start_week: 41, planned_end_week: 44, duration_weeks: 4 });
    const p = project([step(), live]);
    const { container } = render(
      <svg>
        <GanttProjectLine
          project={p}
          scale={scale}
          rowHeight={30}
          planned={{ startWeek: 41, endWeek: 44 }}
          plannedEndWeek={44}
          delayedEndWeek={null}
          title="line"
        />
      </svg>,
    );
    expect(container.querySelector('rect[data-step="PDD-H"]')).toBeNull();
    expect(container.querySelector('rect[data-step="PDD-J"]')).toBeTruthy();
  });

  it('legend has a passed entry; marker, row and legend are axe clean', async () => {
    const s = step();
    const { container } = renderWithProviders(
      <div>
        <GanttLegend rows={[project([s])]} />
        <StepLeftCell step={s} />
        <StepRowBadges step={s} />
        <svg width={800} height={24}>
          <GanttHatchDefs />
          <StepBarGraphic project={project([s])} step={s} scale={scale} height={24} />
        </svg>
      </div>,
    );
    expect(within(container).getByTestId('gantt-legend-passed')).toHaveTextContent(
      'Passed (not recorded) — the project has already moved past this step; books nothing',
    );
    expect(await seriousAxeViolations(container)).toEqual([]);
  });
});
