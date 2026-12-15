import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import axe from 'axe-core';

import { ApiError } from '@/lib/api/client';
import { renderWithProviders } from '@/test/render';

import type { RegisterStep } from './projects/api/register-edits';
import { StepChips, type StepChipState } from './projects/components/step-chips';
import { buildPopupPatch, currentStepOptions, currentStepMove, toggleExclusion } from './projects/lib/register-popup';
import { settingsFixture } from './workflow-settings/test-fixtures';

/**
 * P64-T05 / P65-T05 joint gate (qa-inspector).
 *
 * 1. axe over the Add step dialog (ADR 0073), counting EVERY impact level (minor / moderate / serious / critical), not only the
 *    serious filter of `@/test/axe` the builders used. (The ADR 0074 Leaders section was removed
 *    by P66, ADR 0075; the Leaders field is covered by `leaders-field.p66.test.tsx`.) `color-contrast` is off (jsdom has no
 *    layout) and `region` off (component in isolation), exactly as the shared helper.
 * 2. R64-11 on the Register: an added step (PDD-O, between E and F) shows as a chip in the
 *    served order, may be the current step, and its exclusion is sent in workflow order.
 */

async function allAxeViolations(node: Element): Promise<string[]> {
  const result = await axe.run(node, {
    rules: { 'color-contrast': { enabled: false }, region: { enabled: false } },
    resultTypes: ['violations'],
  });
  return result.violations.map(
    (v) => `${v.id} (${v.impact ?? 'unknown'}): ${v.nodes.map((n) => n.target.join(' ')).join(', ')}`,
  );
}

const http = vi.hoisted(() => ({ get: vi.fn(), send: vi.fn() }));
vi.mock('@/lib/api/client', async () => {
  const actual = await vi.importActual<typeof import('@/lib/api/client')>('@/lib/api/client');
  return {
    ...actual,
    apiGet: (...a: unknown[]) => http.get(...a),
    apiSend: (...a: unknown[]) => http.send(...a),
  };
});
const stepApi = vi.hoisted(() => ({ createStep: vi.fn() }));
vi.mock('./workflow-settings/api/workflow-settings-api', async (importOriginal) => {
  const real = await importOriginal<typeof import('./workflow-settings/api/workflow-settings-api')>();
  return { ...real, createStep: (...a: unknown[]) => stepApi.createStep(...a) };
});
vi.mock('@/surfaces/registration/hooks/use-registration', () => ({
  useEngineerOptions: () => ({
    data: [
      { id: 'eng-anna', name: 'Anna Ioannou', hub_id: 'hub-in' },
      { id: 'eng-ben', name: 'Ben Rao', hub_id: 'hub-in' },
    ],
    isPending: false,
  }),
}));

import { StepsTab } from './workflow-settings/components/steps-tab';

vi.setConfig({ testTimeout: 30_000 });

beforeEach(() => {
  vi.clearAllMocks();
});

// --- 1a. Add step dialog -------------------------------------------------------------

describe('Add step dialog — axe, every impact (ADR 0073)', () => {
  async function openDialog() {
    const user = userEvent.setup();
    const settings = settingsFixture();
    renderWithProviders(
      <StepsTab workflows={settings.workflows} categories={settings.categories} canWrite saving={false} onSave={vi.fn()} />,
    );
    await user.click(screen.getByRole('button', { name: 'Add step' }));
    return { user, dialog: await screen.findByTestId('add-step-dialog') };
  }

  it('default design form: 0 violations', async () => {
    const { dialog } = await openDialog();
    expect(await allAxeViolations(dialog)).toEqual([]);
  });

  it('lab kind with room weeks, the non-default warning and the both-lists overlap error: 0 violations', async () => {
    const { user, dialog } = await openDialog();
    await user.selectOptions(within(dialog).getByLabelText('Kind'), 'lab');
    await user.selectOptions(within(dialog).getByLabelText('Place after'), 'PDD-E');
    await user.click(
      within(within(dialog).getByTestId('add-step-successors')).getByRole('checkbox', { name: 'PDD-E Design Detailing' }),
    );
    expect(within(dialog).getByTestId('add-step-overlap')).toBeInTheDocument();
    expect(within(dialog).getByTestId('add-step-precedence-warning')).toBeInTheDocument();
    expect(await allAxeViolations(dialog)).toEqual([]);
  });

  it('blank-name error and a server error shown: 0 violations', async () => {
    const { user, dialog } = await openDialog();
    await user.click(within(dialog).getByRole('button', { name: 'Add step' }));
    expect(within(dialog).getByRole('alert')).toBeInTheDocument();
    expect(await allAxeViolations(dialog)).toEqual([]);
    stepApi.createStep.mockRejectedValue(new ApiError(422, 'x', 'dup', 'DUPLICATE_STEP_NAME'));
    await user.type(within(dialog).getByLabelText('Name'), 'Marketing Brief');
    await user.click(within(dialog).getByRole('button', { name: 'Add step' }));
    expect(await within(dialog).findByTestId('add-step-error')).toBeInTheDocument();
    expect(await allAxeViolations(dialog)).toEqual([]);
  });
});

