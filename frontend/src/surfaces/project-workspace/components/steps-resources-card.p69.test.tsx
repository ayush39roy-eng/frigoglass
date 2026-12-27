import { beforeEach, describe, expect, it, vi } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import { renderWithProviders } from '@/test/render';
import { permissionsFrom } from '@/test/session';
import { seriousAxeViolations } from '@/test/axe';
import { ApiError } from '@/lib/api/client';
import { API_ERROR_MESSAGES } from '@/lib/api/error-messages';
import type { ProjectStepRead, ProjectStepWriteResponse } from '@/lib/api/project-steps';
import { MOVE_COPY } from '@/components/shared/priority-move/move-copy';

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

import { stage, workspaceFixture } from '../test-fixtures';
import {
  PROJECT_STEP_DIALOG_COPY as COPY,
  PROJECT_STEP_ERROR_COPY,
  PROJECT_STEP_WARNING_COPY,
  buildCreateRequest,
  initialAddForm,
  recalcStatusCopy,
} from '../lib/project-step-form';
import type { WorkspaceResponse, WorkspaceStage } from '../api/types';
import { StepsResourcesCard } from './steps-resources-card';

/**
 * P70 (ADR 0079): ported from the P69 "Steps of this project" section tests;
 * the rows now come from the workspace stages and the actions live in the
 * "Steps & resources" card. Same behaviour otherwise.
 *
 * P69-T04 (ADR 0078, R69-1…R69-10 as ruled): the project's steps with its
 * project-only steps marked; "Add step to this project" (defaults from the
 * served DAG, a lab step needs a chamber when it has weeks), edit and remove
 * (confirm, warns on recorded progress); the served warnings and recalc status
 * in plain English; every error code as copy; read-only for non-editors.
 */
vi.setConfig({ testTimeout: 30_000 });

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
  { id: 'ch-9', code: 'IN-CH-9', lab_region: 'India' },
];

function stepsRead(steps = STEPS) {
  return { project_id: 'p-1', workflow_id: 'PDD', steps, project_step_count: 2, project_step_limit: 10 };
}

function writeResponse(over: Partial<ProjectStepWriteResponse> = {}): ProjectStepWriteResponse {
  return { step: STEPS[2]!, steps: stepsRead(), warnings: [], recalc_status: 'not_needed', ...over } as ProjectStepWriteResponse;
}

/** The workspace stages matching the served `/steps` rows (R70-2: the card's rows). */
function stagesFrom(steps: readonly ProjectStepRead[]): WorkspaceStage[] {
  return steps.map((p, i) =>
    stage(i, {
      step_id: p.step_id, code: p.code, name: p.name, kind: p.kind, sequence_order: p.sequence_order,
      plan_weeks: p.weeks, is_project_step: p.is_project_step, predecessor_ids: p.predecessor_ids,
    }),
  );
}

function wsData(stages: WorkspaceStage[] = stagesFrom(STEPS)): WorkspaceResponse {
  const base = workspaceFixture();
  return { ...base, project: { ...base.project, id: 'p-1', hub_id: 'hub-1' }, stages, files: [], step_links: [] };
}

function renderSection(canWrite = true, stages?: WorkspaceStage[], options?: Parameters<typeof renderWithProviders>[1]) {
  return renderWithProviders(<StepsResourcesCard data={wsData(stages)} canWrite={canWrite} />, options);
}

/** The card's rows render from the workspace at once; the actions wait for `/steps`. */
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

async function openAdd(user: ReturnType<typeof userEvent.setup>) {
  await stepsLoaded();
  await user.click(screen.getByTestId('project-step-add'));
  return screen.findByTestId('project-step-dialog');
}

