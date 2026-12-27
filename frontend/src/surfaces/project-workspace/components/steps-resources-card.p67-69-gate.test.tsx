import { beforeEach, describe, expect, it, vi } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import axe from 'axe-core';

import { renderWithProviders } from '@/test/render';
import { ROLE_MATRIX } from '@/test/roles';
import { permissionsFrom } from '@/test/session';
import { ApiError } from '@/lib/api/client';
import type { RoleName } from '@/types/enums';
import type { ProjectStepRead } from '@/lib/api/project-steps';

const http = vi.hoisted(() => ({ get: vi.fn(), send: vi.fn() }));
vi.mock('@/lib/api/client', async () => {
  const actual = await vi.importActual<typeof import('@/lib/api/client')>('@/lib/api/client');
  return {
    ...actual,
    apiGet: (...a: unknown[]) => http.get(...a),
    apiSend: (...a: unknown[]) => http.send(...a),
  };
});
vi.mock('@/lib/api/reference', async () => {
  const actual = await vi.importActual<typeof import('@/lib/api/reference')>('@/lib/api/reference');
  return {
    ...actual,
    useHubs: () => ({
      data: [{ id: 'hub-1', name: 'R&D-Greece', lab_region: 'Greece', is_oem: false, capacity_hub_id: null, capacity_hub_name: null }],
    }),
  };
});

import { Route, Routes } from 'react-router-dom';

import { stage, workspaceFixture } from '../test-fixtures';
import ProjectWorkspacePage from '../ProjectWorkspacePage';
import type { WorkspaceStage } from '../api/types';
import { StepsResourcesCard } from './steps-resources-card';

/**
 * P70 (ADR 0079): ported to the "Steps & resources" card, which replaced the
 * "Steps of this project" section. R03 is kept: readers without Registration
 * READ now SEE the card (read-only, from the workspace) but still make no
 * `/steps` read and get no alert.
 *
 * P67-69-T05 gate (qa-inspector), ADR 0078.
 *
 * 1. axe at EVERY impact (minor / moderate / serious / critical) over the
 *    "Steps of this project" section, the add dialog (lab, chamber required,
 *    error shown), the edit dialog and the remove confirm. The builders' tests
 *    filtered to serious / critical. `color-contrast` (jsdom has no layout) and
 *    `region` (component in isolation) are off, as in `@/test/axe`.
 * 2. P67-69-R03 (defect, pinned): the section is mounted on the Workspace for
 *    every reader (`ProjectWorkspacePage.tsx:120`), but `GET /projects/{id}/steps`
 *    needs Project Registration READ. Engineer and Executive Viewer have
 *    Workspace READ and no Registration READ (`backend/core/rbac.py`), so they
 *    get 403 and see the raw role message in a `role="alert"` on every
 *    Workspace visit. Fixed by P67-69-R03: the section (and so its read) is
 *    there only with Project Registration READ; `.fails` removed.
 */
vi.setConfig({ testTimeout: 30_000 });

async function allAxeViolations(node: Element): Promise<string[]> {
  const result = await axe.run(node, {
    rules: { 'color-contrast': { enabled: false }, region: { enabled: false } },
    resultTypes: ['violations'],
  });
  return result.violations.map(
    (v) => `${v.id} (${v.impact ?? 'unknown'}): ${v.nodes.map((n) => n.target.join(' ')).join(', ')}`,
  );
}

function ps(id: string, name: string, kind: ProjectStepRead['kind'], order: number, preds: string[], over: Partial<ProjectStepRead> = {}): ProjectStepRead {
  return {
    step_id: id, code: id.split('-')[1]!, name, kind, sequence_order: order, is_project_step: false,
    predecessor_ids: preds, successor_ids: [], chamber_ids: [], weeks: 2, lab_hold_weeks: null,
    status: 'Not Started', step_excluded: false, ...over,
  };
}

const STEPS: ProjectStepRead[] = [
  ps('PDD-A', 'Marketing Brief', 'design', 1, []),
  ps('PDD-B', 'Feasibility Study', 'design', 2, ['PDD-A']),
  ps('PS-7', 'Customer sign-off', 'design', 3, ['PDD-B'], { is_project_step: true, code: 'SIGN_OFF', weeks: 1 }),
  ps('PDD-C', 'Business Case Approval', 'elapsed', 4, ['PS-7']),
  ps('PS-8', 'Salt spray', 'lab', 5, ['PDD-C'], { is_project_step: true, code: 'SALT', weeks: 3, chamber_ids: ['ch-1'], status: 'In Progress' }),
];
const CHAMBERS = [
  { id: 'ch-2', code: 'GR-CH-2', lab_region: 'Greece' },
  { id: 'ch-1', code: 'GR-CH-1', lab_region: 'Greece' },
];
const stepsRead = () => ({ project_id: 'p-1', workflow_id: 'PDD', steps: STEPS, project_step_count: 2, project_step_limit: 10 });

