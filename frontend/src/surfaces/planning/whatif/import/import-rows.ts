import { isProjectStepId } from '@/lib/project-steps';
import { getCategoryCatalog, type CategoryCatalog } from '@/lib/category-catalog';
import type { ProjectCategory } from '@/types/enums';

import type { WhatIfHub } from '../../api/whatif-types';
import { OEM_HUBS } from '../scenario-schema';
import type {
  ImportLeadTime,
  ImportRosterEntry,
  ImportRow,
  ImportSimulateRequest,
  ImportStepEdit,
  ImportStepMeta,
  ImportWorkflow,
  ImportMode,
  PlanYearEndWeek,
} from './import-types';

/**
 * Review-step row editing and the `/simulate` body (P32-T06). These helpers only keep an
 * edited row self-consistent as an INPUT (its stage, category and step-week keys must belong
 * to its hub's workflow, contract B3 validation); every schedule figure still comes from the
 * server. Nothing here computes a week, a load or a count that is displayed as a result.
 */

/** OEM hubs run the OEM workflow (ADR 0042); every other hub runs PDD. */
export function workflowOfHub(hub: string): ImportWorkflow {
  return OEM_HUBS.includes(hub) ? 'OEM' : 'PDD';
}

/** OEM hubs share R&D-Greece's designers (ADR 0042); only orders the engineer picker. */
export function capacityHubOf(hub: string): string {
  return OEM_HUBS.includes(hub) ? 'R&D-Greece' : hub;
}

/** P33-T14: the served categories of a workflow, in rank order (`catalog`
 *  defaults to the mirrored `GET /reference/categories`). */
export function categoriesForWorkflow(
  wf: ImportWorkflow,
  catalog: CategoryCatalog = getCategoryCatalog(),
): readonly ProjectCategory[] {
  return catalog.codesForWorkflow(wf);
}

/** The workflow's steps in sequence order. */
export function stepsOfWorkflow(meta: readonly ImportStepMeta[], wf: ImportWorkflow): ImportStepMeta[] {
  return meta.filter((m) => m.workflow === wf).sort((a, b) => a.sequence_order - b.sequence_order);
}

/** "PDD-E" → "OEM-E" (same letter in the other workflow). P64 (ADR 0073): a
 *  step a Super Admin added (O..Z) exists per workflow, so with `known` (the
 *  target workflow's served step ids) a letter it lacks maps to null. */
export function remapStepId(stepId: string, wf: ImportWorkflow): string;
export function remapStepId(stepId: string, wf: ImportWorkflow, known: ReadonlySet<string>): string | null;
export function remapStepId(stepId: string, wf: ImportWorkflow, known?: ReadonlySet<string>): string | null {
  // P69 (ADR 0078): a project-only step (`PS-<n>`) belongs to its project, not
  // to a workflow: it is never remapped (the plan import ignores it, R69-10).
  if (isProjectStepId(stepId)) return known && known.size > 0 && !known.has(stepId) ? null : stepId;
  const letter = stepId.split('-').at(-1) ?? stepId;
  const id = `${wf}-${letter}`;
  return known && known.size > 0 && !known.has(id) ? null : id;
}

function mapCategory(cat: ProjectCategory, wf: ImportWorkflow): ProjectCategory {
  const allowed = categoriesForWorkflow(wf);
  if (allowed.includes(cat)) return cat;
  // Same letter in the other workflow ("B" ↔ "B-OEM"; "A+" → "A-OEM"), else the
  // workflow's last category in rank order.
  const candidates =
    wf === 'OEM' ? [`${cat}-OEM`, `${cat.replace(/\+$/, '')}-OEM`] : [cat.replace(/-OEM$/, '')];
  return allowed.find((c) => candidates.includes(c)) ?? allowed.at(-1) ?? cat;
}

export interface RowEditContext {
  lead_times: readonly ImportLeadTime[];
  steps_meta: readonly ImportStepMeta[];
}

function weeksFromLeadTime(lt: ImportLeadTime, steps: readonly ImportStepMeta[]): Record<string, number> {
  const out: Record<string, number> = {};
  for (const s of steps) out[s.step_id] = lt.weeks[s.step_id] ?? 0;
  return out;
}

/**
 * A row after the planner changed its hub and/or category. The file's own lead-time row
 * for the new (workflow, category) is used when the file has one (ADR 0044 §6); otherwise
 * the row keeps its weeks, re-keyed to the new workflow's step ids.
 */
