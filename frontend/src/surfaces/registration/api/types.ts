// PLACEHOLDER — hand-authored mirror of backend/schemas/project.py. P3's OpenAPI
// schema is not generated into this repo yet (see src/lib/api/README.md and the
// P4-T01 docs/MEMORY.md carry-forward note). P3-T07's contract test is the
// backstop for drift between these shapes and the real schema.
//
// Terminology note (P4-T06): "hard gate" here means the Project Registration
// required-fields gate (`docs/PROJECT_AND_STACK.md` §2: "Hard gates enforce
// required fields before a project can leave draft status" —
// `backend/services/project_hard_gates.py`). This is a DIFFERENT concept from
// the Prioritization Matrix's "hard gate → force P1" band override
// (`docs/DOMAIN_RULES.md` "Hard gates (override band, force P1)",
// `frontend/src/surfaces/matrix/components/hard-gate-badge.tsx`,
// `@/types/enums`'s `HardGateReason`). Do not conflate the two — this module
// never imports `HardGateReason`.

import type {
  ProjectCategory,
  ProjectPriority,
  ProjectStatus,
  ProjectType,
  ScoringTag,
  WorkflowId,
} from '@/types/enums';
import type { Id } from '@/types/common';
import type { LeaderTeamMember } from '@/lib/leader-team';
import type { StepHelperRead, StepHelperWrite } from '@/lib/step-helpers';

/** `POST /projects` request body (→ `backend/schemas/project.py::ProjectCreateRequest`).
 *  Only `name` and `hub_id` are required — every other field may be filled in
 *  later while the project sits in `Draft`. `extra="forbid"` server-side. */
export interface ProjectCreateRequest {
  name: string;
  external_code?: string | null;
  hub_id: Id;
  /** One leader only (a team of exactly this engineer, R66-3). The form sends
   *  `leader_engineer_ids` instead. */
  leader_engineer_id?: Id | null;
  /** P66 (ADR 0075, R66-1…R66-3): the whole leader team, ordered; the first is
   *  the main leader. [] = no leader. 1..8 distinct, active, eligible engineers
   *  (422 `LEADER_DUPLICATE` / `LEADER_TEAM_TOO_LARGE` / `LEADER_INACTIVE`). */
  leader_engineer_ids?: Id[];
  category?: ProjectCategory | null;
  type?: ProjectType | null;
  priority?: ProjectPriority | null;
  actual_start_week?: number | null;
  delay_weeks?: number;
  reg_year?: number | null;
  carry_over?: boolean;
  comments?: string | null;
  /** Commercially sensitive — encrypted at rest server-side. Never log this
   *  value (CLAUDE.md). */
  customer_name?: string | null;
  /** Commercially sensitive — encrypted at rest server-side. Never log this
   *  value (CLAUDE.md). */
  tcogs_eur?: number | null;
  /** Commercially sensitive — encrypted at rest server-side. Never log this
   *  value (CLAUDE.md). */
  selling_price_eur?: number | null;
  /** Commercially sensitive — encrypted at rest server-side. Never log this
   *  value (CLAUDE.md). */
  gross_margin_pct?: number | null;
  capex_keur?: number | null;
  rm_savings_keur?: number | null;
  // PLACEHOLDER (P9 contract §6) — the four new project fields.
  /** "Expected completion (week)" — charter column "Project End Date - LATEST".
   *  Feeds `expected_end_week` on the Gantt (DOMAIN_RULES "Expected vs projected
   *  completion"); null → the process-derived unconstrained finish is used. */
  target_end_week?: number | null;
  /** Default true. When false the workflow's lab steps are skipped (ADR 0007 §5). */
  certification_testing_required?: boolean;
  /** @deprecated R13 (ADR 0041): kept stored one release; nothing reads it. */
  estimated_design_weeks?: number | null;
  estimated_lab_weeks?: number | null;
  /** P30 (ADR 0041, API_CONTRACT_P30 §2): the client's effort figures (workbook
   *  col 16 "Process Design Man Week" / col 21 "Lab Weeks- Process Derived"),
   *  0..9999.99, at most 2 dp. They drive the schedule AND the load (R1): the
   *  server splits them over the steps (R2). null clears the figure (the
   *  lead-time table applies). 422 `EFFORT_SPLIT_REJECTED` when a step would
   *  exceed 104 weeks. Not financial. */
  design_effort_weeks?: number | null;
  lab_effort_weeks?: number | null;
  /** P27 (ADR 0038, API_CONTRACT_P27 §2/§3): "project nature" tags, any
   *  combination. On PATCH this is the FULL new set (omit = unchanged; null is a
   *  422). A newly set tag makes the server pre-fill its dimension with 5. */
  scoring_tags?: ScoringTag[];
  /** P68 (ADR 0077, R68-1…R68-3): the FULL helper list (`[]` = none; omitted =
   *  unchanged). `base` field `step_helpers` (compared as a set). 422
   *  `HELPER_*` / `UNKNOWN_HELPER`. The form sends it in edit mode only. */
  step_helpers?: StepHelperWrite[];
}