/** P70: the card's rows are the workspace stages (R70-2), matching `/steps`. */
function stagesFrom(steps: readonly ProjectStepRead[]): WorkspaceStage[] {
  return steps.map((p, i) =>
    stage(i, {
      step_id: p.step_id, code: p.code, name: p.name, kind: p.kind, sequence_order: p.sequence_order,
      plan_weeks: p.weeks, is_project_step: p.is_project_step,
    }),
  );
}

function renderSection(canWrite = true, options?: Parameters<typeof renderWithProviders>[1]) {
  const base = workspaceFixture();
  return renderWithProviders(
    <StepsResourcesCard
      data={{ ...base, project: { ...base.project, id: 'p-1', hub_id: 'hub-1' }, stages: stagesFrom(STEPS), files: [], step_links: [] }}
      canWrite={canWrite}
    />,
    options,
  );
}

async function stepsLoaded() {
  await screen.findByTestId('project-steps-count');
}

beforeEach(() => {
  vi.clearAllMocks();
  http.get.mockImplementation((path: string) => {
    if (path === '/projects/p-1/steps') return Promise.resolve(stepsRead());
    if (path === '/chambers') return Promise.resolve(CHAMBERS);
    return Promise.reject(new Error(`unexpected GET ${path}`));
  });
});

describe('P67-69 gate: project steps section, axe at every impact', () => {
  it('the list (editor and read-only) has 0 violations', async () => {
    const { container, unmount } = renderSection(true);
    await stepsLoaded();
    expect(await allAxeViolations(container)).toEqual([]);
    unmount();
    const ro = renderSection(false);
    await stepsLoaded();
    expect(await allAxeViolations(ro.container)).toEqual([]);
  });

  it('the add dialog: default, then a lab step held back for a chamber, has 0 violations', async () => {
    const user = userEvent.setup();
    renderSection();
    await stepsLoaded();
    await user.click(screen.getByTestId('project-step-add'));
    const dialog = await screen.findByTestId('project-step-dialog');
    expect(await allAxeViolations(dialog)).toEqual([]);
    await user.type(within(dialog).getByLabelText('Name'), 'Humidity');
    await user.selectOptions(within(dialog).getByTestId('project-step-kind'), 'lab');
    await user.clear(within(dialog).getByTestId('project-step-weeks'));
    await user.type(within(dialog).getByTestId('project-step-weeks'), '3');
    await user.click(within(dialog).getByTestId('project-step-submit'));
    await within(dialog).findByTestId('project-step-chambers-error');
    await within(dialog).findByRole('checkbox', { name: 'Chamber GR-CH-2' });
    expect(http.send).not.toHaveBeenCalled();
    expect(await allAxeViolations(dialog)).toEqual([]);
  });

  it('a server error in the add dialog has 0 violations', async () => {
    const user = userEvent.setup();
    http.send.mockRejectedValue(new ApiError(422, 'refused', 'x', 'PROJECT_STEP_LIMIT'));
    renderSection();
    await stepsLoaded();
    await user.click(screen.getByTestId('project-step-add'));
    const dialog = await screen.findByTestId('project-step-dialog');
    await user.type(within(dialog).getByLabelText('Name'), 'One more');
    await user.click(within(dialog).getByTestId('project-step-submit'));
    await waitFor(() => expect(http.send).toHaveBeenCalledTimes(1));
    await within(dialog).findByRole('alert');
    expect(await allAxeViolations(dialog)).toEqual([]);
  });

  it('the edit dialog (kind locked by progress) and the remove confirm have 0 violations', async () => {
    const user = userEvent.setup();
    renderSection();
    await stepsLoaded();
    await user.click(screen.getByTestId('project-step-edit-PS-8'));
    const edit = await screen.findByTestId('project-step-dialog');
    await within(edit).findByRole('checkbox', { name: 'Chamber GR-CH-1' });
    expect(await allAxeViolations(edit)).toEqual([]);
    await user.click(within(edit).getByRole('button', { name: /cancel/i }));
    await waitFor(() => expect(screen.queryByTestId('project-step-dialog')).toBeNull());
    await user.click(screen.getByTestId('project-step-remove-PS-8'));
    const remove = await screen.findByTestId('project-step-remove-dialog');
    expect(await allAxeViolations(remove)).toEqual([]);
  });
});

const FORBIDDEN_STEPS = (role: string) =>
  new ApiError(403, 'Forbidden', `Role(s) ['${role}'] do not permit read on project_registration`);

