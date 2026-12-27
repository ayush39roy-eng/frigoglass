import { beforeEach, describe, expect, it, vi } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import { renderWithProviders } from '@/test/render';
import { seriousAxeViolations } from '@/test/axe';
import { ApiError } from '@/lib/api/client';
import { MULTI_RESOURCE_COPY, type StepHelperRead } from '@/lib/step-helpers';
import { STEPS_RESOURCES_COPY } from '../lib/step-resources';

vi.mock('@/lib/api/reference', async () => {
  const actual = await vi.importActual<typeof import('@/lib/api/reference')>('@/lib/api/reference');
  return {
    ...actual,
    useHubs: () => ({
      data: [{ id: 'hub-1', name: 'R&D-Greece', lab_region: 'Greece', is_oem: false, capacity_hub_id: null, capacity_hub_name: null }],
    }),
    useCategoriesForHub: () => ({ data: undefined, options: ['A+', 'A', 'B', 'C'] }),
  };
});
vi.mock('@/surfaces/registration/hooks/use-registration', () => ({
  useEngineerOptions: () => ({ data: [{ id: 'eng-a', name: 'Anna Ioannou', hub_id: 'hub-1' }], isPending: false }),
}));
vi.mock('@/surfaces/registration/hooks/use-all-engineers', () => ({
  useAllActiveEngineers: () => ({
    data: [
      { id: 'eng-a', name: 'Anna Ioannou', hub_id: 'hub-1' },
      { id: 'eng-c', name: 'Chris Pappas', hub_id: 'hub-1' },
    ],
    isPending: false,
  }),
}));
vi.mock('@/lib/api/project-steps', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/lib/api/project-steps')>();
  return {
    ...real,
    useProjectSteps: () => ({
      data: {
        project_id: 'p-1',
        workflow_id: 'PDD',
        project_step_count: 0,
        project_step_limit: 10,
        steps: [
          { step_id: 'PDD-E', code: 'E', name: 'Design Detailing', kind: 'design', sequence_order: 5, is_project_step: false, predecessor_ids: [], successor_ids: [], chamber_ids: [], weeks: 2, lab_hold_weeks: null, status: 'Not Started', step_excluded: false },
        ],
      },
      isError: false,
    }),
  };
});
const api = vi.hoisted(() => ({ updateProject: vi.fn() }));
vi.mock('@/surfaces/registration/api/registration-api', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/surfaces/registration/api/registration-api')>();
  return { ...real, updateProject: (...a: unknown[]) => api.updateProject(...a) };
});

import { stage, workspaceFixture } from '../test-fixtures';
import { DetailsPanel } from './details-panel';
import { ProgressPanel } from './progress-panel';
import { WorkspaceHeader } from './workspace-header';

/**
 * P68-T05 (ADR 0077): helpers read-only in Details and on the Workspace step
 * list; the "Multi-resource" badge in the header (served flag); the Edit
 * details PATCH carries `step_helpers` with its served `base`, and a 409 on
 * `step_helpers` opens the shared conflict dialog. P69: a project-only stage
 * is marked "This project only".
 */
vi.setConfig({ testTimeout: 30_000 });

const SERVED: StepHelperRead[] = [
  { step_id: 'PDD-E', step_name: 'Design Detailing', engineer_id: 'eng-c', engineer_name: 'Chris Pappas', amount: 2, unit: 'weeks', help_days: 10, added_week: 31 },
  { step_id: 'PDD-E', step_name: 'Design Detailing', engineer_id: 'eng-d', engineer_name: 'Dana Pop', amount: 3, unit: 'days', help_days: 3, added_week: 31 },
];

function data(over: Partial<ReturnType<typeof workspaceFixture>['project']> = {}) {
  const base = workspaceFixture();
  return { ...base, project: { ...base.project, hub_id: 'hub-1', leader_engineer_id: 'eng-a', leaders: [{ engineer_id: 'eng-a', name: 'Anna Ioannou' }], ...over } };
}

const recalc = { state: { phase: 'idle', percent: null, message: null } as const, start: vi.fn(), busy: false };

