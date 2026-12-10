/**
 * P40-T01 (owner ask 2026-11-17): ONE colour per workflow step on the Timeline,
 * keyed by step code. The palette is the client's old Charter tool's 14 colours
 * by step index (`Charter.jsx`), with its duplicate fixed (slot 14 was the same
 * green as slot 9; it is now lime). The colours themselves live in
 * `styles/tokens.css` ("WORKFLOW STEP PALETTE", `--step-N` / `--step-ink-N`, light
 * and dark), so this map only says which slot a step code uses.
 *
 * Pure presentation: a colour is chosen from the served step code, never from a
 * computed value.
 *
 * P64 (ADR 0073, R64-11): a Super Admin may add steps O..Z to a workflow. Those
 * (and any other code outside A..N) take ONE neutral fallback colour, slot 0
 * (`--step-0` / `--step-ink-0`), and show their own letter. Lists of steps are
 * never built from {@link STEP_LETTERS}: they come from the served steps in
 * `sequence_order`.
 */

/** The 14 workbook steps that own a palette slot. Not the list of steps. */
export const STEP_LETTERS = ['A', 'B', 'C', 'D', 'E', 'F', 'G', 'H', 'I', 'J', 'K', 'L', 'M', 'N'] as const;
export type StepLetter = (typeof STEP_LETTERS)[number];
export type StepCode = `PDD-${StepLetter}` | `OEM-${StepLetter}`;

/** The old tool's palette, in slot order, as it ships in `tokens.css` (light
 *  theme). Documentation and tests only; rendering reads the CSS variables. */
export const STEP_PALETTE_HEX = [
  '#1A6FE0',
  '#8B7FFF',
  '#0D9488',
  '#00C9A7',
  '#F59E0B',
  '#E11D48',
  '#7C3AED',
  '#2563EB',
  '#059669',
  '#D97706',
  '#DB2777',
  '#4F46E5',
  '#0891B2',
  '#65A30D', // was #059669 (a duplicate of slot 9) in the old tool
] as const;

export interface StepColor {
  /** 1..14: the `--step-N` slot; 0 = the neutral fallback (added steps, P64). */
  slot: number;
  /** Bar fill, e.g. `hsl(var(--step-5))`. */
  fill: string;
  /** Label text on the fill (white or dark, AA 4.5:1). */
  ink: string;
  /** The step letter shown inside wide bars and in the legend. */
  letter: string;
}

/** P64: the neutral slot every step outside A..N shares. */
export const FALLBACK_STEP_SLOT = 0;

function entry(letter: string, index: number): StepColor {
  const slot = index + 1;
  return {
    slot,
    fill: `hsl(var(--step-${String(slot)}))`,
    ink: `hsl(var(--step-ink-${String(slot)}))`,
    letter,
  };
}

/** THE token map: step code → colour. PDD and OEM step N share slot N. */
export const STEP_COLORS: Readonly<Record<StepCode, StepColor>> = Object.fromEntries(
  (['PDD', 'OEM'] as const).flatMap((wf) => STEP_LETTERS.map((l, i) => [`${wf}-${l}`, entry(l, i)] as const)),
) as Record<StepCode, StepColor>;

export function isStepCode(code: string): code is StepCode {
  return Object.prototype.hasOwnProperty.call(STEP_COLORS, code);
}

/** The letter of a step id (`PDD-O` → `O`); the whole code when it has no `-`. */
export function stepLetter(code: string): string {
  const i = code.lastIndexOf('-');
  return i >= 0 ? code.slice(i + 1) : code;
}

/**
 * The colour of a served step. P64 (ADR 0073): a code outside A..N — a step a
 * Super Admin added (O..Z) — takes the neutral fallback slot 0 and keeps its own
 * letter. Never the slot of another step, so an added step is never mistaken
 * for a workbook one. (`sequenceOrder` is accepted for call-site compatibility
 * and no longer picks a slot.)
 */
export function stepColor(code: string, _sequenceOrder?: number): StepColor {
  if (isStepCode(code)) return STEP_COLORS[code];
  return entry(stepLetter(code), FALLBACK_STEP_SLOT - 1);
}

/**
 * P64: a sort key for step codes when no served `sequence_order` is at hand
 * (the load strip's `by_step`): the workflow (PDD first), then A..N by slot,
 * then added steps by letter.
 */
export function stepCodeSortKey(code: string): [number, number, string] {
  const wf = code.startsWith('OEM') ? 1 : 0;
  const slot = isStepCode(code) ? STEP_COLORS[code].slot : 100;
  return [wf, slot, stepLetter(code)];
}

export function compareStepCodes(a: string, b: string): number {
  const [wa, sa, la] = stepCodeSortKey(a);
  const [wb, sb, lb] = stepCodeSortKey(b);
  if (wa !== wb) return wa - wb;
  if (sa !== sb) return sa - sb;
  return la.localeCompare(lb) || a.localeCompare(b);
}

/** `hsl(var(--step-N) / a)` — a tint of the step colour. */
export function stepTint(color: StepColor, alpha: number): string {
  return `hsl(var(--step-${String(color.slot)}) / ${String(alpha)})`;
}

/** The per-slot hatch pattern id for actual bars (`GanttHatchDefs`). */
export function stepHatchId(slot: number): string {
  return `gantt-hatch-step-${String(slot)}`;
}

/** Step slots whose actual weeks a project row draws (for its hatch defs). */
export function actualSlots(
  steps: readonly {
    step_id: string;
    sequence_order: number;
    skipped: boolean;
    actual_start_week: number | null;
    actual_end_week: number | null;
  }[],
): number[] {
  return steps
    .filter((s) => !s.skipped && s.actual_start_week != null && s.actual_end_week != null)
    .map((s) => stepColor(s.step_id, s.sequence_order).slot);
}
