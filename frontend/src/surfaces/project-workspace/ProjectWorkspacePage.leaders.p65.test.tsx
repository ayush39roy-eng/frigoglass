import { beforeEach, describe, expect, it, vi } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { Route, Routes } from 'react-router-dom';

import type { ProjectLeadersResponse } from '@/lib/api/project-leaders';
import { renderWithProviders } from '@/test/render';

import type { WorkspaceResponse } from './api/types';
import { LEADERS_COPY } from './lib/leaders-copy';
import { workspaceFixture } from './test-fixtures';

/**
 * P64-T05 / P65-T05 joint gate (qa-inspector): a leader schedule round trip through the real
 * Project Workspace page (ADR 0074 R65-1 / R65-3), with only the HTTP edge mocked.
 *
 * Super Admin opens a project with one leader → "Add a leader schedule" → hands over to a second
 * leader → Save. The PUT carries the whole list, sorted, with `base_version` null; the page then
 * re-reads the stored schedule AND the workspace, so the header names the server's current leader
 * (R65-3), the read table marks it "Current", and the Details edit's single-leader picker is
 * locked by the served `has_leader_schedule` flag (R65-1).
 */

const api = vi.hoisted(() => ({
  fetchWorkspace: vi.fn(),
  patchStage: vi.fn(),
  recalculate: vi.fn(),
  fetchActivity: vi.fn(),
  searchMentions: vi.fn(),
}));
vi.mock('./api/workspace-api', () => ({
  fetchWorkspace: (...a: unknown[]) => api.fetchWorkspace(...a),
  patchStage: (...a: unknown[]) => api.patchStage(...a),
  recalculate: (...a: unknown[]) => api.recalculate(...a),
  uploadFile: vi.fn(),
  patchFile: vi.fn(),
  createComment: vi.fn(),
  editComment: vi.fn(),
  deleteComment: vi.fn(),
  fetchActivity: (...a: unknown[]) => api.fetchActivity(...a),
  searchMentions: (...a: unknown[]) => api.searchMentions(...a),
  downloadFile: vi.fn(),
  askAgent: vi.fn(),
  retryUnlessAuth: () => false,
}));
vi.mock('@/lib/api/sse', () => ({ streamSolverProgress: vi.fn() }));
vi.mock('@/lib/api/reference', () => ({
  useHubs: () => ({
    data: [{ id: 'hub-in', name: 'PD-India', lab_region: 'India', is_oem: false, capacity_hub_id: null, capacity_hub_name: null }],
  }),
  useCategoriesForHub: () => ({ data: undefined, options: ['A+', 'A', 'B', 'C'] }),
}));
vi.mock('@/surfaces/registration/hooks/use-registration', () => ({
  useEngineerOptions: () => ({
    data: [
      { id: 'eng-1', name: 'Anna Ioannou', hub_id: 'hub-in' },
      { id: 'eng-ben', name: 'Ben Rao', hub_id: 'hub-in' },
    ],
    isPending: false,
  }),
}));
const http = vi.hoisted(() => ({ get: vi.fn(), send: vi.fn() }));
vi.mock('@/lib/api/client', async () => {
  const actual = await vi.importActual<typeof import('@/lib/api/client')>('@/lib/api/client');
  return {
    ...actual,
    apiGet: (...a: unknown[]) => http.get(...a),
    apiSend: (...a: unknown[]) => http.send(...a),
  };
});

import ProjectWorkspacePage from './ProjectWorkspacePage';

vi.setConfig({ testTimeout: 30_000 });

const never = () => new Promise<never>(() => undefined);

function workspace(over: { leader: string; name: string; scheduled: boolean }): WorkspaceResponse {
  const ws = workspaceFixture();
  return {
    ...ws,
    project: {
      ...ws.project,
      leader_engineer_id: over.leader,
      leader_engineer_name: over.name,
      has_leader_schedule: over.scheduled,
    },
  };
}

const EMPTY: ProjectLeadersResponse = { project_id: 'p-1', current_leader_engineer_id: 'eng-1', version: null, rows: [] };
const SAVED: ProjectLeadersResponse = {
  project_id: 'p-1',
  current_leader_engineer_id: 'eng-ben',
  version: 'v1',
  rows: [
    { engineer_id: 'eng-1', engineer_name: 'Anna Ioannou', engineer_active: true, from_week: 20, to_week: 30, time_pct: 100 },
    { engineer_id: 'eng-ben', engineer_name: 'Ben Rao', engineer_active: true, from_week: 31, to_week: null, time_pct: 80 },
  ],
};

