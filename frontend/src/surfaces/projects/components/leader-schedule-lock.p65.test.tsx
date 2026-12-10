import { beforeEach, describe, expect, it, vi } from 'vitest';
import { screen } from '@testing-library/react';

import { renderWithProviders } from '@/test/render';
import { seriousAxeViolations } from '@/test/axe';
import { API_ERROR_MESSAGES, apiErrorMessage } from '@/lib/api/error-messages';
import { LEADER_SCHEDULE_LOCK_HINT } from '@/lib/api/project-leaders';
import type { Hub } from '@/lib/api/reference';
import type { ProjectRead } from '@/surfaces/registration/api/types';

const http = { get: vi.fn() };
vi.mock('@/lib/api/client', async () => {
  const actual = await vi.importActual<typeof import('@/lib/api/client')>('@/lib/api/client');
  return { ...actual, apiGet: (...a: unknown[]) => http.get(...a) };
});
vi.mock('@/surfaces/registration/hooks/use-registration', () => ({
  useEngineerOptions: () => ({ data: [{ id: 'eng-anna', name: 'Anna Ioannou', hub_id: 'h-gr' }], isPending: false }),
}));

import { ApiError } from '@/lib/api/client';
import { ProjectForm } from '@/surfaces/registration/components/project-form';
import { registerRowErrorText } from '../api/register-edits';
import { groupPopupErrors } from '../lib/popup-errors';
import { RegisterLeaderSelect } from './register-leader-cell';
import { RegisterPopupSection } from './register-popup-section';

/*
 * P65-T04 (ADR 0074, R65-1): where the single leader is edited today
 * (registration form, register popup, register row), a project with a leader
 * schedule shows the leader locked with "Set by the leader schedule". The
 * server's LEADER_* codes map to readable text everywhere.
 */
vi.setConfig({ testTimeout: 30_000 });

/** No leader-schedule request may be made: the lock reads the served flag. */
function noLeadersGet() {
  return http.get.mock.calls.filter((c) => String(c[0]).endsWith('/leaders'));
}

const hubs: Hub[] = [{ id: 'h-gr', name: 'R&D-Greece', lab_region: 'Greece', is_oem: false, capacity_hub_id: null, capacity_hub_name: null }];

function project(hasSchedule = false): ProjectRead {
  return {
    has_leader_schedule: hasSchedule,
    priority_applicable: true,
    id: 'p-1', name: 'Cooler X', external_code: null, hub_id: 'h-gr', leader_engineer_id: 'eng-anna',
    leader_is_provisional: false, category: 'B', type: 'RC', priority: 'P2', status: 'In Queue', frozen: false,
    actual_start_week: 10, actual_end_week: null, delay_weeks: 0, reg_year: 2026, carry_over: false, comments: null, customer_name: null,
    tcogs_eur: null, selling_price_eur: null, gross_margin_pct: null, capex_keur: null, rm_savings_keur: null,
    target_end_week: null, certification_testing_required: true, estimated_design_weeks: null, estimated_lab_weeks: null, design_effort_weeks: null, lab_effort_weeks: null, safety_lab_weeks: null, actual_design_weeks: null, actual_testing_weeks: null, safety_certification_required: false, capacity_flag: false,
    plant: null, requesting_department: null, product_type: null, scoring_tags: [], tag_dimension_keys: [],
    schedule_stale: false, workflow_id: 'PDD', created_at: '', updated_at: '', band_rank: null, band_size: null, hub_rank: null, hub_band_size: null,
  } as ProjectRead;
}

beforeEach(() => {
  http.get.mockReset();
  http.get.mockRejectedValue(new Error('unmocked'));
});

describe('registration form leader (R65-1)', () => {
  it('is locked with the hint and a link to the Leaders section when a schedule exists', async () => {
    renderWithProviders(<ProjectForm mode="edit" project={project(true)} hubs={hubs} variant="inline" onOpenChange={vi.fn()} onSubmit={vi.fn()} />);
    const hint = await screen.findByTestId('reg-leader-schedule-lock');
    expect(hint).toHaveTextContent(LEADER_SCHEDULE_LOCK_HINT);
    expect(screen.getByRole('link', { name: 'See the leaders' })).toHaveAttribute('href', '/projects/p-1#leaders');
    expect(screen.getByRole('combobox', { name: /^Leader/ })).toBeDisabled();
    expect(noLeadersGet()).toEqual([]);
  });

  it('stays editable without a schedule', () => {
    renderWithProviders(<ProjectForm mode="edit" project={project()} hubs={hubs} variant="inline" onOpenChange={vi.fn()} onSubmit={vi.fn()} />);
    expect(noLeadersGet()).toEqual([]);
    expect(screen.queryByTestId('reg-leader-schedule-lock')).not.toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: /^Leader/ })).toBeEnabled();
  });
});

