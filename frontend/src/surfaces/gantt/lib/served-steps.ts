import { isProjectStepId } from '@/lib/project-steps';

import type { GanttProjectRow } from '../api/types';

/**
 * P64 (ADR 0073, R64-11): the steps the Timeline lists (legend, step chips)
 * are the SERVED steps of the rows, in the served `sequence_order` — steps a
 * Super Admin added (O..Z) included. Nothing here is a fixed list of letters.
 */

/** One served step of the legend / chips: id, name and served display order. */
export interface ServedStepInfo {
  name: string;
  sequenceOrder: number;
  /** P69 (ADR 0078): the served `is_project_step` (a `PS-<n>` step of one project). */
  isProjectStep?: boolean;
}

/** P69: the legend group of project-only steps. */
export const PROJECT_STEP_GROUP = 'PS' as const;

/**
 * P64 (ADR 0073, R64-11): every step the rows carry, by workflow, each list in
 * the served `sequence_order` — steps a Super Admin added (O..Z) included. No
 * fixed list of letters.
 */
export function servedStepsByWorkflow(
  steps: ReadonlyMap<string, ServedStepInfo>,
): { wf: 'PDD' | 'OEM' | typeof PROJECT_STEP_GROUP; codes: string[] }[] {
  const workflows = (['PDD', 'OEM'] as const).map((wf) => ({
    wf,
    codes: [...steps.entries()]
      .filter(([code, info]) => code.startsWith(`${wf}-`) && info.isProjectStep !== true)
      .sort(([a, x], [b, y]) => x.sequenceOrder - y.sequenceOrder || a.localeCompare(b))
      .map(([code]) => code),
  }));
  // P69 (ADR 0078): each project-only step belongs to one project, so its
  // row order means nothing across projects; listed by id.
  const own = {
    wf: PROJECT_STEP_GROUP,
    codes: [...steps.entries()]
      .filter(([code, info]) => info.isProjectStep === true || isProjectStepId(code))
      .map(([code]) => code)
      .sort((a, b) => a.localeCompare(b, undefined, { numeric: true })),
  };
  return [...workflows, own].filter((g) => g.codes.length > 0);
}

/** The served steps of the rows (first occurrence wins), keyed by step id. */
export function servedStepInfo(rows: readonly GanttProjectRow[]): Map<string, ServedStepInfo> {
  const out = new Map<string, ServedStepInfo>();
  for (const r of rows) {
    for (const st of r.steps) {
      if (!out.has(st.step_id)) {
        out.set(st.step_id, {
          name: st.step_name,
          sequenceOrder: st.sequence_order,
          ...(st.is_project_step === true ? { isProjectStep: true } : {}),
        });
      }
    }
  }
  return out;
}