let leaders: ProjectLeadersResponse;

beforeEach(() => {
  vi.clearAllMocks();
  leaders = EMPTY;
  api.fetchWorkspace.mockResolvedValue(workspace({ leader: 'eng-1', name: 'Anna Ioannou', scheduled: false }));
  api.searchMentions.mockResolvedValue([]);
  api.fetchActivity.mockImplementation(never);
  http.get.mockImplementation((path: string) => (path === '/projects/p-1/leaders' ? Promise.resolve(leaders) : never()));
});

describe('Workspace — leader schedule round trip (R65-1, R65-3)', () => {
  it('adds a schedule, saves the whole list, and the page re-reads the stored schedule and the current leader', async () => {
    const user = userEvent.setup();
    renderWithProviders(
      <Routes>
        <Route path="*" element={<ProjectWorkspacePage />} />
      </Routes>,
      { route: '/projects/p-1' },
    );
    const section = await screen.findByTestId('leaders-section');
    expect(await within(section).findByTestId('leaders-single')).toHaveTextContent('One leader: Anna Ioannou');
    expect(screen.getByTestId('workspace-header')).toHaveTextContent('Leader: Anna Ioannou');

    await user.click(within(section).getByRole('button', { name: LEADERS_COPY.addSchedule }));
    // Defaults: the current leader, the current week (31), open.
    expect(within(section).getByLabelText('Leader 1')).toHaveValue('eng-1');
    expect(within(section).getByRole('spinbutton', { name: 'From week, leader 1' })).toHaveValue(31);
    await user.click(within(section).getByRole('button', { name: LEADERS_COPY.addRow }));
    const from1 = within(section).getByRole('spinbutton', { name: 'From week, leader 1' });
    await user.clear(from1);
    await user.type(from1, '20');
    const to1 = within(section).getByRole('spinbutton', { name: 'To week, leader 1' });
    await user.clear(to1);
    await user.type(to1, '30');
    await user.selectOptions(within(section).getByLabelText('Leader 2'), 'eng-ben');
    const from2 = within(section).getByRole('spinbutton', { name: 'From week, leader 2' });
    await user.clear(from2);
    await user.type(from2, '31');
    const pct2 = within(section).getByRole('spinbutton', { name: '% of time, leader 2' });
    await user.clear(pct2);
    await user.type(pct2, '80');

    // The server stores it; every later read sees the new state.
    http.send.mockImplementation(() => {
      leaders = SAVED;
      api.fetchWorkspace.mockResolvedValue(workspace({ leader: 'eng-ben', name: 'Ben Rao', scheduled: true }));
      return Promise.resolve(SAVED);
    });
    const workspaceReads = api.fetchWorkspace.mock.calls.length;
    await user.click(within(section).getByRole('button', { name: LEADERS_COPY.save }));

    await waitFor(() => expect(http.send).toHaveBeenCalledTimes(1));
    expect(http.send).toHaveBeenCalledWith('PUT', '/projects/p-1/leaders', {
      base_version: null,
      rows: [
        { engineer_id: 'eng-1', from_week: 20, to_week: 30, time_pct: 100 },
        { engineer_id: 'eng-ben', from_week: 31, to_week: null, time_pct: 80 },
      ],
    });
    expect(await within(section).findByTestId('leaders-notice')).toHaveTextContent(LEADERS_COPY.saved);
    const table = await within(section).findByTestId('leaders-read');
    const rows = within(table).getAllByRole('row');
    expect(rows[1]).toHaveTextContent('Anna Ioannou');
    expect(rows[2]).toHaveTextContent('Ben Rao');
    expect(rows[2]).toHaveTextContent('Current');
    expect(rows[2]).toHaveTextContent('Open');
    expect(rows[2]).toHaveTextContent('80%');

    // The workspace is re-read: the header names the server's current leader (R65-3).
    await waitFor(() => expect(api.fetchWorkspace.mock.calls.length).toBeGreaterThan(workspaceReads));
    await waitFor(() => expect(screen.getByTestId('workspace-header')).toHaveTextContent('Leader: Ben Rao'));

    // R65-1: the Details edit's single-leader picker is now locked by the served flag.
    await user.click(screen.getByRole('button', { name: 'Edit details' }));
    expect(await screen.findByTestId('reg-leader-schedule-lock')).toHaveTextContent('Set by the leader schedule');
    expect(within(screen.getByTestId('reg-leader-schedule-lock')).getByRole('link', { name: 'See the leaders' })).toHaveAttribute(
      'href',
      '/projects/p-1#leaders',
    );
  });
});
