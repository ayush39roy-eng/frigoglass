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
}

/**
 * P64 (ADR 0073, R64-11): every step the rows carry, by workflow, each list in
 * the served `sequence_order` — steps a Super Admin added (O..Z) included. No
 * fixed list of letters.
 */
export function servedStepsByWorkflow(
  steps: ReadonlyMap<string, ServedStepInfo>,
): { wf: 'PDD' | 'OEM'; codes: string[] }[] {
  return (['PDD', 'OEM'] as const)
    .map((wf) => ({
      wf,
      codes: [...steps.entries()]
        .filter(([code]) => code.startsWith(`${wf}-`))
        .sort(([a, x], [b, y]) => x.sequenceOrder - y.sequenceOrder || a.localeCompare(b))
        .map(([code]) => code),
    }))
    .filter((g) => g.codes.length > 0);
}

/** The served steps of the rows (first occurrence wins), keyed by step id. */
export function servedStepInfo(rows: readonly GanttProjectRow[]): Map<string, ServedStepInfo> {
  const out = new Map<string, ServedStepInfo>();
  for (const r of rows) {
    for (const st of r.steps) {
      if (!out.has(st.step_id)) out.set(st.step_id, { name: st.step_name, sequenceOrder: st.sequence_order });
    }
  }
  return out;
}

