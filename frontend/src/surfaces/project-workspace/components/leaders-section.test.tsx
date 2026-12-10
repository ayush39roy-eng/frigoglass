import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClientProvider, type QueryClient } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

import { ThemeProvider } from '@/components/theme/theme-provider';
import { TooltipProvider } from '@/components/ui/tooltip';
import { API_ERROR_MESSAGES } from '@/lib/api/error-messages';
import type { ProjectLeadersResponse } from '@/lib/api/project-leaders';
import { createQueryClient } from '@/lib/query-client';
import { seriousAxeViolations } from '@/test/axe';
import { ROLE_MATRIX } from '@/test/roles';
import { seedSession } from '@/test/session';

const http = { get: vi.fn(), send: vi.fn() };
vi.mock('@/lib/api/client', async () => {
  const actual = await vi.importActual<typeof import('@/lib/api/client')>('@/lib/api/client');
  return {
    ...actual,
    apiGet: (...a: unknown[]) => http.get(...a),
    apiSend: (...a: unknown[]) => http.send(...a),
  };
});
vi.mock('@/surfaces/registration/hooks/use-registration', () => ({
  useEngineerOptions: () => ({
    data: [
      { id: 'eng-anna', name: 'Anna Ioannou', hub_id: 'hub-in' },
      { id: 'eng-ben', name: 'Ben Rao', hub_id: 'hub-in' },
      { id: 'eng-cleo', name: 'Cleo Pop', hub_id: 'hub-in' },
    ],
    isPending: false,
  }),
}));

import { ApiError } from '@/lib/api/client';

import { LEADERS_COPY } from '../lib/leaders-copy';
import { LeadersSection } from './leaders-section';

/*
 * P65-T04 (ADR 0074, R65-1…R65-3, R65-7): the project page's Leaders section.
 * Super Admin edits the whole list (PUT with base_version); every other role
 * reads it. Client checks mirror the 422s; a 409 goes through the shared
 * conflict dialog; a save says "press Recalculate".
 */

const SCHEDULE: ProjectLeadersResponse = {
  project_id: 'p-1',
  current_leader_engineer_id: 'eng-anna',
  version: 'v1',
  rows: [
    { engineer_id: 'eng-anna', engineer_name: 'Anna Ioannou', engineer_active: true, from_week: 10, to_week: 14, time_pct: 100 },
    { engineer_id: 'eng-ben', engineer_name: 'Ben Rao', engineer_active: true, from_week: 15, to_week: null, time_pct: 60 },
  ],
};
const EMPTY: ProjectLeadersResponse = { project_id: 'p-1', current_leader_engineer_id: 'eng-anna', version: null, rows: [] };

let client: QueryClient;

function renderSection(role: 'Super Admin' | 'Admin' | 'Engineer' = 'Super Admin') {
  seedSession({ roles: [role], permissions: ROLE_MATRIX[role] });
  client = createQueryClient();
  const ui = (
    <ThemeProvider defaultPreference="light">
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <TooltipProvider>
            <LeadersSection projectId="p-1" hubId="hub-in" currentLeaderId="eng-anna" currentLeaderName="Anna Ioannou" />
          </TooltipProvider>
        </MemoryRouter>
      </QueryClientProvider>
    </ThemeProvider>
  );
  return render(ui);
}

beforeEach(() => {
  http.get.mockReset();
  http.send.mockReset();
});
afterEach(() => {
  vi.restoreAllMocks();
});