describe('Steps & resources card: project-only steps (P69 behaviour)', () => {
  it('lists the steps in served order; project-only steps say "This project only"; the count is served', async () => {
    const { container } = renderSection();
    const list = await screen.findByTestId('project-steps-list');
    await stepsLoaded();
    const items = within(list).getAllByRole('listitem');
    expect(items.map((li) => li.getAttribute('data-testid'))).toEqual([
      'project-step-PDD-A', 'project-step-PDD-B', 'project-step-PS-7', 'project-step-PDD-C', 'project-step-PS-8',
    ]);
    expect(within(items[2]!).getByText('This project only')).toBeInTheDocument();
    expect(within(items[2]!).getByText('PS-7')).toBeInTheDocument();
    expect(within(items[0]!).queryByText('This project only')).toBeNull();
    expect(screen.getByTestId('project-steps-count')).toHaveTextContent('Steps added to this project only: 2 of 10.');
    // Edit / remove only on the project's own steps.
    expect(screen.getByTestId('project-step-edit-PS-7')).toBeInTheDocument();
    expect(screen.queryByTestId('project-step-edit-PDD-A')).toBeNull();
    expect(await seriousAxeViolations(container)).toEqual([]);
  });

  it('permissions: a viewer gets the list read-only (no add / edit / remove) and no chamber read', async () => {
    // P67-69-R03: the `/steps` read needs Project Registration READ; this
    // viewer has it without WRITE (Engineer and Executive Viewer, who have no
    // Registration READ, see the card with no `/steps` read at all: see
    // steps-resources-card.p67-69-gate.test.tsx).
    renderSection(false, undefined, {
      session: { roles: ['Executive Viewer'], permissions: permissionsFrom({ project_workspace: 'r', project_registration: 'r' }) },
    });
    await stepsLoaded();
    expect(screen.queryByTestId('project-step-add')).toBeNull();
    expect(screen.queryByTestId('project-step-edit-PS-7')).toBeNull();
    expect(screen.queryByTestId('project-step-remove-PS-7')).toBeNull();
    expect(screen.getByTestId('project-step-PS-7')).toHaveTextContent('This project only');
    expect(http.get).not.toHaveBeenCalledWith('/chambers', expect.anything());
  });

  it('add: placed after the last step by default with the default precedence; sends null precedence', async () => {
    const user = userEvent.setup();
    http.send.mockResolvedValue(writeResponse());
    renderSection();
    const dialog = await openAdd(user);
    expect(within(dialog).getByRole('heading', { name: COPY.addTitle })).toBeInTheDocument();
    expect(within(dialog).getByTestId('project-step-after')).toHaveValue('PS-8');
    const preds = within(dialog).getByTestId('project-step-predecessors');
    expect(within(preds).getByRole('checkbox', { name: 'PS-8 Salt spray' })).toBeChecked();
    expect(within(preds).getByRole('checkbox', { name: 'PDD-A Marketing Brief' })).not.toBeChecked();
    expect(within(dialog).getByTestId('project-step-weeks')).toHaveValue(0);
    // Place after B: waits for B, PS-7 (which waited for B) now waits for it.
    await user.selectOptions(within(dialog).getByTestId('project-step-after'), 'PDD-B');
    expect(within(preds).getByRole('checkbox', { name: 'PDD-B Feasibility Study' })).toBeChecked();
    const succs = within(dialog).getByTestId('project-step-successors');
    expect(within(succs).getByRole('checkbox', { name: 'PS-7 Customer sign-off' })).toBeChecked();
    expect(within(dialog).queryByTestId('project-step-precedence-warning')).toBeNull();
    await user.type(within(dialog).getByLabelText('Name'), 'Packaging review');
    await user.clear(within(dialog).getByTestId('project-step-weeks'));
    await user.type(within(dialog).getByTestId('project-step-weeks'), '2');
    expect(await seriousAxeViolations(dialog)).toEqual([]);
    await user.click(within(dialog).getByTestId('project-step-submit'));
    await waitFor(() => expect(http.send).toHaveBeenCalledTimes(1));
    expect(http.send).toHaveBeenCalledWith('POST', '/projects/p-1/steps', {
      name: 'Packaging review', code: null, kind: 'design', insert_after_step_id: 'PDD-B',
      predecessor_ids: null, successor_ids: null, weeks: 2,
    });
    await waitFor(() => expect(screen.queryByTestId('project-step-dialog')).toBeNull());
    expect(screen.getByTestId('project-step-recalc')).toHaveTextContent("Saved. This project isn't in the plan, so no timeline change.");
  });

  it('a changed precedence warns the plan moves and is sent in row order', () => {
    const form = { ...initialAddForm(STEPS), afterId: 'PDD-A', predecessors: ['PDD-B', 'PDD-A'], successors: [], name: 'X' };
    expect(buildCreateRequest(STEPS, form)).toMatchObject({ predecessor_ids: ['PDD-A', 'PDD-B'], successor_ids: [] });
  });

  it('lab with weeks > 0 needs a chamber (and says why); only the region\'s chambers are offered', async () => {
    const user = userEvent.setup();
    http.send.mockResolvedValue(writeResponse());
    renderSection();
    const dialog = await openAdd(user);
    await user.type(within(dialog).getByLabelText('Name'), 'Humidity');
    await user.selectOptions(within(dialog).getByTestId('project-step-kind'), 'lab');
    const chambers = await within(dialog).findByTestId('project-step-chambers');
    expect(chambers).toHaveTextContent(COPY.chambersWhy);
    await waitFor(() => expect(within(chambers).getAllByRole('checkbox')).toHaveLength(2));
    expect(within(chambers).getAllByRole('checkbox').map((c) => c.getAttribute('aria-label'))).toEqual(['Chamber GR-CH-1', 'Chamber GR-CH-2']);
    // 0 weeks: no chamber needed.
    await user.click(within(dialog).getByTestId('project-step-submit'));
    await waitFor(() => expect(http.send).toHaveBeenCalledTimes(1));
    expect(http.send.mock.calls[0]![2]).toMatchObject({ kind: 'lab', weeks: 0, lab_hold_weeks: null, chamber_ids: [] });
  });

  it('lab with weeks and no chamber is held back with the reason; picking one sends it', async () => {
    const user = userEvent.setup();
    http.send.mockResolvedValue(writeResponse());
    renderSection();
    const dialog = await openAdd(user);
    await user.type(within(dialog).getByLabelText('Name'), 'Humidity');
    await user.selectOptions(within(dialog).getByTestId('project-step-kind'), 'lab');
    await user.clear(within(dialog).getByTestId('project-step-weeks'));
    await user.type(within(dialog).getByTestId('project-step-weeks'), '3');
    await user.click(within(dialog).getByTestId('project-step-submit'));
    expect(http.send).not.toHaveBeenCalled();
    expect(within(dialog).getByTestId('project-step-chambers-error')).toHaveTextContent(COPY.chambersRequired);
    expect(await seriousAxeViolations(dialog)).toEqual([]);
    await user.click(await within(dialog).findByRole('checkbox', { name: 'Chamber GR-CH-2' }));
    expect(within(dialog).queryByTestId('project-step-chambers-error')).toBeNull();
    await user.click(within(dialog).getByTestId('project-step-submit'));
    await waitFor(() => expect(http.send).toHaveBeenCalledTimes(1));
    expect(http.send.mock.calls[0]![2]).toMatchObject({ kind: 'lab', weeks: 3, chamber_ids: ['ch-2'] });
  });

  it('shows the served warnings in plain English', async () => {
    const user = userEvent.setup();
    http.send.mockResolvedValue(writeResponse({ warnings: ['will_be_passed', 'skipped_certification_off', 'moves_plan'] }));
    renderSection();
    const dialog = await openAdd(user);
    await user.type(within(dialog).getByLabelText('Name'), 'Late check');
    await user.click(within(dialog).getByTestId('project-step-submit'));
    const notice = await screen.findByTestId('project-step-notice');
    expect(within(notice).getAllByTestId('project-step-warning').map((p) => p.textContent)).toEqual([
      PROJECT_STEP_WARNING_COPY.will_be_passed,
      PROJECT_STEP_WARNING_COPY.skipped_certification_off,
      PROJECT_STEP_WARNING_COPY.moves_plan,
    ]);
    expect(notice).not.toHaveTextContent(/will_be_passed|moves_plan/);
  });

  it('recalc status copy follows the other project saves', () => {
    expect(recalcStatusCopy('queued', false)).toBe('Saved. The timeline is being recalculated.');
    expect(recalcStatusCopy('deferred', false)).toBe(MOVE_COPY.deferred);
    expect(recalcStatusCopy('deferred', true)).toBe(MOVE_COPY.manualDeferred);
    expect(recalcStatusCopy('skipped', false)).toMatch(/Recalculate schedule/);
  });

  it.each([
    'PROJECT_STEP_LIMIT', 'CYCLE', 'DUPLICATE_STEP_NAME', 'EMPTY_PREDECESSORS', 'PROJECT_STEP_NO_CHAMBER',
    'CHAMBER_NOT_IN_REGION', 'CHAMBERS_NOT_LAB', 'PROJECT_STEP_HAS_HELPERS', 'PROJECT_STEP_HAS_PROGRESS', 'BAD_PREDECESSOR',
  ])('a 422 %s shows readable copy in the dialog and keeps it open', async (code) => {
    const user = userEvent.setup();
    http.send.mockRejectedValue(new ApiError(422, 'refused', `raw ${code}`, code));
    renderSection();
    const dialog = await openAdd(user);
    await user.type(within(dialog).getByLabelText('Name'), 'Another');
    await user.click(within(dialog).getByTestId('project-step-submit'));
    const err = await within(dialog).findByTestId('project-step-error');
    const expected = PROJECT_STEP_ERROR_COPY[code] ?? API_ERROR_MESSAGES[code];
    expect(expected).toBeTruthy();
    expect(err).toHaveTextContent(expected!);
    expect(err).not.toHaveTextContent(code);
  });

  it('PROJECT_STEPS_PRESENT (hub change) has readable copy', () => {
    expect(API_ERROR_MESSAGES.PROJECT_STEPS_PRESENT).toMatch(/Remove the project's own steps first/);
  });

  it('edit: the served step pre-filled; kind locked with progress; only changed fields are sent', async () => {
    const user = userEvent.setup();
    http.send.mockResolvedValue(writeResponse({ step: STEPS[4]! }));
    renderSection();
    await stepsLoaded();
    await user.click(screen.getByTestId('project-step-edit-PS-8'));
    const dialog = await screen.findByTestId('project-step-dialog');
    expect(within(dialog).getByRole('heading', { name: 'Edit step: Salt spray' })).toBeInTheDocument();
    expect(within(dialog).getByTestId('project-step-kind')).toBeDisabled();
    expect(within(dialog).queryByTestId('project-step-after')).toBeNull();
    expect(await within(dialog).findByRole('checkbox', { name: 'Chamber GR-CH-1' })).toBeChecked();
    await user.clear(within(dialog).getByTestId('project-step-weeks'));
    await user.type(within(dialog).getByTestId('project-step-weeks'), '4');
    await user.click(within(dialog).getByTestId('project-step-submit'));
    await waitFor(() => expect(http.send).toHaveBeenCalledTimes(1));
    expect(http.send).toHaveBeenCalledWith('PATCH', '/projects/p-1/steps/PS-8', { weeks: 4 });
  });

  it('remove: confirm names the step; warns when progress is recorded; sends DELETE', async () => {
    const user = userEvent.setup();
    http.send.mockResolvedValue(writeResponse({ step: null }));
    renderSection();
    await stepsLoaded();
    await user.click(screen.getByTestId('project-step-remove-PS-8'));
    const dialog = await screen.findByTestId('project-step-remove-dialog');
    expect(within(dialog).getByRole('heading', { name: 'Remove Salt spray from this project?' })).toBeInTheDocument();
    expect(within(dialog).getByTestId('project-step-remove-progress')).toHaveTextContent(COPY.removeProgressWarning);
    expect(await seriousAxeViolations(dialog)).toEqual([]);
    await user.click(within(dialog).getByTestId('project-step-remove-confirm'));
    await waitFor(() => expect(http.send).toHaveBeenCalledWith('DELETE', '/projects/p-1/steps/PS-8'));
    expect(await screen.findByTestId('project-step-notice')).toHaveTextContent('Step Salt spray removed from this project.');
  });

  it('remove: no warning on an untouched step; a stage with actual weeks warns; an error stays in the dialog', async () => {
    const user = userEvent.setup();
    http.send.mockRejectedValue(new ApiError(404, 'gone', 'gone', 'PROJECT_STEP_NOT_FOUND'));
    const { unmount } = renderSection();
    await stepsLoaded();
    await user.click(screen.getByTestId('project-step-remove-PS-7'));
    let dialog = await screen.findByTestId('project-step-remove-dialog');
    expect(within(dialog).queryByTestId('project-step-remove-progress')).toBeNull();
    await user.click(within(dialog).getByTestId('project-step-remove-confirm'));
    expect(await within(dialog).findByTestId('project-step-remove-error')).toHaveTextContent(API_ERROR_MESSAGES.PROJECT_STEP_NOT_FOUND!);
    unmount();
    renderSection(true, [{ ...stage(2), step_id: 'PS-7', name: 'Customer sign-off', is_project_step: true, actual_start_week: 30 }]);
    await stepsLoaded();
    await user.click(screen.getByTestId('project-step-remove-PS-7'));
    dialog = await screen.findByTestId('project-step-remove-dialog');
    expect(within(dialog).getByTestId('project-step-remove-progress')).toBeInTheDocument();
  });
});