/** `PATCH /projects/{id}` request body (→ `ProjectUpdateRequest`). Partial —
 *  every field optional, including `hub_id` (unlike `ProjectCreateRequest`,
 *  where it is required to create the row in the first place). A key present
 *  in the JSON body is treated as an explicit set server-side (Pydantic
 *  `exclude_unset`). Deliberately excludes `frozen` (Gantt-only) and `status`
 *  (leaving Draft goes through `POST /projects/{id}/submit`, which runs the
 *  hard-gate check — setting `status` away from Draft here 400s).
 *  `project-form.tsx` always sends every field on save (a full-form
 *  overwrite, not a sparse diff), so in practice this surface's own PATCH
 *  bodies always include `hub_id` too — the type is optional to match the
 *  backend schema precisely, not because this surface omits it. */
export type ProjectUpdateRequest = Partial<ProjectCreateRequest>;

/** `GET /projects` / `GET /projects/{id}` (→ `ProjectRead` / `ProjectListItem`,
 *  currently identical shapes). */
export interface ProjectRead {
  id: Id;
  name: string;
  external_code: string | null;
  hub_id: Id;
  leader_engineer_id: Id | null;
  /** P29 (ADR 0042 §7, API_CONTRACT_P29 §6): true when the leader was assigned
   *  by the seed / migration, not by a person. Shown as a "Provisional" badge
   *  next to the leader. Not writable; a PATCH to a different leader clears it. */
  leader_is_provisional: boolean;
  /** P66 (ADR 0075, R66-1): the leader team, ordered; the first is the main
   *  leader (`leader_engineer_id`). Empty when there is no leader. Served. */
  leaders: LeaderTeamMember[];
  category: ProjectCategory | null;
  type: ProjectType | null;
  priority: ProjectPriority | null;
  status: ProjectStatus;
  /** P57-T02 (ADR 0067), optional: false for a Commercialized / Cancelled
   *  project (its stored `priority` is kept but shown as "Not applicable"). */
  priority_applicable: boolean;
  frozen: boolean;
  actual_start_week: number | null;
  /** P35-T01: the week the project actually finished (≥ 1, never before
   *  `actual_start_week`, else 422 `ACTUAL_END_BEFORE_START`). Not a scheduler input. */
  actual_end_week: number | null;
  delay_weeks: number;
  reg_year: number | null;
  carry_over: boolean;
  comments: string | null;
  customer_name: string | null;
  tcogs_eur: number | null;
  selling_price_eur: number | null;
  gross_margin_pct: number | null;
  capex_keur: number | null;
  rm_savings_keur: number | null;
  // PLACEHOLDER (P9 contract §6).
  target_end_week: number | null;
  certification_testing_required: boolean;
  estimated_design_weeks: number | null;
  estimated_lab_weeks: number | null;
  /** P30 (ADR 0041, API_CONTRACT_P30 §2): the client's effort figures, 2 dp.
   *  Writable (see `ProjectCreateRequest`). */
  design_effort_weeks: number | null;
  lab_effort_weeks: number | null;
  /** P30: display only (workbook cols 22 / 17 / 23 / 24 / 3). Never written. */
  safety_lab_weeks: number | null;
  actual_design_weeks: number | null;
  actual_testing_weeks: number | null;
  safety_certification_required: boolean;
  /** Col 3 "Project to be considered for Capacity Calculation" = Y. */
  capacity_flag: boolean;
  /** ADR 0035: the client workbook's charter fields, as written. Read-only —
   *  not on `ProjectCreateRequest` / `ProjectUpdateRequest` (a write is 422).
   *  Never a scheduling input. */
  plant: string | null;
  requesting_department: string | null;
  product_type: string | null;
  /** P27 (API_CONTRACT_P27 §5): canonical order, [] when none. */
  scoring_tags: ScoringTag[];
  /** P27: the dimension keys those tags pre-fill (served; the "from
   *  registration" hint). Reflects the tags, not whether the score is still 5. */
  tag_dimension_keys: string[];
  /** Progress or settings changed since the active run (ADR 0006 / P9). */
  schedule_stale: boolean;
  /** `PDD` | `OEM`, a function of the hub (ADR 0007). */
  workflow_id: WorkflowId;
  created_at: string;
  updated_at: string;
  /** P54 (ADR 0064 R1): read-only. Position in the FULL priority band (dense
   *  1..n, all hubs), the same as the Priority board card's `band_rank`; null
   *  when not a band member. Changed only via `POST /projects/{id}/band-rank`
   *  (never sent in create / PATCH / register edits: 422). */
  band_rank: number | null;
  /** P54: the number of ranked projects in that band (the full band's `n`);
   *  null exactly when `band_rank` is null. "Rank in P1: band_rank of band_size". */
  band_size: number | null;
  /** P60 (ADR 0068): read-only, derived. Position among the projects of the SAME
   *  hub in the same band, in `band_rank` order (1..`hub_band_size`); null exactly
   *  when `band_rank` is null. Shown first everywhere a rank is shown. */
  hub_rank: number | null;
  /** P60: the number of ranked projects of this hub in the band; null with no hub rank. */
  hub_band_size: number | null;
  /** P67 (ADR 0076 R67-2): read-only, derived. The rank number running on
   *  across the bands P1, P2, P3, P4, Q (full band, every hub): if P1's last is
   *  32, P2's first is 33. Null exactly when `band_rank` is null. Shown in place
   *  of `band_rank` everywhere (the global number, on hover). */
  overall_rank: number | null;
  /** P67 (R67-4): this band's range in overall numbers ("P2 ranks are 33–60"). */
  overall_rank_first: number | null;
  overall_rank_last: number | null;
  /** P67 (R67-3): the same inside the project's hub, shown in place of `hub_rank`. */
  hub_overall_rank: number | null;
  /** P67 (R67-4): the hub's range in its band, in hub overall numbers. */
  hub_overall_rank_first: number | null;
  hub_overall_rank_last: number | null;
  /** P68 (ADR 0077, R68-1): the helpers on the project's design steps, sorted
   *  by (step_id, engineer_id). Served; optional on the wire (default []). */
  step_helpers?: StepHelperRead[];
  /** P68 (R68-8 as ruled): the project schedules first, like a VIP (a leader
   *  team of 2+, or a helper on a step with work left). Served from the active
   *  run; never worked out here. */
  multi_resource?: boolean;
}

export type ProjectListItem = ProjectRead;

/** `GET /projects/{id}/hard-gate-status` (→ `HardGateStatus`). The single
 *  source of truth for whether a Draft project may leave Draft — the frontend
 *  never recomputes this list itself (Invariant I9's spirit: a gating decision
 *  is exactly the kind of thing that must not have two implementations). See
 *  `components/required-fields-hint.ts` for the client-side *responsiveness*
 *  mirror (asterisks on the form) — that mirror is explicitly not authoritative. */
export interface HardGateStatus {
  can_leave_draft: boolean;
  missing_fields: string[];
}

/** `POST /projects/{id}/submit` request body (→ `ProjectSubmitRequest`).
 *  `target_status` must be one of the four schedulable statuses — never
 *  Draft/Commercialized/On Hold. */
export interface ProjectSubmitRequest {
  target_status: ProjectStatus;
}