export function withHubOrCategory(
  row: ImportRow,
  patch: { hub?: WhatIfHub; category?: ProjectCategory },
  ctx: RowEditContext,
): ImportRow {
  const hub = patch.hub ?? row.hub;
  const oldWf = workflowOfHub(row.hub);
  const wf = workflowOfHub(hub);
  const category = mapCategory(patch.category ?? row.category, wf);
  const wfSteps = stepsOfWorkflow(ctx.steps_meta, wf);
  const next: ImportRow = { ...row, hub, category };
  const known = new Set(wfSteps.map((st) => st.step_id));
  if (wf !== oldWf && row.stage_step_id !== null) next.stage_step_id = remapStepId(row.stage_step_id, wf, known);
  const categoryChanged = category !== row.category;
  if (!categoryChanged && wf === oldWf) return next;
  const labels = categoryChanged ? [category] : [row.lead_time_label, category];
  const lt = labels
    .map((label) => ctx.lead_times.find((l) => l.workflow === wf && l.label === label))
    .find((l) => l !== undefined);
  if (lt) {
    next.lead_time_label = lt.label;
    next.step_weeks = weeksFromLeadTime(lt, wfSteps);
  } else if (wf !== oldWf) {
    const remapped: Record<string, number> = {};
    for (const [id, w] of Object.entries(row.step_weeks)) {
      const to = remapStepId(id, wf, known);
      if (to !== null) remapped[to] = w;
    }
    next.step_weeks = remapped;
  }
  return next;
}

/** Roster for the engineer picker: the row's capacity hub first, then the others. */
export function rosterForRow(
  roster: readonly ImportRosterEntry[],
  hub: string,
): { own: ImportRosterEntry[]; others: ImportRosterEntry[] } {
  const cap = capacityHubOf(hub);
  const byName = (a: ImportRosterEntry, b: ImportRosterEntry) => a.name.localeCompare(b.name);
  return {
    own: roster.filter((e) => e.capacity_hub === cap).sort(byName),
    others: roster.filter((e) => e.capacity_hub !== cap).sort(byName),
  };
}

// --- Gantt edits ---------------------------------------------------------------------------

/**
 * Owner rule (2026-11-04): On Hold rows are not mapped, nor are Cancelled / Commercialized
 * (or Draft) ones. They arrive with `include=false`, cannot be included while their status
 * is one of these, and never appear in the results.
 */
export const NOT_MAPPED_STATUSES: ReadonlySet<string> = new Set(['On Hold', 'Cancelled', 'Commercialized', 'Draft']);

export function isMappedStatus(status: string): boolean {
  return !NOT_MAPPED_STATUSES.has(status);
}

/** A status change: to a not-mapped status excludes the row; back to a mapped one includes it again. */
export function withStatus(row: ImportRow, status: string): ImportRow {
  const was = isMappedStatus(row.status);
  const now = isMappedStatus(status);
  return { ...row, status, include: now ? (was ? row.include : true) : false };
}

/** Parse issue codes that mean the row has no usable engineer (highlighted on Review). */
export const ENGINEER_ISSUE_CODES: ReadonlySet<string> = new Set(['ENGINEER_MISSING', 'ENGINEER_UNKNOWN', 'ENGINEER_INACTIVE']);

export type EditMap = Record<string, ImportStepEdit>;

export function editKey(projectRef: string, stepId: string): string {
  return `${projectRef}|${stepId}`;
}

/** True when an edit sets nothing (it is then dropped from the map). */
export function isEmptyEdit(
  e: Pick<ImportStepEdit, 'duration_weeks' | 'start_not_before_week' | 'overlap_weeks'>,
): boolean {
  return e.duration_weeks === null && e.start_not_before_week === null && e.overlap_weeks === null;
}

/**
 * How many projects a file row becomes in the run (owner rule 2026-11-04, P32-R03): the
 * "Num of Projects" column is a project count, blank/1 → 1, n ≥ 2 → n when `expand` is on.
 * Mirrors the server's expansion (`services/whatif_import.py`); used to map refs and for the
 * Review chip / fallback tile only, never as a schedule figure.
 */
export function copiesOfRow(row: Pick<ImportRow, 'num_projects'>, expand: boolean): number {
  return expand && row.num_projects !== null && row.num_projects >= 2 ? row.num_projects : 1;
}

/**
 * Does `ref` (a result project ref) belong to file row `row` under the current expansion?
 * One copy → the ref is the row key; n copies → `<key>-<k>` with 1 ≤ k ≤ n (server keys).
 * A ref from the other expansion setting does not match, so toggling prunes its edits.
 */
export function refOfRow(ref: string, row: Pick<ImportRow, 'key' | 'num_projects'>, expand: boolean): boolean {
  const n = copiesOfRow(row, expand);
  if (n === 1) return ref === row.key;
  const prefix = `${row.key}-`;
  if (!ref.startsWith(prefix)) return false;
  const tail = ref.slice(prefix.length);
  if (!/^[1-9]\d*$/.test(tail)) return false;
  return Number(tail) <= n;
}