describe('register row leader (R65-1)', () => {
  it('is disabled with the hint when the row says the project has a schedule', () => {
    renderWithProviders(
      <RegisterLeaderSelect
        locked
        value="eng-anna"
        servedId="eng-anna"
        servedName="Anna Ioannou"
        options={[{ id: 'eng-anna', name: 'Anna Ioannou', hub_id: 'h-gr' }]}
        loading={false}
        changed={false}
        label="Cooler X"
        onChange={vi.fn()}
      />,
    );
    expect(screen.getByTestId('register-leader-schedule-lock')).toHaveTextContent(LEADER_SCHEDULE_LOCK_HINT);
    expect(screen.getByTestId('leader-select')).toBeDisabled();
    expect(http.get).not.toHaveBeenCalled();
  });

  it('is editable without a schedule', () => {
    renderWithProviders(
      <RegisterLeaderSelect
        locked={false}
        value="eng-anna"
        servedId="eng-anna"
        servedName="Anna Ioannou"
        options={[]}
        loading={false}
        changed={false}
        label="Cooler X"
        onChange={vi.fn()}
      />,
    );
    expect(screen.getByTestId('leader-select')).toBeEnabled();
    expect(screen.queryByTestId('register-leader-schedule-lock')).not.toBeInTheDocument();
  });
});

describe('register popup leader (R65-1)', () => {
  it('is disabled with the hint and link when the caller passes the schedule lock; no a11y violations', async () => {
    const { container } = renderWithProviders(
      <RegisterPopupSection
        base={{
          status: 'In Queue',
          hub_id: 'h-gr',
          leader_engineer_id: 'eng-anna',
          actual_start_week: null,
          actual_end_week: null,
          design_effort_weeks: null,
          lab_effort_weeks: null,
          certification_testing_required: true,
          current_step_code: null,
          excluded: {},
        }}
        draft={{}}
        onDraft={vi.fn()}
        steps={{ data: undefined, isPending: true, isError: false, refetch: vi.fn() }}
        hubs={hubs}
        calculated={{ design: null, lab: null }}
        endWeek={null}
        errors={[]}
        leaderSchedule={{ href: '/projects/p-1#leaders' }}
      />,
    );
    expect(screen.getByTestId('popup-leader-schedule-lock')).toHaveTextContent(LEADER_SCHEDULE_LOCK_HINT);
    expect(screen.getByLabelText('Leader')).toBeDisabled();
    expect(await seriousAxeViolations(container)).toEqual([]);
  });
});

describe('LEADER_* error mapping', () => {
  it('maps every P65 code in apiErrorMessage', () => {
    for (const code of [
      'LEADER_SCHEDULE_SET',
      'LEADER_RANGES_OVERLAP',
      'LEADER_OPEN_NOT_LAST',
      'LEADER_BAD_RANGE',
      'LEADER_INACTIVE',
      'LEADER_UNKNOWN',
      'LEADER_TOO_MANY',
    ]) {
      const text = apiErrorMessage(new ApiError(422, 'x', 'server text', code), 'fallback');
      expect(text).toBe(API_ERROR_MESSAGES[code]);
      expect(text).not.toBe('server text');
    }
    expect(API_ERROR_MESSAGES.LEADER_SCHEDULE_SET).toMatch(/leader schedule/);
  });

  it('a register row LEADER_SCHEDULE_SET reads clearly and lands on the popup Leader field', () => {
    const err = { project_id: 'p-1', code: 'LEADER_SCHEDULE_SET', message: 'raw' };
    expect(registerRowErrorText(err)).toMatch(/leader schedule/);
    const grouped = groupPopupErrors([err], { exclusionsChanged: false, currentChanged: false });
    expect(grouped.byTarget.leader_engineer_id).toHaveLength(1);
    expect(grouped.general).toEqual([]);
  });
});
