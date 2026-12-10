import { beforeEach, describe, expect, it, vi } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import { ApiError } from '@/lib/api/client';
import { API_ERROR_MESSAGES, apiErrorMessage } from '@/lib/api/error-messages';
import { seriousAxeViolations } from '@/test/axe';
import { renderWithProviders } from '@/test/render';
import { ROLE_MATRIX } from '@/test/roles';

import { STEP_CREATE_CODES, type StepCreateRequest, type WorkflowSettings } from '../api/types';
import {
  ADD_STEP_COPY,
  buildStepCreateRequest,
  defaultSuccessors,
  initialAddStepForm,
  precedenceIsDefault,
  stepAddedMessage,
} from '../lib/add-step';
import { settingsFixture } from '../test-fixtures';

/**
 * P64-T04 (ADR 0073, R64-1…R64-8): the "Add step" dialog on Workflow Settings →
 * Steps & precedence. Super Admin only (ADR 0058 pattern), defaults read from
 * the served precedence, the I69 warning on non-default precedence, error codes
 * as plain text, and the success toast.
 */

const api = vi.hoisted(() => ({ createStep: vi.fn() }));
vi.mock('../api/workflow-settings-api', async (importOriginal) => {
  const real = await importOriginal<typeof import('../api/workflow-settings-api')>();
  return { ...real, createStep: (...a: unknown[]) => api.createStep(...a) };
});

import { StepsTab } from './steps-tab';

vi.setConfig({ testTimeout: 30_000 });

const ADMIN = { roles: ['Admin' as const], permissions: ROLE_MATRIX.Admin };

let settings: WorkflowSettings;
const pddCats = () => settings.categories.filter((c) => c.workflow_id === 'PDD').map((c) => c.code);

function renderTab(options: { session?: typeof ADMIN; canWrite?: boolean } = {}) {
  const user = userEvent.setup();
  renderWithProviders(
    <StepsTab
      workflows={settings.workflows}
      categories={settings.categories}
      canWrite={options.canWrite ?? true}
      saving={false}
      onSave={vi.fn()}
    />,
    options.session === undefined ? {} : { session: options.session },
  );
  return user;
}

async function openDialog() {
  const user = renderTab();
  await user.click(screen.getByRole('button', { name: 'Add step' }));
  const dialog = await screen.findByTestId('add-step-dialog');
  return { user, dialog };
}

function checkedIds(group: HTMLElement): string[] {
  return within(group)
    .getAllByRole('checkbox')
    .filter((c) => c.getAttribute('aria-checked') === 'true')
    .map((c) => c.getAttribute('data-step') ?? '');
}

beforeEach(() => {
  vi.clearAllMocks();
  settings = settingsFixture();
});

describe('Add step — who sees it (R64-1, ADR 0058)', () => {
  it('a Super Admin sees "Add step"', () => {
    renderTab();
    expect(screen.getByRole('button', { name: 'Add step' })).toBeInTheDocument();
  });

  it('an Admin does not — not even with write rights on the tab', () => {
    renderTab({ session: ADMIN, canWrite: true });
    expect(screen.queryByRole('button', { name: 'Add step' })).not.toBeInTheDocument();
    expect(screen.queryByTestId('add-step-button')).not.toBeInTheDocument();
  });

  it('a Super Admin without write rights (read-only session) does not', () => {
    renderTab({ canWrite: false });
    expect(screen.queryByRole('button', { name: 'Add step' })).not.toBeInTheDocument();
  });
});

describe('Add step — the steps list', () => {
  it('tags a step the server marks `added` and lists it in sequence_order', () => {
    const pdd = settings.workflows[0]!;
    // PDD-O placed after E: sequence 6, the later steps shifted (R64-4).
    pdd.steps = pdd.steps.map((s) => (s.sequence_order >= 6 ? { ...s, sequence_order: s.sequence_order + 1 } : s));
    pdd.steps.push({
      step_id: 'PDD-O',
      code: 'SIGN_OFF',
      name: 'Customer sign-off',
      kind: 'elapsed',
      sequence_order: 6,
      predecessor_ids: ['PDD-E'],
      added: true,
    });
    pdd.steps = pdd.steps.map((s) => (s.step_id === 'PDD-F' ? { ...s, predecessor_ids: ['PDD-E', 'PDD-O'] } : s));
    renderTab();
    expect(screen.getByTestId('step-added-PDD-O')).toHaveTextContent('Added');
    expect(screen.queryByTestId('step-added-PDD-E')).not.toBeInTheDocument();
    const rows = screen.getAllByTestId(/^step-row-/).map((r) => r.getAttribute('data-testid'));
    expect(rows.slice(4, 7)).toEqual(['step-row-PDD-E', 'step-row-PDD-O', 'step-row-PDD-F']);
  });
});