describe('LeadersSection — read', () => {
  it('shows the help text and the served schedule; an Admin cannot edit (read-only)', async () => {
    http.get.mockResolvedValue(SCHEDULE);
    renderSection('Admin');
    const table = await screen.findByTestId('leaders-read');
    expect(http.get).toHaveBeenCalledWith('/projects/p-1/leaders', expect.anything());
    expect(screen.getByText(LEADERS_COPY.help)).toBeInTheDocument();
    const rows = within(table).getAllByRole('row');
    expect(rows[1]).toHaveTextContent('Anna Ioannou');
    expect(rows[1]).toHaveTextContent('Current');
    expect(rows[1]).toHaveTextContent('100%');
    expect(rows[2]).toHaveTextContent('Ben Rao');
    expect(rows[2]).toHaveTextContent('Open');
    expect(rows[2]).toHaveTextContent('60%');
    expect(screen.queryByRole('button', { name: LEADERS_COPY.edit })).not.toBeInTheDocument();
    expect(screen.getByText(LEADERS_COPY.readOnly)).toBeInTheDocument();
    expect(await seriousAxeViolations(screen.getByTestId('leaders-section'))).toEqual([]);
  });

  it('with no rows shows "One leader"; only a Super Admin gets "Add a leader schedule"', async () => {
    http.get.mockResolvedValue(EMPTY);
    const { unmount } = renderSection('Admin');
    expect(await screen.findByTestId('leaders-single')).toHaveTextContent('One leader: Anna Ioannou');
    expect(screen.queryByRole('button', { name: LEADERS_COPY.addSchedule })).not.toBeInTheDocument();
    unmount();
    renderSection('Super Admin');
    expect(await screen.findByRole('button', { name: LEADERS_COPY.addSchedule })).toBeInTheDocument();
  });

  it('marks an inactive leader', async () => {
    http.get.mockResolvedValue({
      ...SCHEDULE,
      rows: [{ ...SCHEDULE.rows[0], engineer_active: false }],
    });
    renderSection('Engineer');
    expect(await screen.findByTestId('inactive-tag')).toBeInTheDocument();
  });
});

