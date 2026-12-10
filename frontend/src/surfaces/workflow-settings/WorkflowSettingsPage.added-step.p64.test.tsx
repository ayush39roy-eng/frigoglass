import { beforeEach, describe, expect, it, vi } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import axe from 'axe-core';

import { ApiError } from '@/lib/api/client';
import { renderWithProviders } from '@/test/render';

import type { CategoryTimeline, WorkflowSettings } from './api/types';
import { settingsFixture, timelineFixture } from './test-fixtures';

/**
 * P64-T05 / P65-T05 joint gate (qa-inspector), R64-11 on the Matrix: the "Effort & Timeline
 * Planning" tab of Workflow Settings, driven through the real page with the HTTP client mocked,
 * on a workflow where a Super Admin added PDD-O after E (sequence 6; F..N shifted +1, F waits
 * for E and O).
 *
 * - PDD-O is a column in `sequence_order` (after E, before F), with its own cells and Resource.
 * - Its weeks count in TOTAL (W) and the design chip.
 * - A Resource save (PUT /workflow-settings/steps/PDD) sends the WHOLE 15-step set, PDD-O and
 *   F's two predecessors included, so the server's BAD_STEP_SET check (R64 / P64-T03) passes.
 * - axe at every impact on the grid.
 */

const http = vi.hoisted(() => ({ get: vi.fn(), send: vi.fn(), sendWithHeaders: vi.fn() }));
vi.mock('@/lib/api/client', async () => {
  const actual = await vi.importActual<typeof import('@/lib/api/client')>('@/lib/api/client');
  return {
    ...actual,
    apiGet: (path: string, opts?: unknown) => http.get(path, opts),
    apiSend: (method: string, path: string, body?: unknown) => http.send(method, path, body),
    apiSendWithHeaders: (method: string, path: string, body?: unknown) => http.sendWithHeaders(method, path, body),
  };
});
vi.mock('@/lib/api/sse', () => ({ streamSolverProgress: vi.fn().mockResolvedValue({ status: 'completed' }) }));

import WorkflowSettingsPage from './WorkflowSettingsPage';

vi.setConfig({ testTimeout: 30_000 });

const never = () => new Promise<never>(() => undefined);

function withAddedStep(): WorkflowSettings {
  const s = settingsFixture();
  const pdd = s.workflows[0]!;
  pdd.steps = pdd.steps.map((st) => ({
    ...st,
    sequence_order: st.sequence_order >= 6 ? st.sequence_order + 1 : st.sequence_order,
    predecessor_ids: st.step_id === 'PDD-F' ? ['PDD-E', 'PDD-O'] : st.predecessor_ids,
  }));
  pdd.steps.push({
    step_id: 'PDD-O',
    code: 'TOOLING_REVIEW',
    name: 'Tooling review',
    kind: 'design',
    sequence_order: 6,
    predecessor_ids: ['PDD-E'],
    added: true,
  });
  s.lead_times.push({
    workflow_id: 'PDD',
    category: 'A+',
    step_id: 'PDD-O',
    weeks: 3,
    gap_weeks: 0,
    effort_weight_weeks: 0,
    lab_hold_weeks: null,
  });
  return s;
}

let settings: WorkflowSettings;
let timelines: CategoryTimeline[];

beforeEach(() => {
  vi.clearAllMocks();
  settings = withAddedStep();
  timelines = [timelineFixture('A+')];
  http.get.mockImplementation((path: string, opts?: { query?: Record<string, unknown> }) => {
    if (path === '/workflow-settings') return Promise.resolve(settings);
    if (path === '/workflow-settings/category-timelines') return Promise.resolve(opts?.query?.workflow === 'OEM' ? [] : timelines);
    if (path === '/workflow-settings/b-equivalent') return Promise.resolve([]);
    if (path === '/schedule-runs/active') return Promise.reject(new ApiError(404, 'none'));
    return never();
  });
  http.send.mockImplementation(never);
  http.sendWithHeaders.mockImplementation(() =>
    Promise.resolve({ data: settings, headers: new Headers({ 'X-Schedule-Stale-Count': '3' }) }),
  );
});

async function openMatrix() {
  const user = userEvent.setup();
  renderWithProviders(<WorkflowSettingsPage />, { route: '/settings/workflow' });
  await screen.findByTestId('matrix-row-PDD-A+');
  return user;
}

describe('Matrix — an added step (R64-11)', () => {
  it('PDD-O is a column after E and before F, with its cells, Resource and weeks in the totals', async () => {
    await openMatrix();
    const headers = screen
      .getAllByRole('columnheader')
      .map((h) => h.getAttribute('title') ?? '')
      .filter((t) => t.startsWith('PDD-'))
      .map((t) => t.split(' ')[0]);
    expect(headers).toHaveLength(15);
    expect(headers.slice(4, 7)).toEqual(['PDD-E', 'PDD-O', 'PDD-F']);
    expect(screen.getByRole('columnheader', { name: /PDD-O/ })).toHaveAttribute('title', 'PDD-O · Tooling review');
    expect(screen.getByRole('combobox', { name: 'Resource — PDD-O Tooling review' })).toHaveTextContent('Design');
    expect(within(screen.getByTestId('cell-PDD-A+-PDD-O')).getByRole('textbox')).toHaveValue('3');
    // No lead-time row for B: the cell reads 0 (the server default for a new step).
    expect(within(screen.getByTestId('cell-PDD-B-PDD-O')).getByRole('textbox')).toHaveValue('0');
    // The fixture's A+ total is 44 (D 22) without O; O adds 3 design weeks.
    const totals = screen.getByTestId('total-PDD-A+');
    expect(within(totals).getByTestId('total-weeks')).toHaveTextContent('47');
    expect(within(totals).getByTestId('total-design')).toHaveTextContent('D: 25 w');
  });

  it('a Resource save sends the whole 15-step set with PDD-O and F waiting for E and O', async () => {
    const user = await openMatrix();
    await user.click(screen.getByRole('combobox', { name: 'Resource — PDD-O Tooling review' }));
    await user.click(await screen.findByRole('option', { name: 'Other' }));
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Change resource' }));
    await user.click(screen.getByTestId('apply-to-app'));
    await waitFor(() => expect(http.sendWithHeaders).toHaveBeenCalled());
    const [method, path, body] = http.sendWithHeaders.mock.calls[0] as [
      string,
      string,
      { steps: { step_id: string; kind: string; predecessor_ids: string[] }[] },
    ];
    expect([method, path]).toEqual(['PUT', '/workflow-settings/steps/PDD']);
    expect(body.steps).toHaveLength(15);
    const byId = Object.fromEntries(body.steps.map((s) => [s.step_id, s]));
    expect(byId['PDD-O']).toMatchObject({ kind: 'elapsed', predecessor_ids: ['PDD-E'] });
    expect(byId['PDD-F']!.predecessor_ids).toEqual(['PDD-E', 'PDD-O']);
  });

  it('the grid with an added column has 0 axe violations at every impact', async () => {
    await openMatrix();
    const result = await axe.run(screen.getByTestId('matrix-scroll-PDD'), {
      rules: { 'color-contrast': { enabled: false }, region: { enabled: false } },
      resultTypes: ['violations'],
    });
    expect(result.violations.map((v) => `${v.id} (${v.impact ?? '?'})`)).toEqual([]);
  });
});
