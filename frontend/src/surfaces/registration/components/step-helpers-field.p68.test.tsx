import { beforeEach, describe, expect, it, vi } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import { renderWithProviders } from '@/test/render';
import { seriousAxeViolations } from '@/test/axe';
import { ApiError } from '@/lib/api/client';
import { API_ERROR_MESSAGES } from '@/lib/api/error-messages';
import { pickBase } from '@/lib/api/edit-conflict';
import type { ProjectStepRead } from '@/lib/api/project-steps';
import type { Hub } from '@/lib/api/reference';
import {
  STEP_HELPER_COPY,
  STEP_HELPER_ERROR_CODES,
  draftsToWrite,
  helperAmountText,
  sameHelpers,
  withServedEditFields,
  type StepHelperRead,
} from '@/lib/step-helpers';
import { identityChanges } from '@/surfaces/projects/lib/identity-patch';

import type { ProjectRead } from '../api/types';

const HUB_ENGINEERS = [
  { id: 'eng-a', name: 'Anna Ioannou', hub_id: 'hub-1' },
  { id: 'eng-b', name: 'Ben Rao', hub_id: 'hub-1' },
];
// Any hub (R68-2): a helper may come from another hub.
const ALL_ENGINEERS = [
  ...HUB_ENGINEERS,
  { id: 'eng-c', name: 'Chris Pappas', hub_id: 'hub-1' },
  { id: 'eng-d', name: 'Dana Pop', hub_id: 'hub-ro' },
];

function step(id: string, name: string, kind: ProjectStepRead['kind'], order: number): ProjectStepRead {
  return {
    step_id: id,
    code: id.slice(-1),
    name,
    kind,
    sequence_order: order,
    is_project_step: false,
    predecessor_ids: [],
    successor_ids: [],
    chamber_ids: [],
    weeks: 2,
    lab_hold_weeks: null,
    status: 'Not Started',
    step_excluded: false,
  };
}

const STEPS: ProjectStepRead[] = [
  step('PDD-A', 'Marketing Brief', 'design', 1),
  step('PDD-C', 'Business Case Approval', 'elapsed', 3),
  step('PDD-E', 'Design Detailing', 'design', 5),
  step('PDD-F', 'Proof of Concept', 'lab', 6),
  { ...step('PS-12', 'Customer sign-off', 'design', 7), is_project_step: true },
];

vi.mock('../hooks/use-registration', () => ({
  useEngineerOptions: () => ({ data: HUB_ENGINEERS, isPending: false }),
}));
vi.mock('../hooks/use-all-engineers', () => ({
  useAllActiveEngineers: () => ({ data: ALL_ENGINEERS, isPending: false }),
}));
vi.mock('@/lib/api/project-steps', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/lib/api/project-steps')>();
  return {
    ...real,
    useProjectSteps: () => ({ data: { project_id: 'p-1', workflow_id: 'PDD', steps: STEPS, project_step_count: 1, project_step_limit: 10 }, isError: false }),
  };
});

import { ProjectForm } from './project-form';

/**
 * P68-T05 (ADR 0077, R68-1…R68-3): the project form's "Step helpers" section.
 * Rows (design step, engineer, amount, Weeks / Days) sent as the FULL list
 * `step_helpers` with the form's PATCH; `base.step_helpers` is the served list
 * in the write shape; every 422 `HELPER_*` code lands on the field.
 */
vi.setConfig({ testTimeout: 30_000 });

const hubs: Hub[] = [
  { id: 'hub-1', name: 'R&D-Greece', lab_region: 'Greece', is_oem: false, capacity_hub_id: null, capacity_hub_name: null },
];

const SERVED: StepHelperRead[] = [
  { step_id: 'PDD-E', step_name: 'Design Detailing', engineer_id: 'eng-c', engineer_name: 'Chris Pappas', amount: 2, unit: 'weeks', help_days: 10, added_week: 31 },
];

