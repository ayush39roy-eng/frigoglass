import { describe, expect, it, vi, beforeEach } from 'vitest';
import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import { renderWithProviders } from '@/test/render';
import { ApiError } from '@/lib/api/client';
import type { Hub } from '@/lib/api/reference';

import type { ProjectRead } from '../api/types';

const hooks = { useEngineerOptions: vi.fn() };
vi.mock('../hooks/use-registration', () => ({
  useEngineerOptions: (hubId: string | undefined) => hooks.useEngineerOptions(hubId),
}));

import { ProjectForm } from './project-form';

/**
 * P66-T05 gate (qa-inspector): every 422 code the backend can return for the
 * leader team (`backend/services/project_leaders.py`,
 * `services/engineer_status.py`), with the exact `detail` shape the server
 * sends (`[{loc: ["body", "leader_engineer_ids", i], msg, type}]`, which the
 * client stores as JSON text). The minimum bar: no crash, nothing closes,
 * one readable message in an alert, and no raw field path / field name /
 * code shown to the user.
 */
vi.setConfig({ testTimeout: 30_000 });

const hubs: Hub[] = [
  { id: 'hub-1', name: 'R&D-Greece', lab_region: 'Greece', is_oem: false, capacity_hub_id: null, capacity_hub_name: null },
];

const ENGINEERS = [
  { id: 'eng-a', name: 'Anna Ioannou', hub_id: 'hub-1' },
  { id: 'eng-b', name: 'Ben Rao', hub_id: 'hub-1' },
  { id: 'eng-c', name: 'Chris Pappas', hub_id: 'hub-1' },
];

function project(): ProjectRead {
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
  };
}

/** The server's 422 for each code, verbatim (msg / loc / type from the backend). */
const SERVER_422: Record<string, { loc: (string | number)[]; msg: string }> = {
  LEADER_NOT_IN_CAPACITY_HUB: { loc: ['body', 'leader_engineer_ids', 2], msg: "This engineer is not in the project's capacity hub." },
  LEADER_CAT_NOT_ALLOWED: { loc: ['body', 'leader_engineer_ids', 2], msg: "This engineer is not allowed to lead this project's category." },
  UNKNOWN_LEADER: { loc: ['body', 'leader_engineer_ids', 2], msg: 'Unknown leader_engineer_id' },
  LEADER_IDS_MISMATCH: { loc: ['body', 'leader_engineer_id'], msg: 'leader_engineer_id must be the first of leader_engineer_ids.' },
  LEADER_DUPLICATE: { loc: ['body', 'leader_engineer_ids', 1], msg: 'This engineer is already a leader of the project.' },
  LEADER_TEAM_TOO_LARGE: { loc: ['body', 'leader_engineer_ids'], msg: 'A project can have at most 8 leaders.' },
  LEADER_INACTIVE: { loc: ['body', 'leader_engineer_ids', 2], msg: 'This engineer is inactive and cannot lead a project. Choose an active engineer.' },
};

function serverError(code: string): ApiError {
  const e = SERVER_422[code]!;
  const detail = JSON.stringify([{ loc: e.loc, msg: e.msg, type: code.toLowerCase() }]);
  return new ApiError(422, `HTTP 422`, detail, code, undefined, { detail: JSON.parse(detail) as unknown, code });
}

beforeEach(() => {
  vi.clearAllMocks();
  hooks.useEngineerOptions.mockReturnValue({ data: ENGINEERS, isPending: false });
});

async function submitWith(code: string): Promise<{ onOpenChange: ReturnType<typeof vi.fn>; alerts: string[] }> {
  const user = userEvent.setup();
  const onOpenChange = vi.fn();
  renderWithProviders(
    <ProjectForm
      mode="edit"
      project={project()}
      hubs={hubs}
      variant="inline"
      onOpenChange={onOpenChange}
      onSubmit={vi.fn().mockRejectedValue(serverError(code))}
    />,
  );
  await user.click(screen.getByRole('combobox', { name: 'Leaders' }));
  await user.click(await screen.findByRole('option', { name: 'Chris Pappas' }));
  await user.click(screen.getByRole('button', { name: 'Save changes' }));
  await vi.waitFor(() => expect(screen.getAllByRole('alert').length).toBeGreaterThan(0));
  return { onOpenChange, alerts: screen.getAllByRole('alert').map((a) => a.textContent ?? '') };
}

describe('P66 gate — every leader-team 422 the backend can return', () => {
  it.each(Object.keys(SERVER_422))('%s: no crash, the form stays open, a message is shown', async (code) => {
    const { onOpenChange, alerts } = await submitWith(code);
    expect(onOpenChange).not.toHaveBeenCalledWith(false);
    expect(alerts.join(' ').trim()).not.toBe('');
    // The Leaders field is still there and editable.
    expect(screen.getByRole('combobox', { name: 'Leaders' })).toBeEnabled();
  });

  const readable = async (code: string): Promise<void> => {
    const { alerts } = await submitWith(code);
    const text = alerts.join(' ');
    expect(text).not.toMatch(/leader_engineer_ids?(\.\d+)?/);
    expect(text).not.toContain(code);
    expect(screen.getByRole('combobox', { name: 'Leaders' })).toHaveAttribute('aria-invalid', 'true');
  };

  // P66-R01: the four codes the gate found unhandled now read like the others.
  it.each([
    'LEADER_DUPLICATE',
    'LEADER_TEAM_TOO_LARGE',
    'LEADER_INACTIVE',
    'LEADER_NOT_IN_CAPACITY_HUB',
    'LEADER_CAT_NOT_ALLOWED',
    'UNKNOWN_LEADER',
    'LEADER_IDS_MISMATCH',
  ])('%s: the message is readable (no raw field path, field name or code) and the Leaders field is marked', readable);
});
