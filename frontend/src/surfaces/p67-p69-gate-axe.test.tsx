import { beforeEach, describe, expect, it, vi } from 'vitest';
import { renderHook, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import axe from 'axe-core';

import { renderWithProviders } from '@/test/render';
import { ApiError } from '@/lib/api/client';
import type { ProjectStepRead } from '@/lib/api/project-steps';
import type { Hub } from '@/lib/api/reference';
import type { PriorityMoveApi } from '@/components/shared/priority-move/priority-move-context';
import { MultiResourceBadge } from '@/components/shared/multi-resource-badge';
import { STEP_HELPER_COPY, type StepHelperRead } from '@/lib/step-helpers';

import type { ProjectRead } from './registration/api/types';
import { BandRankField, type ServedRanks } from './registration/components/band-rank-field';
import { useRequestBandRank } from './registration/components/band-rank-request';

/**
 * P67-69-T05 gate (qa-inspector): axe at EVERY impact (minor / moderate /
 * serious / critical) on the new P67 / P68 surfaces the builders checked only
 * at serious / critical: the continuous-rank field (ADR 0076), the
 * Multi-resource badge and the Step helpers field (ADR 0077). `color-contrast`
 * (no layout in jsdom) and `region` (component in isolation) are off, as in
 * `@/test/axe`. Plus the uncovered `kind: 'global'` branch of
 * `useRequestBandRank` (R67-6 `to_overall_rank`).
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

const HUB_ENGINEERS = [
  { id: 'eng-a', name: 'Anna Ioannou', hub_id: 'hub-1' },
  { id: 'eng-b', name: 'Ben Rao', hub_id: 'hub-1' },
];
const ALL_ENGINEERS = [...HUB_ENGINEERS, { id: 'eng-c', name: 'Chris Pappas', hub_id: 'hub-1' }, { id: 'eng-d', name: 'Dana Pop', hub_id: 'hub-ro' }];

function step(id: string, name: string, kind: ProjectStepRead['kind'], order: number): ProjectStepRead {
  return {
    step_id: id, code: id.slice(-1), name, kind, sequence_order: order, is_project_step: false,
    predecessor_ids: [], successor_ids: [], chamber_ids: [], weeks: 2, lab_hold_weeks: null,
    status: 'Not Started', step_excluded: false,
  };
}
const STEPS: ProjectStepRead[] = [
  step('PDD-A', 'Marketing Brief', 'design', 1),
  step('PDD-E', 'Design Detailing', 'design', 5),
  step('PDD-F', 'Proof of Concept', 'lab', 6),
  { ...step('PS-12', 'Customer sign-off', 'design', 7), is_project_step: true },
];

vi.mock('@/surfaces/registration/hooks/use-registration', () => ({
  useEngineerOptions: () => ({ data: HUB_ENGINEERS, isPending: false }),
}));
vi.mock('@/surfaces/registration/hooks/use-all-engineers', () => ({
  useAllActiveEngineers: () => ({ data: ALL_ENGINEERS, isPending: false }),
}));
vi.mock('@/lib/api/project-steps', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/lib/api/project-steps')>();
  return {
    ...real,
    useProjectSteps: () => ({ data: { project_id: 'p-1', workflow_id: 'PDD', steps: STEPS, project_step_count: 1, project_step_limit: 10 }, isError: false }),
  };
});

import { ProjectForm } from './registration/components/project-form';

const hubs: Hub[] = [{ id: 'hub-1', name: 'R&D-Greece', lab_region: 'Greece', is_oem: false, capacity_hub_id: null, capacity_hub_name: null }];
const SERVED: StepHelperRead[] = [
  { step_id: 'PDD-E', step_name: 'Design Detailing', engineer_id: 'eng-c', engineer_name: 'Chris Pappas', amount: 2, unit: 'weeks', help_days: 10, added_week: 31 },
  { step_id: 'PS-12', step_name: 'Customer sign-off', engineer_id: 'eng-d', engineer_name: 'Dana Pop', amount: 3, unit: 'days', help_days: 3, added_week: 31 },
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
    schedule_stale: false, workflow_id: 'PDD', created_at: '', updated_at: '', band_rank: 1, band_size: 28, hub_rank: 2, hub_band_size: 4, overall_rank: 33, overall_rank_first: 33, overall_rank_last: 60, hub_overall_rank: 12, hub_overall_rank_first: 11, hub_overall_rank_last: 14,
    step_helpers: SERVED,
    multi_resource: true,
    ...overrides,
  };
}

function host(): PriorityMoveApi {
  return { requestMove: vi.fn(), requestRankMove: vi.fn(), followPatch: vi.fn(), busy: false };
}

const ranks: ServedRanks = {
  overall_rank: 33, overall_rank_first: 33, overall_rank_last: 60,
  hub_overall_rank: 12, hub_overall_rank_first: 11, hub_overall_rank_last: 14,
};

beforeEach(() => {
  vi.clearAllMocks();
});

describe('P67 rank field (ADR 0076), axe at every impact', () => {
  it.each([
    ['editable, no hub filter', false, true],
    ['editable, hub filter', true, true],
    ['read-only', false, false],
  ])('%s: 0 violations', async (_label, hubFiltered, canMove) => {
    const { container } = renderWithProviders(
      <BandRankField
        mode="edit" savedPriority="P2" chosenPriority="P2" projectId="p9" projectName="Old cooler"
        status="In Development" ranks={ranks} hub="PD-India" hubFiltered={hubFiltered} host={host()} canMove={canMove}
      />,
    );
    expect(await allAxeViolations(container)).toEqual([]);
  });

  it('R67-6: kind "global" sends { to_overall_rank } only; out-of-range / unchanged / non-integer are not sent', () => {
    const api = host();
    const { result } = renderHook(() => useRequestBandRank(api));
    const target = { projectId: 'p9', projectName: 'Old cooler', priority: 'P2' as const, status: 'In Development' as const };
    const settled = vi.fn();
    result.current(target as never, 33, 40, settled, 'All hubs · P2', 'global');
    expect(api.requestRankMove).toHaveBeenCalledWith(
      expect.objectContaining({ projectId: 'p9' }),
      { to_overall_rank: 40 },
      expect.objectContaining({ position: 40, fromPosition: 33, scope: 'All hubs · P2' }),
    );
    for (const to of [33, 0, 2.5]) result.current(target as never, 33, to, settled, undefined, 'global');
    expect(api.requestRankMove).toHaveBeenCalledTimes(1);
    expect(settled).toHaveBeenCalledTimes(3);
    expect(settled).toHaveBeenCalledWith('cancelled');
  });
});

describe('P68 Multi-resource badge (ADR 0077), axe at every impact', () => {
  it('full, compact and not-counting variants: 0 violations, the name is always readable', async () => {
    const { container } = renderWithProviders(
      <div>
        <MultiResourceBadge />
        <MultiResourceBadge compact />
        <MultiResourceBadge countsTowardYear={false} />
        <MultiResourceBadge compact countsTowardYear={false} />
      </div>,
    );
    expect(await allAxeViolations(container)).toEqual([]);
    expect(screen.getAllByText(/Multi-resource/).length).toBeGreaterThanOrEqual(4);
  });
});

describe('P68 Step helpers field (ADR 0077), axe at every impact', () => {
  function renderEdit(p: ProjectRead, onSubmit = vi.fn().mockResolvedValue(undefined)) {
    renderWithProviders(<ProjectForm mode="edit" project={p} hubs={hubs} variant="inline" onOpenChange={vi.fn()} onSubmit={onSubmit} />);
    return onSubmit;
  }

  it('empty list: 0 violations', async () => {
    renderEdit(project({ step_helpers: [] }));
    expect(screen.getByTestId('step-helpers-empty')).toBeInTheDocument();
    expect(await allAxeViolations(screen.getByTestId('step-helpers-field'))).toEqual([]);
  });

  it('served rows, a blank row and the incomplete-row error: 0 violations', async () => {
    const user = userEvent.setup();
    const onSubmit = renderEdit(project());
    expect(screen.getAllByTestId('step-helper-row')).toHaveLength(2);
    expect(await allAxeViolations(screen.getByTestId('step-helpers-field'))).toEqual([]);
    await user.click(screen.getByRole('button', { name: STEP_HELPER_COPY.add }));
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    expect(await screen.findByTestId('step-helpers-error')).toHaveTextContent(STEP_HELPER_COPY.incomplete);
    expect(onSubmit).not.toHaveBeenCalled();
    expect(await allAxeViolations(screen.getByTestId('step-helpers-field'))).toEqual([]);
  });

  it('a server 422 on the field: 0 violations, readable copy, never the raw code', async () => {
    const user = userEvent.setup();
    renderEdit(project(), vi.fn().mockRejectedValue(new ApiError(422, 'refused', 'x', 'HELPER_LIMIT')));
    await user.type(within(screen.getAllByTestId('step-helper-row')[0]!).getByTestId('step-helper-amount'), '1');
    await user.click(screen.getByRole('button', { name: 'Save changes' }));
    const err = await screen.findByTestId('step-helpers-error');
    expect(err).not.toHaveTextContent('HELPER_LIMIT');
    expect(await allAxeViolations(screen.getByTestId('step-helpers-field'))).toEqual([]);
  });
});