/**
 * Display-only fallback for the Review "Projects to schedule" tile when the parse does not
 * serve `counts.projects_after_expansion`: Σ copies over included, mapped rows.
 */
export function projectsToSchedule(rows: readonly ImportRow[], expand: boolean): number {
  return rows.reduce((acc, r) => (r.include && isMappedStatus(r.status) ? acc + copiesOfRow(r, expand) : acc), 0);
}

/**
 * The edits worth sending: an edit is dropped when its project is not in the run any more
 * (an excluded row, a plan project in "This file only" mode, a plan project a matched row
 * replaces). Kept edits are sent as they are, sorted for a stable body.
 */
export function editsForRequest(
  edits: EditMap,
  rows: readonly ImportRow[],
  options: { mode: ImportMode; expandMulti: boolean },
  excludedPlanIds: readonly string[] = [],
): ImportStepEdit[] {
  const excluded = new Set(excludedPlanIds);
  const replaced = new Set(
    rows.filter((r) => r.include && r.matched_project_id !== null).map((r) => r.matched_project_id as string),
  );
  return Object.values(edits)
    .filter((e) => {
      if (isEmptyEdit(e)) return false;
      const row = rows.find((r) => refOfRow(e.project_ref, r, options.expandMulti));
      if (row) return row.include;
      // A row key that no longer exists, or a copy of the other expansion setting.
      if (/^row-\d/.test(e.project_ref)) return false;
      if (options.mode === 'file_only') return false;
      // P41: a plan project unticked in the picker is out of both runs.
      if (excluded.has(e.project_ref)) return false;
      return !replaced.has(e.project_ref);
    })
    .sort((a, b) => a.project_ref.localeCompare(b.project_ref) || a.step_id.localeCompare(b.step_id));
}

export interface ImportOptions {
  mode: ImportMode;
  planYearEndWeek: PlanYearEndWeek;
  expandMulti: boolean;
  /**
   * P50 (ADR 0061 R49-7): "Plan from" f, an absolute week; null / absent = today's week (the
   * server's default, so nothing is sent).
   */
  planFromWeek?: number | null | undefined;
  /** P50 (R49-15): "Plan until" u; null / absent = the plan-year preset (nothing sent). */
  planUntilWeek?: number | null | undefined;
  /** P50 (R49-13 / R49-19): "Re-run on today's plan" — sends `plan_window_rerun: true`. */
  planWindowRerun?: boolean | undefined;
}

/**
 * The `/simulate` body. P41 (ADR 0055 D2): `excludedPlanIds` are the plan projects unticked
 * in the project picker. They are sent as `exclude_plan_project_ids` in merge mode only
 * (a 422 in file_only) and only when there is at least one, so an unpicked request is
 * byte-identical to the pre-P41 body. P50: the "Plan from" / "Plan until" weeks and the
 * re-run flag likewise only when set.
 */
export function buildSimulateRequest(
  rows: readonly ImportRow[],
  options: ImportOptions,
  edits: EditMap,
  excludedPlanIds: readonly string[] = [],
): ImportSimulateRequest {
  const exclude = options.mode === 'merge' ? [...new Set(excludedPlanIds)].sort() : [];
  return {
    mode: options.mode,
    plan_year_end_week: options.planYearEndWeek,
    expand_multi: options.expandMulti,
    rows: rows.map((r) => ({
      ...r,
      leader: r.leader.kind === 'new' ? { kind: 'new', name: r.leader.name.trim() } : r.leader,
    })),
    edits: editsForRequest(edits, rows, options, exclude),
    ...(exclude.length > 0 ? { exclude_plan_project_ids: exclude } : {}),
    ...windowFields(options),
  };
}

/**
 * P50 (ADR 0061, API_CONTRACT_P32 D2): the window keys, each only when it is not the
 * default, so a request without a chosen window is byte-identical to the pre-P50 body (and
 * its server-side digest). u equal to the preset means the plan year (R49-18) and is omitted.
 */
function windowFields(
  options: ImportOptions,
): Pick<ImportSimulateRequest, 'plan_from_week' | 'plan_until_week' | 'plan_window_rerun'> {
  const f = options.planFromWeek ?? null;
  const u = options.planUntilWeek ?? null;
  return {
    ...(f !== null ? { plan_from_week: f } : {}),
    ...(u !== null && (options.planYearEndWeek === null || u !== options.planYearEndWeek) ? { plan_until_week: u } : {}),
    ...(options.planWindowRerun === true ? { plan_window_rerun: true } : {}),
  };
}