// --- 2. Register: an added step's chip ----------------------------------------------------

const REG_STEPS: RegisterStep[] = [
  { step_code: 'PDD-D', step_name: 'Prototype', kind: 'design', status: 'Done', step_excluded: false, applicable: true, excludable: false, is_current: false },
  { step_code: 'PDD-E', step_name: 'Design detailing', kind: 'design', status: 'In Progress', step_excluded: false, applicable: true, excludable: true, is_current: true },
  { step_code: 'PDD-O', step_name: 'Tooling review', kind: 'design', status: 'Not Started', step_excluded: false, applicable: true, excludable: true, is_current: false },
  { step_code: 'PDD-F', step_name: 'Safety lab', kind: 'lab', status: 'Not Started', step_excluded: false, applicable: true, excludable: true, is_current: false },
  // An existing project's 0-week copy (R64-7): served as a 0-length step.
  { step_code: 'PDD-P', step_name: 'Soak room', kind: 'lab', status: 'Skipped', step_excluded: false, applicable: false, excludable: false, is_current: false },
];

function chipStates(steps: RegisterStep[]): StepChipState[] {
  return steps.map((step) => ({
    step,
    excluded: step.step_excluded,
    changed: false,
    current: step.is_current,
    lockedReason: step.applicable ? (step.status === 'Done' ? 'done' : null) : 'not applicable',
    invalid: false,
  }));
}

describe('Register — an added step (R64-11)', () => {
  it('shows PDD-O as a chip in the served order, toggleable; a 0-week added copy is N/A; axe clean', async () => {
    const onToggle = vi.fn();
    const user = userEvent.setup();
    const { container } = render(<StepChips chips={chipStates(REG_STEPS)} onToggle={onToggle} label="Steps of Cooler A" />);
    const buttons = within(screen.getByTestId('step-chips')).getAllByRole('button');
    expect(buttons.map((b) => b.getAttribute('aria-label') ?? b.textContent)).toHaveLength(5);
    const names = buttons.map((b) => b.getAttribute('aria-label') ?? b.textContent ?? '');
    expect(names.findIndex((n) => n.includes('PDD-O'))).toBe(2);
    const o = screen.getByRole('button', { name: /^Exclude PDD-O Tooling review, design step/ });
    expect(o).toBeEnabled();
    await user.click(o);
    expect(onToggle).toHaveBeenCalledWith('PDD-O');
    const p = screen.getByRole('button', { name: /^Exclude PDD-P Soak room, lab step/ });
    expect(p).toBeDisabled();
    expect(p).toHaveAttribute('data-state', 'na');
    expect(await allAxeViolations(container)).toEqual([]);
  });

  it('the added step may be the current step and its exclusion is sent in workflow order', () => {
    const base = {
      status: 'In Development' as const,
      hub_id: 'hub-1',
      leader_engineer_id: 'eng-1',
      actual_start_week: 20,
      actual_end_week: null,
      design_effort_weeks: null,
      lab_effort_weeks: null,
      certification_testing_required: true,
      current_step_code: 'PDD-E',
      excluded: Object.fromEntries(REG_STEPS.map((s) => [s.step_code, s.step_excluded])),
    };
    const options = currentStepOptions(REG_STEPS, base).map((s) => s.step_code);
    expect(options).toEqual(['PDD-D', 'PDD-E', 'PDD-O', 'PDD-F']);
    expect(currentStepMove(REG_STEPS, 'PDD-E', 'PDD-O')).toBe('forward');
    let draft = toggleExclusion(base, {}, 'PDD-F');
    draft = toggleExclusion(base, draft, 'PDD-O');
    const order = REG_STEPS.map((s) => s.step_code);
    expect(buildPopupPatch('p-1', base, draft, order)?.step_exclusions).toEqual([
      { step_code: 'PDD-O', step_excluded: true },
      { step_code: 'PDD-F', step_excluded: true },
    ]);
  });
});
