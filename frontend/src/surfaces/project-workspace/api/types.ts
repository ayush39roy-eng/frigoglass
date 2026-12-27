// PLACEHOLDER (P9 contract §7) — hand-authored mirror of the Project Workspace
// endpoints (`GET /projects/{id}/workspace`, stage PATCH, recalculate, files,
// comments, activity, mention search). The backend is built concurrently
// (P9-T03); reconciled against the regenerated OpenAPI in the P9 gate (P3-T07
// contract test). Same convention as every per-surface `api/types.ts`.

import type { EditBase } from '@/lib/api/edit-conflict';
import type {
  HardGateReason,
  HubName,
  ProjectPriority,
  ScheduleOutcome,
  WorkflowStepKind,
  WorkflowStepStatus,
} from '@/types/enums';
import type { Id } from '@/types/common';
import type { ProjectRead } from '@/surfaces/registration/api/types';
import type { DimensionScore } from '@/surfaces/matrix/api/types';

/** I13: a pure function of the active run's stored outcome — never derived here. */
export type WorkspaceHealth = 'on_track' | 'at_risk' | 'off_track' | 'left_out' | 'blocked' | 'unscheduled';

export interface WorkspaceProject extends ProjectRead {
  hub: HubName;
  /** `null` only when the leader id has no resolvable name (ADR 0028). */
  leader_engineer_name: string | null;
}

export interface WorkspaceSchedule {
  has_active_run: boolean;
  run_version: number | null;
  expected_end_week: number | null;
  projected_end_week: number | null;
  unconstrained_end_week: number | null;
  slip_weeks: number | null;
  within_year: boolean | null;
  left_out: boolean;
  schedule_stale: boolean;
  /** P42 (API_CONTRACT_P42 §3): null when the project has no outcome row in
   *  the active run. `health` is unchanged (I13); show `outcome_label` when set. */
  counts_toward_year?: boolean | null;
  not_scheduled_priority?: boolean | null;
  outcome?: ScheduleOutcome | null;
  /** P42: "Queued — fits by W40", "Not scheduled (P4)", …; null for a counting project. */
  outcome_label?: string | null;
  /** P42 (R42-1): the live band's label; null with no band. */
  priority_label?: string | null;
}

export interface WorkspaceStage {
  step_id: string;
  code: string;
  name: string;
  kind: WorkflowStepKind;
  sequence_order: number;
  predecessor_ids: string[];
  /** P30 (API_CONTRACT_P30 §3): the effective duration (user ?? effort ?? lead),
   *  except a lab step skipped only because certification testing is off shows
   *  its lead time. */
  duration_weeks: number;
  /** P30: the lead-time table value. */
  lead_time_weeks: number;
  /** P30: the USER's duration. P33 (ADR 0048): per-project timing is retired,
   *  so this is always served null; the field is dropped in P33-F01. */
  duration_override_weeks: number | null;
  /** P30: the step's share of the project's client effort figure
   *  (server-derived, 0 = skipped by the split); null = no split. */
  effort_weeks: number | null;
  /** P33 (contract Part G): the project's copied template length (0..104). */
  plan_weeks: number;
  /** P33 (Part G): the signed copied gap — negative = parallel, positive =
   *  wait, 0 = neither. Read-only. */
  gap_weeks: number;
  /** P33 (Part G, OR-1): the step's kind follows the project's own effort figure. */
  own_effort: boolean;
  skipped: boolean;
  planned_start_week: number | null;
  planned_end_week: number | null;
  actual_start_week: number | null;
  actual_end_week: number | null;
  status: WorkflowStepStatus;
  percent_complete: number;
  /** Server-derived remaining weeks (DOMAIN_RULES "Derived remaining duration"). */
  remaining_weeks: number | null;
  remaining_weeks_override: number | null;
  blocked_reason: string | null;
  assigned_engineer_name: string | null;
  assigned_chamber_code: string | null;
  overrun_weeks: number | null;
  /** P69 (ADR 0078): a project-only step (`PS-<n>`); `sequence_order` is then
   *  the project's row order. Served. */
  is_project_step?: boolean;
}

export interface WorkspacePriorityScore {
  /** P26 (ADR 0037): one entry per ACTIVE rubric dimension, in display order (as on Matrix rows). */
  dimension_scores: DimensionScore[];
  /** P26: active dimensions with no score ("incomplete"). */
  missing_dimension_keys: string[];
  /** P26: the rubric version the score was computed with. */
  rubric_version: number;
  hard_gates: HardGateReason[];
  /** P9-R03: nullable per `backend/schemas/workspace.py` — null until the
   *  score has been computed (e.g. not every dimension entered yet). */
  weighted_score: number | null;
  normalized_pct: number | null;
  /** P25-T03 (API_CONTRACT_P25 §5b): the band AFTER the hub's P1 capacity fill (ADR 0036). */
  suggested_band: ProjectPriority | null;
  /** P25-T03: the pure score band (≥ 70 P1, ≥ 55 P2, ≥ 40 P3, else P4). */
  score_band: ProjectPriority | null;
  /** P25-T03: promoted to P1 by the hub's capacity fill. */
  capacity_fill: boolean;
  /** P25-T03: the served reason for a fill decision, shown verbatim. */
  capacity_fill_reason: string | null;
}

