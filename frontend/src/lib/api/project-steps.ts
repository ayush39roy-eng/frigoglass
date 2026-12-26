/**
 * P69 (ADR 0078, DOMAIN_RULES "Project-only steps" R69-1…R69-10): the steps of
 * ONE project and the add / edit / remove of its project-only steps.
 *
 *   GET    /projects/{id}/steps            → ProjectStepsRead
 *   POST   /projects/{id}/steps            → ProjectStepWriteResponse (201)
 *   PATCH  /projects/{id}/steps/{step_id}  → ProjectStepWriteResponse
 *   DELETE /projects/{id}/steps/{step_id}  → ProjectStepWriteResponse (step null)
 *
 * Hand-authored mirror of `backend/schemas/project_only_steps.py`, pinned by
 * `backend/tests/test_openapi_frontend_contract.py`. No business logic: the
 * order, the DAG checks, the weeks and the warnings are the server's.
 */

import { useMutation, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query';

import { queryKeys } from '@/lib/query-keys';
import { invalidateRunDerivedQueries } from '@/lib/use-schedule-run-follow';
import type { Id } from '@/types/common';
import type { WorkflowStepKind } from '@/types/enums';

import { apiGet, apiSend, ApiError, type ApiRequestOptions } from './client';

/** One live step of the project (workflow or project-only), in the project's row order. */
export interface ProjectStepRead {
  step_id: string;
  code: string;
  name: string;
  kind: WorkflowStepKind;
  /** The project's row order (1..36). */
  sequence_order: number;
  /** True for a project-only step (`PS-<n>`). */
  is_project_step: boolean;
  /** The project's DAG: a workflow step's template predecessors plus the
   *  project-only steps it waits for here. */
  predecessor_ids: string[];
  /** Project-only steps only (else []). */
  successor_ids: string[];
  /** Project-only lab steps only (else []). */
  chamber_ids: Id[];
  /** The project's own length (`plan_weeks`). */
  weeks: number;
  lab_hold_weeks: number | null;
  status: string;
  step_excluded: boolean;
}

export interface ProjectStepsRead {
  project_id: Id;
  workflow_id: string;
  steps: ProjectStepRead[];
  /** Live project-only steps, and the R69-10 limit (10). */
  project_step_count: number;
  project_step_limit: number;
}

/** R69-3 (as ruled): the warnings an add or edit returns. */
export type ProjectStepWarning = 'will_be_passed' | 'skipped_certification_off' | 'moves_plan';

export interface ProjectStepWriteResponse {
  /** The step written; null after a removal. */
  step: ProjectStepRead | null;
  steps: ProjectStepsRead;
  warnings: ProjectStepWarning[];
  /** `queued` / `deferred` / `not_needed` (ADR 0015). */
  recalc_status: string;
  schedule_run_id?: Id | null;
}

/** `POST /projects/{id}/steps`. Strict, `extra="forbid"`. */
export interface ProjectStepCreateRequest {
  name: string;
  /** `^[A-Z][A-Z0-9_]{0,29}$`; null / omitted = made from the name. */
  code?: string | null;
  kind: WorkflowStepKind;
  insert_after_step_id: string;
  /** null / omitted = `[insert_after_step_id]`. */
  predecessor_ids?: string[] | null;
  /** null / omitted = the steps that waited for the "after" step. */
  successor_ids?: string[] | null;
  /** 0..104 (default 0). */
  weeks?: number;
  /** Lab only: 0..weeks, null = Full. */
  lab_hold_weeks?: number | null;
  /** Lab only: chambers of the project's lab region; required when weeks > 0 and room ≠ 0. */
  chamber_ids?: Id[] | null;
}

/** `PATCH /projects/{id}/steps/{step_id}`: any subset; a field not sent is unchanged. */
export interface ProjectStepUpdateRequest {
  name?: string | null;
  code?: string | null;
  kind?: WorkflowStepKind | null;
  predecessor_ids?: string[] | null;
  successor_ids?: string[] | null;
  weeks?: number | null;
  lab_hold_weeks?: number | null;
  chamber_ids?: Id[] | null;
}

type FetchCtx = Pick<ApiRequestOptions, 'signal'>;

function stepsPath(projectId: Id): string {
  return `/projects/${encodeURIComponent(projectId)}/steps`;
}

export function fetchProjectSteps(projectId: Id, ctx: FetchCtx = {}): Promise<ProjectStepsRead> {
  return apiGet<ProjectStepsRead>(stepsPath(projectId), ctx);
}

export function addProjectStep(projectId: Id, body: ProjectStepCreateRequest): Promise<ProjectStepWriteResponse> {
  return apiSend<ProjectStepWriteResponse>('POST', stepsPath(projectId), body);
}

export function updateProjectStep(
  projectId: Id,
  stepId: string,
  body: ProjectStepUpdateRequest,
): Promise<ProjectStepWriteResponse> {
  return apiSend<ProjectStepWriteResponse>('PATCH', `${stepsPath(projectId)}/${encodeURIComponent(stepId)}`, body);
}

export function removeProjectStep(projectId: Id, stepId: string): Promise<ProjectStepWriteResponse> {
  return apiSend<ProjectStepWriteResponse>('DELETE', `${stepsPath(projectId)}/${encodeURIComponent(stepId)}`);
}

function retryUnlessAuth(failureCount: number, error: Error): boolean {
  if (error instanceof ApiError && (error.isForbidden || error.isUnauthorized || error.status === 404)) return false;
  return failureCount < 1;
}

/** The project's live steps. Under `['projects', 'detail', id]`, so every
 *  project write's `['projects']` invalidation re-reads it. */
export function useProjectSteps(projectId: Id | null | undefined, enabled = true) {
  return useQuery({
    queryKey: queryKeys.projectSteps(projectId ?? ''),
    queryFn: ({ signal }) => fetchProjectSteps(projectId ?? '', { signal }),
    enabled: enabled && !!projectId,
    retry: retryUnlessAuth,
    staleTime: 30_000,
  });
}

/** A project-only step write changes the project's plan input everywhere it shows. */
function afterWrite(queryClient: QueryClient, projectId: Id, data: ProjectStepWriteResponse): void {
  queryClient.setQueryData(queryKeys.projectSteps(projectId), data.steps);
  // Workspace stages, register steps, the register list, the Gantt rows.
  invalidateRunDerivedQueries(queryClient);
}

export function useAddProjectStep(projectId: Id) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: ProjectStepCreateRequest) => addProjectStep(projectId, body),
    onSuccess: (data) => afterWrite(queryClient, projectId, data),
  });
}

export function useUpdateProjectStep(projectId: Id) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ stepId, body }: { stepId: string; body: ProjectStepUpdateRequest }) =>
      updateProjectStep(projectId, stepId, body),
    onSuccess: (data) => afterWrite(queryClient, projectId, data),
  });
}

export function useRemoveProjectStep(projectId: Id) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (stepId: string) => removeProjectStep(projectId, stepId),
    onSuccess: (data) => afterWrite(queryClient, projectId, data),
  });
}