describe('LeadersSection — Super Admin edit', () => {
  it('validates client-side (overlap, bad %) before any PUT, then saves the sorted list with base_version', async () => {
    const user = userEvent.setup();
    http.get.mockResolvedValue(SCHEDULE);
    renderSection();
    await user.click(await screen.findByRole('button', { name: LEADERS_COPY.edit }));
    const invalidate = vi.spyOn(client, 'invalidateQueries');

    // Ben now starts in Anna's weeks, and % is out of range.
    const from2 = screen.getByRole('spinbutton', { name: 'From week, leader 2' });
    await user.clear(from2);
    await user.type(from2, '12');
    const pct2 = screen.getByRole('spinbutton', { name: '% of time, leader 2' });
    await user.clear(pct2);
    await user.type(pct2, '120');
    await user.click(screen.getByRole('button', { name: LEADERS_COPY.save }));

    expect(http.send).not.toHaveBeenCalled();
    expect(screen.getByTestId('leaders-error')).toHaveTextContent(LEADERS_COPY.fixErrors);
    const errors = screen.getAllByTestId('leader-row-error').map((e) => e.textContent);
    expect(errors.join(' ')).toMatch(/overlap/);
    expect(errors.join(' ')).toMatch(/1 to 100/);
    expect(from2).toHaveAttribute('aria-invalid', 'true');
    expect(await seriousAxeViolations(screen.getByTestId('leaders-section'))).toEqual([]);

    await user.clear(from2);
    await user.type(from2, '15');
    await user.clear(pct2);
    await user.type(pct2, '50');
    // A third leader: the open row closes, Ben ends W20, Cleo from W21.
    await user.click(screen.getByRole('button', { name: LEADERS_COPY.addRow }));
    const to2 = screen.getByRole('spinbutton', { name: 'To week, leader 2' });
    await user.type(to2, '20');
    await user.selectOptions(screen.getByLabelText('Leader 3'), 'eng-cleo');
    await user.type(screen.getByRole('spinbutton', { name: 'From week, leader 3' }), '21');

    const saved: ProjectLeadersResponse = {
      ...SCHEDULE,
      version: 'v2',
      rows: [
        SCHEDULE.rows[0]!,
        { ...SCHEDULE.rows[1]!, to_week: 20, time_pct: 50 },
        { engineer_id: 'eng-cleo', engineer_name: 'Cleo Pop', engineer_active: true, from_week: 21, to_week: null, time_pct: 100 },
      ],
    };
    http.send.mockResolvedValue(saved);
    http.get.mockResolvedValue(saved); // the refetch after the save reads the stored list
    await user.click(screen.getByRole('button', { name: LEADERS_COPY.save }));

    await waitFor(() => expect(http.send).toHaveBeenCalledTimes(1));
    expect(http.send).toHaveBeenCalledWith('PUT', '/projects/p-1/leaders', {
      base_version: 'v1',
      rows: [
        { engineer_id: 'eng-anna', from_week: 10, to_week: 14, time_pct: 100 },
        { engineer_id: 'eng-ben', from_week: 15, to_week: 20, time_pct: 50 },
        { engineer_id: 'eng-cleo', from_week: 21, to_week: null, time_pct: 100 },
      ],
    });
    expect(await screen.findByTestId('leaders-notice')).toHaveTextContent(LEADERS_COPY.saved);
    expect(screen.getByTestId('leaders-read')).toHaveTextContent('Cleo Pop');
    const keys = invalidate.mock.calls.map((c) => JSON.stringify(c[0]?.queryKey));
    expect(keys).toContain(JSON.stringify(['projects', 'workspace', 'p-1']));
    expect(keys).toContain(JSON.stringify(['gantt']));
    expect(keys).toContain(JSON.stringify(['schedule-runs', 'freshness']));
  });

  it('only the last row offers Open', async () => {
    const user = userEvent.setup();
    http.get.mockResolvedValue(SCHEDULE);
    renderSection();
    await user.click(await screen.findByRole('button', { name: LEADERS_COPY.edit }));
    const rows = screen.getAllByTestId('leaders-edit-row');
    expect(within(rows[0]!).queryByRole('checkbox', { name: 'Open-ended' })).not.toBeInTheDocument();
    expect(within(rows[1]!).getByRole('checkbox', { name: 'Open-ended' })).toBeChecked();
  });

  it('"Add a leader schedule" starts from the current leader at the current week, open', async () => {
    const user = userEvent.setup();
    http.get.mockResolvedValue(EMPTY);
    http.send.mockResolvedValue({ ...EMPTY, version: 'v1', rows: [{ ...SCHEDULE.rows[0]!, from_week: 31, to_week: null }] });
    renderSection();
    await user.click(await screen.findByRole('button', { name: LEADERS_COPY.addSchedule }));
    expect(screen.getByLabelText('Leader 1')).toHaveValue('eng-anna');
    await user.click(screen.getByRole('button', { name: LEADERS_COPY.save }));
    await waitFor(() =>
      expect(http.send).toHaveBeenCalledWith('PUT', '/projects/p-1/leaders', {
        base_version: null,
        rows: [{ engineer_id: 'eng-anna', from_week: 31, to_week: null, time_pct: 100 }],
      }),
    );
  });

  it('removing every row sends an empty list (back to one leader)', async () => {
    const user = userEvent.setup();
    http.get.mockResolvedValue(SCHEDULE);
    http.send.mockResolvedValue(EMPTY);
    renderSection();
    await user.click(await screen.findByRole('button', { name: LEADERS_COPY.edit }));
    http.get.mockResolvedValue(EMPTY);
    await user.click(screen.getByRole('button', { name: 'Remove leader 2' }));
    await user.click(screen.getByRole('button', { name: 'Remove leader 1' }));
    expect(screen.getByText(LEADERS_COPY.emptyList)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: LEADERS_COPY.save }));
    await waitFor(() => expect(http.send).toHaveBeenCalledWith('PUT', '/projects/p-1/leaders', { base_version: 'v1', rows: [] }));
    expect(await screen.findByTestId('leaders-single')).toBeInTheDocument();
  });

  it('maps a server 422 code to its message and keeps the editor open', async () => {
    const user = userEvent.setup();
    http.get.mockResolvedValue(SCHEDULE);
    http.send.mockRejectedValue(new ApiError(422, 'x', 'overlap', 'LEADER_RANGES_OVERLAP'));
    renderSection();
    await user.click(await screen.findByRole('button', { name: LEADERS_COPY.edit }));
    await user.click(screen.getByRole('button', { name: LEADERS_COPY.save }));
    expect(await screen.findByTestId('leaders-error')).toHaveTextContent(API_ERROR_MESSAGES.LEADER_RANGES_OVERLAP!);
    expect(screen.getByTestId('leaders-edit')).toBeInTheDocument();
  });

  it('409 EDIT_CONFLICT (leaders + version, as the project PATCH): "Keep mine" resends with the served version', async () => {
    const user = userEvent.setup();
    http.get.mockResolvedValue(SCHEDULE);
    const conflict = new ApiError(409, 'conflict', 'changed', 'EDIT_CONFLICT', undefined, {
      detail: 'changed',
      code: 'EDIT_CONFLICT',
      conflicts: [
        {
          entity: 'project',
          id: 'p-1',
          label: 'Cooler X',
          field: 'leaders',
          your_value: null,
          current_value: [{ engineer_name: 'Dora Lee', from_week: 10, to_week: null }],
          changed_by: 'Maria P',
          changed_at: null,
        },
        { entity: 'project', id: 'p-1', label: 'Cooler X', field: 'version', your_value: 'v1', current_value: 'v2', changed_by: 'Maria P', changed_at: null },
      ],
    });
    http.send.mockRejectedValueOnce(conflict).mockResolvedValueOnce({ ...SCHEDULE, version: 'v3' });
    renderSection();
    await user.click(await screen.findByRole('button', { name: LEADERS_COPY.edit }));
    // A re-GET would read another version: "Keep mine" must use the 409's `version` entry.
    http.get.mockResolvedValue({ ...SCHEDULE, version: 'v9' });
    const getsBefore = http.get.mock.calls.length;
    await user.click(screen.getByRole('button', { name: LEADERS_COPY.save }));

    const dialog = await screen.findByRole('dialog');
    expect(dialog).toHaveTextContent('Leader schedule');
    expect(dialog).toHaveTextContent('Dora Lee');
    expect(dialog).not.toHaveTextContent('Version'); // the version entry is not shown as a field
    expect(http.get.mock.calls.length).toBe(getsBefore);
    await user.click(within(dialog).getByRole('button', { name: 'Keep mine' }));

    await waitFor(() => expect(http.send).toHaveBeenCalledTimes(2));
    expect((http.send.mock.calls[0]?.[2] as { base_version: string }).base_version).toBe('v1');
    expect((http.send.mock.calls[1]?.[2] as { base_version: string }).base_version).toBe('v2');
    expect(await screen.findByTestId('leaders-notice')).toHaveTextContent(LEADERS_COPY.saved);
  });

  it('409 EDIT_CONFLICT: "Use theirs" closes the editor and shows the stored list', async () => {
    const user = userEvent.setup();
    http.get.mockResolvedValue(SCHEDULE);
    http.send.mockRejectedValueOnce(
      new ApiError(409, 'conflict', 'changed', 'EDIT_CONFLICT', undefined, {
        conflicts: [{ entity: 'project', id: 'p-1', label: '', field: 'version', your_value: 'v1', current_value: 'v2', changed_by: null, changed_at: null }],
      }),
    );
    renderSection();
    await user.click(await screen.findByRole('button', { name: LEADERS_COPY.edit }));
    await user.click(screen.getByRole('button', { name: LEADERS_COPY.save }));
    await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Use theirs' }));
    expect(await screen.findByTestId('leaders-notice')).toHaveTextContent(LEADERS_COPY.theirs);
    expect(screen.queryByTestId('leaders-edit')).not.toBeInTheDocument();
    expect(http.send).toHaveBeenCalledTimes(1);
  });

  it('a 403 SUPER_ADMIN_ONLY is shown with its message', async () => {
    const user = userEvent.setup();
    http.get.mockResolvedValue(SCHEDULE);
    http.send.mockRejectedValue(new ApiError(403, 'no', 'no', 'SUPER_ADMIN_ONLY'));
    renderSection();
    await user.click(await screen.findByRole('button', { name: LEADERS_COPY.edit }));
    await user.click(screen.getByRole('button', { name: LEADERS_COPY.save }));
    expect(await screen.findByTestId('leaders-error')).toHaveTextContent(API_ERROR_MESSAGES.SUPER_ADMIN_ONLY!);
  });
});