export const FILE_CATEGORIES = [
  'Drawing',
  'Test Report',
  'Certification',
  'Costing',
  'Supplier Doc',
  'Photo',
  'Other',
] as const;
export type FileCategory = (typeof FILE_CATEGORIES)[number];

export interface FileRead {
  id: Id;
  display_name: string;
  category: FileCategory;
  description: string | null;
  version: number;
  size_bytes: number;
  content_type: string;
  uploaded_by_name: string | null;
  created_at: string;
  /** P70 (ADR 0079, R70-6): the step this file is attached to; null = the
   *  project level. Not checked against the live steps here: an id that is no
   *  longer a live step shows under "From removed or earlier steps" (R70-9). */
  step_id: string | null;
}

/** P70 (ADR 0079, R70-7): one live link on a step (`WorkspaceRead.step_links`).
 *  Rendered as text inside `<a target="_blank" rel="noopener noreferrer">`. */
export interface StepLinkRead {
  id: Id;
  step_id: string;
  url: string;
  title: string;
  created_by_name: string | null;
  created_at: string;
}

/** P70 (R70-7): `POST /projects/{id}/step-links` (strict, extra keys refused).
 *  `title` omitted = the server uses the host. */
export interface StepLinkCreateRequest {
  step_id: string;
  url: string;
  title?: string;
}

export interface CommentRead {
  id: Id;
  /** Rendered with the React-element-only Markdown subset (`lib/markdown.tsx`).
   *  The server's `body_html_sanitized` was removed in P9-R02 (security S-02). */
  body_md: string;
  author_name: string | null;
  author_user_id: Id;
  created_at: string;
  edited_at: string | null;
  /** Author and < 15 min since creation — decided by the server. */
  can_edit: boolean;
  mentioned_user_ids: Id[];
}

export type ActivityItem =
  | { kind: 'comment'; comment: CommentRead }
  | {
      kind: 'event';
      id: Id;
      occurred_at: string;
      actor_name: string | null;
      summary: string;
      audit_entry_id: Id;
    };

export interface WorkspaceResponse {
  project: WorkspaceProject;
  health: WorkspaceHealth;
  schedule: WorkspaceSchedule;
  /** Duration-weighted (I12), server-computed. `null` when the stages' total
   *  duration is 0 (nothing to weight) — shown as "No progress recorded", never 0%. */
  progress_pct: number | null;
  stages: WorkspaceStage[];
  priority_score: WorkspacePriorityScore | null;
  files: FileRead[];
  /** P70 (ADR 0079, R70-7): the live links of the project's steps. */
  step_links: StepLinkRead[];
  /** Latest 50, newest first. */
  activity: ActivityItem[];
}

export interface StagePatchRequest {
  /** P61 (ADR 0069): added centrally by `lib/api/defer-recalc.ts` when Auto-recalculate is Off. */
  defer_recalc?: boolean;
  status?: WorkflowStepStatus;
  percent_complete?: number;
  actual_start_week?: number | null;
  actual_end_week?: number | null;
  remaining_weeks_override?: number | null;
  blocked_reason?: string | null;
  /** P47 (ADR 0059 C1): the value each sent field had when the edit started. */
  base?: EditBase;
}

export interface RecalculateResponse {
  schedule_run_id: Id;
  task_id: string;
}

export interface FileUploadInput {
  file: File;
  display_name: string;
  category: FileCategory;
  description?: string | undefined;
  /** P70 (R70-6): attach the upload to this step (optional form field). */
  step_id?: string | undefined;
}

export interface FilePatchRequest {
  display_name?: string;
  category?: FileCategory;
  description?: string | null;
  /** P70 (R70-6): a step id attaches the file to it; null detaches it to the project level. */
  step_id?: string | null;
  /** P47 (ADR 0059 C1): the value as read of each field sent; `{}` = no check. */
  base?: EditBase;
}

export interface MentionCandidate {
  user_id: Id;
  display: string;
}

/** Server cap on a comment body (`CommentCreateRequest.body_md`, P9-R02). */
export const COMMENT_MAX_CHARS = 10_000;

/** 403 code when a comment is edited after the 15-minute window. */
export const EDIT_LOCKED_CODE = 'EDIT_LOCKED';

// --- Ask the agent (ADR 0014, P10-T02/T03) ---
// Hand-authored mirror of `backend/schemas/ask_agent.py`. Stateless: one
// question in, one plain-text answer out, no conversation state.

/** `POST /projects/{id}/ask-agent` body. Server caps `question` at 2000 chars. */
export const ASK_AGENT_QUESTION_MAX_CHARS = 2000;

export interface AskAgentRequest {
  question: string;
}

export interface AskAgentResponse {
  /** Plain prose, never Markdown/HTML (ADR 0014) — rendered as plain text,
   *  never `dangerouslySetInnerHTML`. */
  answer: string;
}

/** The 503 body shape is `{"error": "AGENT_UNAVAILABLE"}` — NOT the usual
 *  `{"detail","code"}` envelope (`api/routers/ask_agent.py` uses a raw
 *  `JSONResponse`) — so callers detect this by `status === 503` alone, not
 *  by `ApiError.code`. Kept as a named constant so a comparison never drifts
 *  into a magic number. */
export const ASK_AGENT_UNAVAILABLE_STATUS = 503;
