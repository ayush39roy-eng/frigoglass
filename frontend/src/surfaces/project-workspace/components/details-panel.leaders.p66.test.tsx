import { beforeEach, describe, expect, it, vi } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import { renderWithProviders } from '@/test/render';
import { seriousAxeViolations } from '@/test/axe';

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
  useEngineerOptions: () => ({
    data: [
      { id: 'eng-a', name: 'Anna Ioannou', hub_id: 'hub-1' },
      { id: 'eng-b', name: 'Ben Rao', hub_id: 'hub-1' },
      { id: 'eng-c', name: 'Chris Pappas', hub_id: 'hub-1' },
    ],
    isPending: false,
  }),
}));
const api = vi.hoisted(() => ({ updateProject: vi.fn() }));
vi.mock('@/surfaces/registration/api/registration-api', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/surfaces/registration/api/registration-api')>();
  return { ...real, updateProject: (...a: unknown[]) => api.updateProject(...a) };
});

import { workspaceFixture } from '../test-fixtures';
import { DetailsPanel } from './details-panel';
import { WorkspaceHeader } from './workspace-header';

/**
 * P66-T04 (ADR 0075): the project page shows the leader team read-only in
 * Details ("Leaders: A (main), B, C") and "+2" next to the header's leader;
 * the team is edited in the Details Edit form (one PATCH, `leader_engineer_ids`
 * with its served `base`). No separate Leaders section.
 */
vi.setConfig({ testTimeout: 30_000 });

const TEAM = [
  { engineer_id: 'eng-a', name: 'Anna Ioannou' },
  { engineer_id: 'eng-b', name: 'Ben Rao' },
  { engineer_id: 'eng-c', name: 'Chris Pappas' },
];

function data(over: Partial<ReturnType<typeof workspaceFixture>['project']> = {}) {
  const base = workspaceFixture();
  return { ...base, project: { ...base.project, hub_id: 'hub-1', ...over } };
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe('Workspace — leader team (P66)', () => {
  it('Details lists the team read-only: "Anna Ioannou (main), Ben Rao, Chris Pappas"', async () => {
    const { container } = renderWithProviders(
      <DetailsPanel data={data({ leaders: TEAM, leader_engineer_id: 'eng-a', leader_engineer_name: 'Anna Ioannou' })} canEditDetails={false} canEditScores={false} financialsVisible={false} />,
    );
    expect(screen.getByTestId('details-leaders')).toHaveTextContent('Anna Ioannou (main), Ben Rao, Chris Pappas');
    expect(screen.queryByTestId('leaders-section')).toBeNull();
    expect(await seriousAxeViolations(container)).toEqual([]);
  });

  it('Details: a single leader is the name; none is "No leader"', () => {
    const { unmount } = renderWithProviders(
      <DetailsPanel data={data({ leaders: [], leader_engineer_id: 'eng-a', leader_engineer_name: 'Anna Ioannou' })} canEditDetails={false} canEditScores={false} financialsVisible={false} />,
    );
    expect(screen.getByTestId('details-leaders')).toHaveTextContent(/^Anna Ioannou$/);
    unmount();
    renderWithProviders(
      <DetailsPanel data={data({ leaders: [], leader_engineer_id: null, leader_engineer_name: null })} canEditDetails={false} canEditScores={false} financialsVisible={false} />,
    );
    expect(screen.getByTestId('details-leaders')).toHaveTextContent('No leader');
  });

  it('header: "Leader: Anna Ioannou +2", the team on hover', () => {
    const recalc = { state: { kind: 'idle' } as never, start: vi.fn(), busy: false };
    renderWithProviders(
      <WorkspaceHeader data={data({ leaders: TEAM, leader_engineer_id: 'eng-a', leader_engineer_name: 'Anna Ioannou' })} canRecalculate={false} recalc={recalc} />,
    );
    const extra = within(screen.getByTestId('header-leader')).getByTestId('header-leader-extra');
    expect(extra).toHaveTextContent('+2');
    expect(extra).toHaveAttribute('title', 'Anna Ioannou (main), Ben Rao, Chris Pappas');
  });

  it('Edit details: reorder the team and save — one PATCH with leader_engineer_ids and the served team as base', async () => {
    const user = userEvent.setup();
    const d = data({ leaders: TEAM.slice(0, 2), leader_engineer_id: 'eng-a', leader_engineer_name: 'Anna Ioannou' });
    api.updateProject.mockResolvedValue({ project: d.project, recalc: null });
    renderWithProviders(<DetailsPanel data={d} canEditDetails canEditScores={false} financialsVisible />);
    await user.click(screen.getByRole('button', { name: 'Edit details' }));
    await user.click(screen.getByRole('button', { name: 'Make Ben Rao the main leader' }));
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    await waitFor(() => expect(api.updateProject).toHaveBeenCalledTimes(1));
    expect(api.updateProject).toHaveBeenCalledWith(d.project.id, {
      leader_engineer_ids: ['eng-b', 'eng-a'],
      base: { leader_engineer_ids: ['eng-a', 'eng-b'] },
    });
  });
});