describe('Add step — dialog defaults (R64-3)', () => {
  it('places the step after the last step, waiting for it, with 0 weeks per category and the help text', async () => {
    const { dialog } = await openDialog();
    expect(within(dialog).getByText(ADD_STEP_COPY.help)).toBeInTheDocument();
    expect(within(dialog).getByLabelText('Place after')).toHaveValue('PDD-N');
    expect(within(dialog).getByLabelText('Kind')).toHaveValue('design');
    expect(checkedIds(within(dialog).getByTestId('add-step-predecessors'))).toEqual(['PDD-N']);
    expect(checkedIds(within(dialog).getByTestId('add-step-successors'))).toEqual([]);
    for (const c of pddCats()) expect(within(dialog).getByTestId(`add-step-weeks-${c}`)).toHaveValue(0);
    // Room weeks only for a lab step.
    expect(within(dialog).queryByText('Room weeks (empty = Full)')).not.toBeInTheDocument();
    expect(within(dialog).queryByTestId('add-step-precedence-warning')).not.toBeInTheDocument();
  });

  it('"Place after" resets predecessors to that step and successors to the steps waiting for it', async () => {
    const { user, dialog } = await openDialog();
    await user.selectOptions(within(dialog).getByLabelText('Place after'), 'PDD-E');
    expect(checkedIds(within(dialog).getByTestId('add-step-predecessors'))).toEqual(['PDD-E']);
    expect(checkedIds(within(dialog).getByTestId('add-step-successors'))).toEqual(['PDD-F']);
    expect(within(dialog).queryByTestId('add-step-precedence-warning')).not.toBeInTheDocument();
  });

  it('a lab step shows a room-weeks column (empty = Full)', async () => {
    const { user, dialog } = await openDialog();
    await user.selectOptions(within(dialog).getByLabelText('Kind'), 'lab');
    expect(within(dialog).getByText('Room weeks (empty = Full)')).toBeInTheDocument();
    for (const c of pddCats()) {
      expect(within(dialog).getByTestId(`add-step-room-${c}`)).toHaveValue(null);
      expect(within(dialog).getByTestId(`add-step-room-${c}`)).toHaveAttribute('placeholder', 'Full');
    }
  });
});

describe('Add step — non-default precedence warning (I69)', () => {
  it('warns when a predecessor is added, and again when a successor is removed; not when back to default', async () => {
    const { user, dialog } = await openDialog();
    await user.selectOptions(within(dialog).getByLabelText('Place after'), 'PDD-E');
    const preds = within(dialog).getByTestId('add-step-predecessors');
    await user.click(within(preds).getByRole('checkbox', { name: 'PDD-C Business Case Approval' }));
    expect(within(dialog).getByTestId('add-step-precedence-warning')).toHaveTextContent(
      "This can move existing projects' plans after the next Recalculate.",
    );
    await user.click(within(preds).getByRole('checkbox', { name: 'PDD-C Business Case Approval' }));
    expect(within(dialog).queryByTestId('add-step-precedence-warning')).not.toBeInTheDocument();
    const succs = within(dialog).getByTestId('add-step-successors');
    await user.click(within(succs).getByRole('checkbox', { name: 'PDD-F Proof of Concept' }));
    expect(within(dialog).getByTestId('add-step-precedence-warning')).toBeInTheDocument();
  });

  it('a step ticked in both lists is flagged and blocks the save', async () => {
    const { user, dialog } = await openDialog();
    await user.selectOptions(within(dialog).getByLabelText('Place after'), 'PDD-E');
    await user.click(within(within(dialog).getByTestId('add-step-successors')).getByRole('checkbox', { name: 'PDD-E Design Detailing' }));
    expect(within(dialog).getByTestId('add-step-overlap')).toHaveTextContent('PDD-E');
    expect(within(dialog).getByRole('button', { name: 'Add step' })).toBeDisabled();
  });
});