function conflict409(current: unknown): ApiError {
  const body = {
    code: 'EDIT_CONFLICT',
    detail: 'Someone else changed this while you were editing.',
    conflicts: [
      { entity: 'project', id: 'p-1', label: 'Cooler Alpha', field: 'step_helpers', your_value: [], current_value: current, changed_by: 'Alice Writer', changed_at: '2026-12-18T10:15:00+00:00' },
    ],
  };
  return new ApiError(409, body.detail, body.detail, 'EDIT_CONFLICT', undefined, body);
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe('Workspace — step helpers and the Multi-resource badge (P68)', () => {
  it('Details lists the helpers read-only; none is "None"', async () => {
    const { container, unmount } = renderWithProviders(
      <DetailsPanel data={data({ step_helpers: SERVED })} canEditDetails={false} canEditScores={false} financialsVisible={false} />,
    );
    expect(screen.getByTestId('details-step-helpers')).toHaveTextContent(
      'Design Detailing: Chris Pappas, 2 weeks · Design Detailing: Dana Pop, 3 days',
    );
    expect(await seriousAxeViolations(container)).toEqual([]);
    unmount();
    renderWithProviders(<DetailsPanel data={data({ step_helpers: [] })} canEditDetails={false} canEditScores={false} financialsVisible={false} />);
    expect(screen.getByTestId('details-step-helpers')).toHaveTextContent('None');
  });

  it('header: the served multi_resource shows "Multi-resource" with the R70-5 sentence (P70); absent when false', () => {
    const { unmount } = renderWithProviders(<WorkspaceHeader data={data({ multi_resource: true })} canRecalculate={false} recalc={recalc} />);
    const badge = screen.getByTestId('multi-resource-badge');
    expect(badge).toHaveTextContent('Multi-resource');
    // P70 (ADR 0079, R70-5): the header badge's description is the card's sentence.
    expect(badge).toHaveAttribute('title', STEPS_RESOURCES_COPY.explanation);
    expect(badge).toHaveTextContent('scheduled first, with the VIP group');
    // Elsewhere (board, register, Gantt) the short tooltip stays.
    expect(MULTI_RESOURCE_COPY.title).toBe('Scheduled first, like VIP');
    unmount();
    renderWithProviders(<WorkspaceHeader data={data({ multi_resource: false })} canRecalculate={false} recalc={recalc} />);
    expect(screen.queryByTestId('multi-resource-badge')).toBeNull();
  });

  it('header: a project that does not count toward the year is not said to schedule first', () => {
    const d = data({ multi_resource: true });
    renderWithProviders(
      <WorkspaceHeader data={{ ...d, schedule: { ...d.schedule, counts_toward_year: false } }} canRecalculate={false} recalc={recalc} />,
    );
    // P70: the not-counting text comes first, then the R70-5 sentence.
    expect(screen.getByTestId('multi-resource-badge')).toHaveAttribute(
      'title',
      `${MULTI_RESOURCE_COPY.notCountingTitle} ${STEPS_RESOURCES_COPY.explanation}`,
    );
  });

  it('step list: helpers under their stage (read-only); a project-only stage is marked and labelled by its id', () => {
    const base = data({ step_helpers: SERVED });
    const own = { ...stage(4), step_id: 'PS-12', code: 'SIGN_OFF', name: 'Customer sign-off', sequence_order: 6, is_project_step: true };
    renderWithProviders(
      <ProgressPanel data={{ ...base, stages: [...base.stages, own] }} canWrite={false} onSaveStage={vi.fn()} recalc={recalc} />,
    );
    expect(screen.getByTestId('stage-helpers-PDD-E')).toHaveTextContent('Helpers: Chris Pappas, 2 weeks · Dana Pop, 3 days');
    expect(screen.queryByTestId('stage-helpers-PDD-A')).toBeNull();
    const row = screen.getByTestId('stage-PS-12');
    expect(within(row).getByTestId('stage-project-only-PS-12')).toHaveTextContent('This project only');
    expect(within(row).getByText('PS-12')).toBeInTheDocument();
    expect(within(screen.getByTestId('stage-PDD-E')).getByText('E')).toBeInTheDocument();
  });

  it('Edit details: a changed amount is one PATCH with step_helpers and the served list as base', async () => {
    const user = userEvent.setup();
    const d = data({ step_helpers: SERVED.slice(0, 1) });
    api.updateProject.mockResolvedValue({ project: d.project, recalc: null });
    renderWithProviders(<DetailsPanel data={d} canEditDetails canEditScores={false} financialsVisible />);
    await user.click(screen.getByRole('button', { name: 'Edit details' }));
    const amount = screen.getByTestId('step-helper-amount');
    await user.clear(amount);
    await user.type(amount, '4');
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await waitFor(() => expect(api.updateProject).toHaveBeenCalledTimes(1));
    expect(api.updateProject).toHaveBeenCalledWith(d.project.id, {
      step_helpers: [{ step_id: 'PDD-E', engineer_id: 'eng-c', amount: 4, unit: 'weeks' }],
      base: { step_helpers: [{ step_id: 'PDD-E', engineer_id: 'eng-c', amount: 2, unit: 'weeks' }] },
    });
  });

  it('409 on step_helpers: the conflict dialog names "Step helpers"; Keep mine resends with the stored list as base', async () => {
    const user = userEvent.setup();
    const d = data({ step_helpers: SERVED.slice(0, 1) });
    const stored = [{ step_id: 'PDD-E', engineer_id: 'eng-c', amount: 5, unit: 'weeks' }];
    api.updateProject.mockRejectedValueOnce(conflict409(stored)).mockResolvedValue({ project: d.project, recalc: null });
    renderWithProviders(<DetailsPanel data={d} canEditDetails canEditScores={false} financialsVisible />);
    await user.click(screen.getByRole('button', { name: 'Edit details' }));
    await user.click(screen.getByRole('button', { name: 'Remove helper 1 (Chris Pappas)' }));
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    const dialog = await screen.findByRole('dialog');
    expect(dialog).toHaveTextContent('Step helpers');
    // Names come from cached engineer lists (none here: the hook is mocked), else the id as served.
    expect(dialog).toHaveTextContent('PDD-E: eng-c, 5 weeks');
    await user.click(within(dialog).getByRole('button', { name: 'Keep mine' }));
    await waitFor(() => expect(api.updateProject).toHaveBeenCalledTimes(2));
    expect(api.updateProject).toHaveBeenLastCalledWith(d.project.id, { step_helpers: [], base: { step_helpers: stored } });
  });
});
