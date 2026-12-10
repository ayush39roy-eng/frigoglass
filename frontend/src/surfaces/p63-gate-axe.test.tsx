import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { render } from '@testing-library/react';
import axe from 'axe-core';

import { renderWithProviders } from '@/test/render';
import { seedSession } from '@/test/session';

import type { GanttProjectRow, GanttStepRow } from './gantt/api/types';
import { makeWeekScale } from './gantt/lib/gantt-coordinates';
import { P13_GANTT_ROW_DEFAULTS, P40_GANTT_STEP_PIN_DEFAULTS } from './gantt/test-fixtures';
import { GanttHatchDefs } from './gantt/components/gantt-bars';
import { StepRowBadges } from './gantt/components/gantt-badges';
import { GanttLegend } from './gantt/components/gantt-legend';
import { GanttProjectLine } from './gantt/components/gantt-project-line';
import { StepBarGraphic, StepLeftCell } from './gantt/components/gantt-step-row';
import { StepPinCell } from './gantt/components/step-pin-cell';
import { StepPinEditProvider, type StepPinEditApi } from './gantt/hooks/use-step-pin-edit';

/**
 * P63-T06 (qa-inspector gate): axe over the passed-step UI (ADR 0072, API_CONTRACT_P63 §2),
 * counting EVERY impact level (minor / moderate / serious / critical), not only the serious
 * filter of `@/test/axe`. `color-contrast` is off (jsdom has no layout) and `region` off
 * (component in isolation), exactly as the shared helper.
 */
async function allAxeViolations(node: Element): Promise<string[]> {
  const result = await axe.run(node, {
    rules: { 'color-contrast': { enabled: false }, region: { enabled: false } },
    resultTypes: ['violations'],
  });
  return result.violations.map(
    (v) => `${v.id} (${v.impact ?? 'unknown'}): ${v.nodes.map((n) => n.target.join(' ')).join(', ')}`,
  );
}

const scale = makeWeekScale('weeks');
/** The 78-week horizon, so a marker in 2027 (W57 = W5 '27) is on the axis. */
const scale78 = makeWeekScale('weeks', 78);

function step(over: Partial<GanttStepRow> = {}): GanttStepRow {
  return {
    step_id: 'PDD-J',
    step_name: 'Pre-Production',
    kind: 'lab',
    sequence_order: 10,
    skipped: false,
    status: 'Not Started',
    percent_complete: 0,
    duration_weeks: 0,
    planned_start_week: 42,
    planned_end_week: 42,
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
    predecessor_ids: ['PDD-I'],
    ...P40_GANTT_STEP_PIN_DEFAULTS,
    current_length_weeks: 0,
    passed: true,
    ...over,
  };
}

function project(steps: GanttStepRow[]): GanttProjectRow {
  return {
    project_id: 'saf-11',
    project_name: 'SAF cooler 11',
    hub: 'PD-Romania',
    category: 'A',
    priority: 'P1',
    frozen: false,
    delay_weeks: 0,
    left_out: false,
    spillover: false,
    cat_not_allowed: false,
    target_end_week: null,
    expected_end_week: null,
    projected_end_week: 48,
    unconstrained_end_week: 48,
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

const PIN_API: StepPinEditApi = {
  minWeek: 40,
  maxWeek: 60,
  drafts: new Map(),
  serverErrors: new Map(),
  locked: false,
  setStart: () => undefined,
  setEnd: () => undefined,
  clear: () => undefined,
};

/** SAF-like: Pr. Pr (J) and TF-2 (K) passed by Commercialization (N) at W42; N live. */
const PR_PR = step();
const TF2 = step({ step_id: 'PDD-K', step_name: 'TF-2', kind: 'design', sequence_order: 11 });
const COMM = step({
  step_id: 'PDD-N',
  step_name: 'Commercialization',
  kind: 'elapsed',
  sequence_order: 14,
  status: 'In Progress',
  percent_complete: 30,
  duration_weeks: 7,
  planned_start_week: 42,
  planned_end_week: 48,
  actual_start_week: 42,
  passed: false,
  current_length_weeks: 7,
});
const SAF = project([PR_PR, TF2, COMM]);

describe('P63 gate axe — passed steps (all impacts)', () => {
  beforeEach(() => {
    seedSession({});
  });
  afterEach(() => {
    seedSession(null);
  });

  it('passed marker in the bar area (in-year and across the year boundary) has 0 violations', async () => {
    for (const s of [PR_PR, step({ planned_start_week: 57, planned_end_week: 57 })]) {
      const { container, unmount } = render(
        <div>
          <svg width={1600} height={24} role="img" aria-label="timeline row">
            <GanttHatchDefs />
            <StepBarGraphic project={project([s])} step={s} scale={scale78} height={24} />
          </svg>
        </div>,
      );
      expect(container.querySelector('[data-testid="gantt-passed-marker"]')).toBeTruthy();
      expect(await allAxeViolations(container)).toEqual([]);
      unmount();
    }
  });

  it('passed step row (left cell wide + narrow, status chip) has 0 violations', async () => {
    const { container } = renderWithProviders(
      <div>
        <StepLeftCell step={PR_PR} />
        <StepLeftCell step={TF2} narrow />
        <StepRowBadges step={PR_PR} />
        <StepLeftCell step={COMM} />
        <StepRowBadges step={COMM} />
      </div>,
    );
    expect(container.querySelectorAll('[data-testid="gantt-step-passed"]').length).toBe(2);
    expect(await allAxeViolations(container)).toEqual([]);
  });

  it('pin cell: "Passed" box and a pinned passed step keep 0 violations', async () => {
    const pinned = step({ manual_start_week: 44, manual_end_week: 45 });
    const { container } = render(
      <StepPinEditProvider value={PIN_API}>
        <div>
          <StepPinCell project={SAF} step={PR_PR} />
          <StepPinCell project={project([pinned])} step={pinned} />
        </div>
      </StepPinEditProvider>,
    );
    expect(container.querySelector('[data-testid="step-pin-passed"]')).toBeTruthy();
    expect(container.querySelector('[data-testid="step-pin-start"]')).toBeTruthy();
    expect(await allAxeViolations(container)).toEqual([]);
  });

  it('legend with the passed entry and a project line skipping passed steps have 0 violations', async () => {
    const { container } = renderWithProviders(
      <div>
        <GanttLegend rows={[SAF]} />
        <svg width={1600} height={30} role="img" aria-label="project line">
          <GanttHatchDefs />
          <GanttProjectLine
            project={SAF}
            scale={scale}
            rowHeight={30}
            planned={{ startWeek: 42, endWeek: 48 }}
            plannedEndWeek={48}
            delayedEndWeek={null}
            title="SAF cooler 11"
          />
        </svg>
      </div>,
    );
    expect(container.querySelector('[data-testid="gantt-legend-passed"]')).toBeTruthy();
    expect(container.querySelector('rect[data-step="PDD-J"]')).toBeNull();
    expect(container.querySelector('rect[data-step="PDD-K"]')).toBeNull();
    expect(container.querySelector('rect[data-step="PDD-N"]')).toBeTruthy();
    expect(await allAxeViolations(container)).toEqual([]);
  });
});
