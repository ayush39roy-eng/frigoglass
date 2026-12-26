import { describe, expect, it, vi } from 'vitest';
import { render } from '@testing-library/react';

import { seriousAxeViolations } from '@/test/axe';

import type { RegisterStep } from '../api/register-edits';
import { StepChips, type StepChipState } from './step-chips';

/**
 * P69-T04 (ADR 0078): a project-only step on the register's step chips is
 * marked "this project only" (name, tooltip, `data-project-step`) and shows
 * its whole id (`PS-7`), not a letter. Read from the served `is_project_step`.
 */

function chip(step: Partial<RegisterStep> & Pick<RegisterStep, 'step_code' | 'step_name'>): StepChipState {
  return {
    step: { kind: 'design', status: 'Not Started', step_excluded: false, applicable: true, excludable: true, is_current: false, ...step },
    excluded: false, changed: false, current: false, lockedReason: null, invalid: false,
  };
}

const CHIPS = [
  chip({ step_code: 'PDD-E', step_name: 'Design Detailing' }),
  chip({ step_code: 'PS-7', step_name: 'Customer sign-off', is_project_step: true }),
];

describe('Register step chips — project-only steps (P69)', () => {
  it.each([false, true])('readOnly=%s: the PS chip is marked and labelled by its id; a workflow step is not', async (readOnly) => {
    const { container } = render(<StepChips chips={CHIPS} onToggle={vi.fn()} compact readOnly={readOnly} label="Steps" />);
    const own = container.querySelector('[data-project-step="true"]');
    expect(own).not.toBeNull();
    expect(own).toHaveTextContent('PS-7');
    expect(own?.getAttribute('title') ?? '').toMatch(/this project only/i);
    expect(container.querySelectorAll('[data-project-step="true"]')).toHaveLength(1);
    // Read out too: the button's name, or the read-only chip's sr-only text.
    expect(`${own?.getAttribute('aria-label') ?? ''} ${own?.textContent ?? ''}`).toMatch(/this project only/i);
    expect(await seriousAxeViolations(container)).toEqual([]);
  });
});