function stepsCalls(): unknown[][] {
  return http.get.mock.calls.filter((c) => String(c[0]).endsWith('/steps'));
}

const NO_REG_READ: RoleName[] = ['Engineer', 'Executive Viewer'];

describe('P67-69-R03 kept by P70: readers without Registration READ', () => {
  it('an Engineer / Executive Viewer sees the card with no error alert from the steps read', async () => {
    http.get.mockImplementation((path: string) => {
      if (path === '/projects/p-1/steps') return Promise.reject(FORBIDDEN_STEPS('Executive Viewer'));
      return Promise.reject(new Error(`unexpected GET ${path}`));
    });
    renderSection(false, { session: { roles: ['Executive Viewer'], permissions: ROLE_MATRIX['Executive Viewer'] } });
    await screen.findByTestId('project-steps-list');
    await new Promise((r) => setTimeout(r, 50));
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it.each(NO_REG_READ)('%s: the card is shown read-only from the workspace, with no /steps GET and no alert', async (role) => {
    http.get.mockImplementation((path: string) => {
      if (path === '/projects/p-1/steps') return Promise.reject(FORBIDDEN_STEPS(role));
      return Promise.reject(new Error(`unexpected GET ${path}`));
    });
    renderSection(false, { session: { roles: [role], permissions: ROLE_MATRIX[role] } });
    const list = await screen.findByTestId('project-steps-list');
    // Let any (wrongly) enabled query settle before asserting its absence.
    await new Promise((r) => setTimeout(r, 50));
    expect(stepsCalls()).toEqual([]);
    expect(http.get).not.toHaveBeenCalledWith('/chambers', expect.anything());
    expect(screen.queryByRole('alert')).toBeNull();
    expect(within(list).getAllByRole('listitem')).toHaveLength(STEPS.length);
    expect(screen.getByTestId('project-step-PS-7')).toHaveTextContent('This project only');
    expect(screen.queryByTestId('project-step-add')).toBeNull();
    expect(screen.queryByTestId('project-step-edit-PS-7')).toBeNull();
    expect(screen.queryByTestId('step-attach-PDD-A')).toBeNull();
    expect(screen.queryByTestId('step-helpers-edit-PDD-A')).toBeNull();
    expect(screen.queryByTestId('project-steps-count')).toBeNull();
  });

  it.each(NO_REG_READ)(
    '%s on the Workspace page: no steps GET, the card read-only, and the stage list still marks project-only steps',
    async (role) => {
      const base = workspaceFixture();
      const data = {
        ...base,
        stages: [...base.stages, stage(2, { step_id: 'PS-7', code: 'SIGN_OFF', name: 'Customer sign-off', sequence_order: 99, is_project_step: true })],
      };
      http.get.mockImplementation((path: string) => {
        if (path.endsWith('/workspace')) return Promise.resolve(data);
        if (path.endsWith('/steps')) return Promise.reject(FORBIDDEN_STEPS(role));
        return Promise.reject(new Error(`unexpected GET ${path}`));
      });
      renderWithProviders(
        <Routes>
          <Route path="*" element={<ProjectWorkspacePage />} />
        </Routes>,
        { session: { roles: [role], permissions: ROLE_MATRIX[role] } },
      );
      await screen.findByTestId('project-workspace');
      expect(await screen.findByTestId('stage-project-only-PS-7')).toHaveTextContent('This project only');
      await new Promise((r) => setTimeout(r, 50));
      expect(stepsCalls()).toEqual([]);
      const card = screen.getByTestId('steps-resources-card');
      expect(within(card).getByTestId('project-step-PS-7')).toHaveTextContent('This project only');
      expect(within(card).queryByRole('button', { name: /Add helper|Attach file|Add link/ })).toBeNull();
      expect(screen.queryByText('Your role cannot make this change.')).toBeNull();
    },
  );

  it('Registration READ without WRITE: /steps is read once (the count), the card is read-only, no chamber read', async () => {
    renderSection(false, {
      session: {
        roles: ['Executive Viewer'],
        permissions: permissionsFrom({ project_workspace: 'r', project_registration: 'r' }),
      },
    });
    await stepsLoaded();
    expect(stepsCalls()).toHaveLength(1);
    expect(screen.getByTestId('project-step-PS-7')).toHaveTextContent('This project only');
    expect(screen.queryByTestId('project-step-add')).toBeNull();
    expect(screen.queryByTestId('project-step-edit-PS-7')).toBeNull();
    expect(screen.queryByTestId('project-step-remove-PS-7')).toBeNull();
    expect(screen.queryByRole('alert')).toBeNull();
    expect(http.get).not.toHaveBeenCalledWith('/chambers', expect.anything());
  });
});