describe('Add step — save', () => {
  it('sends null precedence for the defaults, the weeks per category; toasts "Step <name> added to <n> projects"', async () => {
    const next = settingsFixture();
    api.createStep.mockResolvedValue({ step_id: 'PDD-O', projects_updated: 212, settings: next });
    const { user, dialog } = await openDialog();
    await user.type(within(dialog).getByLabelText('Name'), '  Customer sign-off ');
    await user.selectOptions(within(dialog).getByLabelText('Place after'), 'PDD-E');
    const aPlus = within(dialog).getByTestId('add-step-weeks-A+');
    await user.clear(aPlus);
    await user.type(aPlus, '3');
    await user.click(within(dialog).getByRole('button', { name: 'Add step' }));
    await waitFor(() => expect(api.createStep).toHaveBeenCalledTimes(1));
    const [wf, body] = api.createStep.mock.calls[0] as [string, StepCreateRequest];
    expect(wf).toBe('PDD');
    expect(body).toEqual({
      name: 'Customer sign-off',
      code: null,
      kind: 'design',
      insert_after_step_id: 'PDD-E',
      predecessor_ids: null,
      successor_ids: null,
      weeks_by_category: Object.fromEntries(pddCats().map((c) => [c, c === 'A+' ? 3 : 0])),
    });
    expect(body).not.toHaveProperty('lab_hold_weeks_by_category');
    expect(await screen.findByTestId('step-added-toast')).toHaveTextContent('Step Customer sign-off added to 212 projects');
    await waitFor(() => expect(screen.queryByTestId('add-step-dialog')).not.toBeInTheDocument());
  });

  it('a blank name is refused in the browser and nothing is sent', async () => {
    const { user, dialog } = await openDialog();
    await user.click(within(dialog).getByRole('button', { name: 'Add step' }));
    expect(within(dialog).getByRole('alert')).toHaveTextContent(ADD_STEP_COPY.nameRequired);
    expect(api.createStep).not.toHaveBeenCalled();
  });

  it.each([
    ['DUPLICATE_STEP_NAME', 422],
    ['STEP_LIMIT', 422],
    ['CYCLE', 422],
    ['SUPER_ADMIN_ONLY', 403],
  ])('shows the plain message for %s', async (code, status) => {
    api.createStep.mockRejectedValue(new ApiError(status, 'refused', 'server detail', code));
    const { user, dialog } = await openDialog();
    await user.type(within(dialog).getByLabelText('Name'), 'Marketing Brief');
    await user.click(within(dialog).getByRole('button', { name: 'Add step' }));
    expect(await within(dialog).findByTestId('add-step-error')).toHaveTextContent(API_ERROR_MESSAGES[code]!);
    expect(screen.queryByTestId('step-added-toast')).not.toBeInTheDocument();
  });

  it('has no serious axe violations (default and lab with a warning)', async () => {
    const { user, dialog } = await openDialog();
    expect(await seriousAxeViolations(dialog)).toEqual([]);
    await user.selectOptions(within(dialog).getByLabelText('Kind'), 'lab');
    await user.click(within(within(dialog).getByTestId('add-step-predecessors')).getByRole('checkbox', { name: 'PDD-A Marketing Brief' }));
    expect(within(dialog).getByTestId('add-step-precedence-warning')).toBeInTheDocument();
    expect(await seriousAxeViolations(dialog)).toEqual([]);
  });
});

describe('Add step — error codes (lib/api/error-messages.ts)', () => {
  it.each(STEP_CREATE_CODES)('%s has a plain message (never the server detail)', (code) => {
    const msg = apiErrorMessage(new ApiError(422, 'x', 'raw server detail', code), 'fallback');
    expect(msg).toBe(API_ERROR_MESSAGES[code]);
    expect(msg).not.toContain('raw server detail');
    expect(msg).not.toMatch(/\b[A-Z]+_[A-Z_]+\b/);
  });
});

describe('Add step — request builder (lib/add-step.ts)', () => {
  it('sends non-default precedence in display order and room weeks only for lab (empty = Full = null)', () => {
    const steps = settings.workflows[0]!.steps;
    const cats = ['A+', 'A'];
    const form = {
      ...initialAddStepForm(steps, cats),
      name: 'Climate test',
      kind: 'lab' as const,
      afterId: 'PDD-E',
      predecessors: ['PDD-E', 'PDD-C'],
      successors: ['PDD-H', 'PDD-F'],
      weeks: { 'A+': '4', A: '2' },
      roomWeeks: { 'A+': '1', A: '' },
    };
    expect(precedenceIsDefault(steps, form)).toBe(false);
    expect(defaultSuccessors(steps, 'PDD-E')).toEqual(['PDD-F']);
    const body = buildStepCreateRequest(steps, form, cats);
    expect(body.predecessor_ids).toEqual(['PDD-C', 'PDD-E']);
    expect(body.successor_ids).toEqual(['PDD-F', 'PDD-H']);
    expect(body.weeks_by_category).toEqual({ 'A+': 4, A: 2 });
    expect(body.lab_hold_weeks_by_category).toEqual({ 'A+': 1, A: null });
  });

  it('pluralises the toast', () => {
    expect(stepAddedMessage('X', 1)).toBe('Step X added to 1 project');
    expect(stepAddedMessage('X', 0)).toBe('Step X added to 0 projects');
  });
});