function project(overrides: Partial<ProjectRead> = {}): ProjectRead {
  return {
    leaders: [{ engineer_id: 'eng-a', name: 'Anna Ioannou' }],
    priority_applicable: true,
    id: 'p-1', name: 'Cooler A', external_code: null, hub_id: 'hub-1', leader_engineer_id: 'eng-a',
    leader_is_provisional: false, category: 'A', type: 'NM', priority: 'P2', status: 'In Queue', frozen: false,
    actual_start_week: 10, actual_end_week: null, delay_weeks: 0, reg_year: 2026, carry_over: false, comments: null, customer_name: null,
    tcogs_eur: null, selling_price_eur: null, gross_margin_pct: null, capex_keur: null, rm_savings_keur: null,
    target_end_week: null, certification_testing_required: true, estimated_design_weeks: null, estimated_lab_weeks: null, design_effort_weeks: null, lab_effort_weeks: null, safety_lab_weeks: null, actual_design_weeks: null, actual_testing_weeks: null, safety_certification_required: false, capacity_flag: false,
    plant: null, requesting_department: null, product_type: null, scoring_tags: [], tag_dimension_keys: [],
    schedule_stale: false, workflow_id: 'PDD', created_at: '', updated_at: '', band_rank: null, band_size: null, hub_rank: null, hub_band_size: null, overall_rank: null, overall_rank_first: null, overall_rank_last: null, hub_overall_rank: null, hub_overall_rank_first: null, hub_overall_rank_last: null,
    step_helpers: SERVED,
    multi_resource: true,
    ...overrides,
  };
}

function renderEdit(p: ProjectRead, onSubmit = vi.fn().mockResolvedValue(undefined)) {
  const utils = renderWithProviders(
    <ProjectForm mode="edit" project={p} hubs={hubs} variant="inline" onOpenChange={vi.fn()} onSubmit={onSubmit} />,
  );
  return { onSubmit, ...utils };
}

const rows = (): HTMLElement[] => screen.queryAllByTestId('step-helper-row');
const save = (user: ReturnType<typeof userEvent.setup>) => user.click(screen.getByRole('button', { name: 'Save changes' }));
const lastBody = (fn: ReturnType<typeof vi.fn>) => fn.mock.calls.at(-1)?.[0] as Record<string, unknown>;

beforeEach(() => {
  vi.clearAllMocks();
});

describe('lib/step-helpers', () => {
  it('drafts → the request list in the served order; an incomplete row gives null', () => {
    expect(
      draftsToWrite([
        { key: '1', stepId: 'PDD-E', engineerId: 'eng-d', amount: '3', unit: 'days' },
        { key: '2', stepId: 'PDD-A', engineerId: 'eng-c', amount: '2', unit: 'weeks' },
      ]),
    ).toEqual([
      { step_id: 'PDD-A', engineer_id: 'eng-c', amount: 2, unit: 'weeks' },
      { step_id: 'PDD-E', engineer_id: 'eng-d', amount: 3, unit: 'days' },
    ]);
    expect(draftsToWrite([{ key: '1', stepId: 'PDD-E', engineerId: '', amount: '3', unit: 'days' }])).toBeNull();
    expect(draftsToWrite([{ key: '1', stepId: 'PDD-E', engineerId: 'eng-c', amount: '1.5', unit: 'weeks' }])).toBeNull();
    expect(helperAmountText({ amount: 1, unit: 'days' })).toBe('1 day');
    expect(helperAmountText({ amount: 3, unit: 'weeks' })).toBe('3 weeks');
  });

  it('base: the served helpers in the write shape; an unchanged list is not sent', () => {
    const p = project();
    const original = withServedEditFields(p);
    expect(pickBase(original, ['step_helpers'])).toEqual({
      step_helpers: [{ step_id: 'PDD-E', engineer_id: 'eng-c', amount: 2, unit: 'weeks' }],
    });
    // The same list (another order) is no change; a different amount is one.
    expect(identityChanges({ step_helpers: [{ step_id: 'PDD-E', engineer_id: 'eng-c', amount: 2, unit: 'weeks' }] }, p, false)).toEqual({});
    expect(identityChanges({ step_helpers: [{ step_id: 'PDD-E', engineer_id: 'eng-c', amount: 3, unit: 'weeks' }] }, p, false)).toEqual({
      step_helpers: [{ step_id: 'PDD-E', engineer_id: 'eng-c', amount: 3, unit: 'weeks' }],
    });
    expect(sameHelpers(
      [{ step_id: 'B', engineer_id: 'x', amount: 1, unit: 'days' }, { step_id: 'A', engineer_id: 'y', amount: 1, unit: 'days' }],
      [{ step_id: 'A', engineer_id: 'y', amount: 1, unit: 'days' }, { step_id: 'B', engineer_id: 'x', amount: 1, unit: 'days' }],
    )).toBe(true);
  });
});

describe('Project form — Step helpers (P68)', () => {
  it('shows the hint, the served rows, the design steps only and no leader in the engineer list', () => {
    renderEdit(project());
    expect(screen.getByTestId('step-helpers-hint')).toHaveTextContent(
      'Helpers speed up the step; the step waits until they are free. A project with more than one resource is scheduled first, like a VIP.',
    );
    expect(rows()).toHaveLength(1);
    const row = rows()[0]!;
    const stepSelect = within(row).getByTestId('step-helper-step') as HTMLSelectElement;
    expect(stepSelect.value).toBe('PDD-E');
    const stepOptions = Array.from(stepSelect.options).map((o) => o.textContent);
    expect(stepOptions).toEqual([STEP_HELPER_COPY.pickStep, 'Marketing Brief', 'Design Detailing', 'Customer sign-off']);
    const engineerSelect = within(row).getByTestId('step-helper-engineer') as HTMLSelectElement;
    expect(engineerSelect.value).toBe('eng-c');
    // Anna leads the project (R68-2): never offered; another hub's engineer is.
    const engineers = Array.from(engineerSelect.options).map((o) => o.textContent);
    expect(engineers).not.toContain('Anna Ioannou');
    expect(engineers).toEqual(expect.arrayContaining(['Ben Rao', 'Chris Pappas', 'Dana Pop']));
    expect(within(row).getByTestId('step-helper-amount')).toHaveValue(2);
    expect(within(row).getByRole('radio', { name: 'Weeks' })).toHaveAttribute('aria-checked', 'true');
  });

  it('create mode has no Step helpers section (a new project has no steps yet)', () => {
    renderWithProviders(<ProjectForm mode="create" project={null} hubs={hubs} variant="inline" onOpenChange={vi.fn()} onSubmit={vi.fn()} />);
    expect(screen.queryByTestId('step-helpers-field')).toBeNull();
  });

  it('an unchanged list is not part of the body', async () => {
    const user = userEvent.setup();
    const { onSubmit } = renderEdit(project());
    await save(user);
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1));
    expect(lastBody(onSubmit)).not.toHaveProperty('step_helpers');
  });

  it('add a row (days on another hub\'s engineer): the FULL list is sent in the served order', async () => {
    const user = userEvent.setup();
    const { onSubmit } = renderEdit(project());
    await user.click(screen.getByRole('button', { name: STEP_HELPER_COPY.add }));
    expect(rows()).toHaveLength(2);
    const row = rows()[1]!;
    await user.selectOptions(within(row).getByTestId('step-helper-step'), 'PDD-A');
    await user.selectOptions(within(row).getByTestId('step-helper-engineer'), 'eng-d');
    await user.type(within(row).getByTestId('step-helper-amount'), '3');
    await user.click(within(row).getByRole('radio', { name: 'Days' }));
    expect(within(row).getByRole('radio', { name: 'Days' })).toHaveAttribute('aria-checked', 'true');
    await save(user);
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1));
    expect(lastBody(onSubmit).step_helpers).toEqual([
      { step_id: 'PDD-A', engineer_id: 'eng-d', amount: 3, unit: 'days' },
      { step_id: 'PDD-E', engineer_id: 'eng-c', amount: 2, unit: 'weeks' },
    ]);
  });

  it('unit toggle: Weeks → Days on the served row sends unit days; pressing it again keeps it', async () => {
    const user = userEvent.setup();
    const { onSubmit } = renderEdit(project());
    const row = rows()[0]!;
    await user.click(within(row).getByRole('radio', { name: 'Days' }));
    await user.click(within(row).getByRole('radio', { name: 'Days' }));
    expect(within(row).getByRole('radio', { name: 'Days' })).toHaveAttribute('aria-checked', 'true');
    await save(user);
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1));
    expect(lastBody(onSubmit).step_helpers).toEqual([{ step_id: 'PDD-E', engineer_id: 'eng-c', amount: 2, unit: 'days' }]);
  });

  it('remove the only row: sends [] (clears the list)', async () => {
    const user = userEvent.setup();
    const { onSubmit } = renderEdit(project());
    await user.click(screen.getByRole('button', { name: 'Remove helper 1 (Chris Pappas)' }));
    expect(rows()).toHaveLength(0);
    expect(screen.getByTestId('step-helpers-empty')).toHaveTextContent(STEP_HELPER_COPY.none);
    await save(user);
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1));
    expect(lastBody(onSubmit).step_helpers).toEqual([]);
  });

  it('an incomplete row blocks the save and says why; it clears once the row is complete', async () => {
    const user = userEvent.setup();
    const { onSubmit } = renderEdit(project());
    await user.click(screen.getByRole('button', { name: STEP_HELPER_COPY.add }));
    await save(user);
    expect(onSubmit).not.toHaveBeenCalled();
    expect(screen.getByTestId('step-helpers-error')).toHaveTextContent(STEP_HELPER_COPY.incomplete);
    const row = rows()[1]!;
    await user.selectOptions(within(row).getByTestId('step-helper-step'), 'PDD-E');
    await user.selectOptions(within(row).getByTestId('step-helper-engineer'), 'eng-b');
    await user.type(within(row).getByTestId('step-helper-amount'), '1');
    expect(screen.queryByTestId('step-helpers-error')).toBeNull();
  });

  it.each(STEP_HELPER_ERROR_CODES)('a 422 %s lands on the field with readable copy until the rows change', async (code) => {
    const user = userEvent.setup();
    const onSubmit = vi.fn().mockRejectedValue(new ApiError(422, 'refused', `server detail ${code}`, code));
    renderEdit(project(), onSubmit);
    await user.clear(within(rows()[0]!).getByTestId('step-helper-amount'));
    await user.type(within(rows()[0]!).getByTestId('step-helper-amount'), '200');
    await save(user);
    const err = await screen.findByTestId('step-helpers-error');
    expect(err).toHaveTextContent(API_ERROR_MESSAGES[code]!);
    expect(API_ERROR_MESSAGES[code]).not.toMatch(/HELPER|UNKNOWN_/);
    expect(screen.getByText('Nothing was saved. Check the step helpers marked below.')).toBeInTheDocument();
    // The amount input names the error.
    expect(within(rows()[0]!).getByTestId('step-helper-amount')).toHaveAccessibleDescription(new RegExp(API_ERROR_MESSAGES[code]!.slice(0, 20).replace(/[.*+?^${}()|[\]\\]/g, '\\$&')));
    await user.type(within(rows()[0]!).getByTestId('step-helper-amount'), '0');
    expect(screen.queryByTestId('step-helpers-error')).toBeNull();
  });

  it('axe: the field with rows and with an error has no serious / critical violation', async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn().mockRejectedValue(new ApiError(422, 'refused', 'x', 'HELPER_IS_LEADER'));
    renderEdit(project(), onSubmit);
    await user.click(screen.getByRole('button', { name: STEP_HELPER_COPY.add }));
    expect(await seriousAxeViolations(screen.getByTestId('step-helpers-field'))).toEqual([]);
    await user.click(screen.getByRole('button', { name: 'Remove helper 2' }));
    await save(user);
    await screen.findByTestId('step-helpers-error');
    expect(await seriousAxeViolations(screen.getByTestId('step-helpers-field'))).toEqual([]);
  });
});
