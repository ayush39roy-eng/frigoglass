/**
 * TanStack Query hooks for Workflow Settings (P9-T04). Every save writes the
 * returned full payload straight into the `workflow-settings` cache and
 * invalidates everything a settings change can stale: the Gantt (stale
 * chips), Capacity (supply figures), projects (schedule_stale), the reference
 * step templates and chambers. A settings change never auto-solves (ADR 0007
 * / 0009) — the page shows the stale count and the user recalculates.
 */

import { useMutation, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query';

import { queryKeys } from '@/lib/query-keys';
import type { WorkflowId } from '@/types/enums';

import {
  createStep,
  fetchBEquivalent,
  fetchCategoryTimelines,
  fetchWorkflowSettings,
  retryUnlessAuth,
  saveChamber,
  saveHubCalendar,
  saveSteps,
} from '../api/workflow-settings-api';
import type {
  ChamberSettingUpdateRequest,
  StepCreateRequest,
  StepCreateResponse,
  HubCalendarUpdateRequest,
  StepsUpdateRequest,
  WorkflowSettingsSaveResult,
} from '../api/types';

export function useWorkflowSettings() {
  return useQuery({
    queryKey: queryKeys.workflowSettings(),
    queryFn: ({ signal }) => fetchWorkflowSettings({ signal }),
    retry: retryUnlessAuth,
  });
}

/** P13-T16: served per-category preview timelines for one workflow. */
export function useCategoryTimelines(workflow: WorkflowId) {
  return useQuery({
    queryKey: queryKeys.workflowCategoryTimelines(workflow),
    queryFn: ({ signal }) => fetchCategoryTimelines(workflow, { signal }),
    retry: retryUnlessAuth,
  });
}

/** P13-T16: served B-equivalent ratios for one workflow. */
export function useBEquivalent(workflow: WorkflowId) {
  return useQuery({
    queryKey: queryKeys.workflowBEquivalent(workflow),
    queryFn: ({ signal }) => fetchBEquivalent(workflow, { signal }),
    retry: retryUnlessAuth,
  });
}

/**
 * P33: after a template apply (E3), a 409 `TEMPLATE_CHANGED` reload, or a new
 * category (B2): the template, its versions, the previews and the category
 * list all come from the server again.
 */
export function invalidateTemplateQueries(queryClient: QueryClient, options: { categories?: boolean } = {}): void {
  void queryClient.invalidateQueries({ queryKey: queryKeys.workflowSettings() });
  if (options.categories) void queryClient.invalidateQueries({ queryKey: queryKeys.categoriesAll() });
}

function afterSave(queryClient: QueryClient, result: WorkflowSettingsSaveResult): void {
  queryClient.setQueryData(queryKeys.workflowSettings(), result.settings);
  // P13-T16: the previews derive from lead times and the DAG; refetch them.
  void queryClient.invalidateQueries({ queryKey: queryKeys.workflowCategoryTimelines() });
  void queryClient.invalidateQueries({ queryKey: queryKeys.workflowBEquivalent() });
  for (const key of [['gantt'], ['capacity'], ['projects'], ['dashboard'], ['workflow-template'], ['chambers']]) {
    void queryClient.invalidateQueries({ queryKey: key });
  }
}

export function useSaveSteps() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ workflowId, body }: { workflowId: string; body: StepsUpdateRequest }) =>
      saveSteps(workflowId, body),
    onSuccess: (result) => afterSave(queryClient, result),
  });
}

export function useSaveHubCalendar() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ hubId, body }: { hubId: string; body: HubCalendarUpdateRequest }) =>
      saveHubCalendar(hubId, body),
    onSuccess: (result) => afterSave(queryClient, result),
  });
}

export function useSaveChamber() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ chamberId, body }: { chamberId: string; body: ChamberSettingUpdateRequest }) =>
      saveChamber(chamberId, body),
    onSuccess: (result) => afterSave(queryClient, result),
  });
}

/**
 * P64 (ADR 0073): Super Admin adds a step. The new workflow settings come back
 * in the 201 body; the settings, template and every view that lists steps (or
 * the projects that just got a 0-week copy) are fetched again. No run starts.
 */
export function useCreateStep() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ workflowId, body }: { workflowId: string; body: StepCreateRequest }): Promise<StepCreateResponse> =>
      createStep(workflowId, body),
    onSuccess: (result) => {
      queryClient.setQueryData(queryKeys.workflowSettings(), result.settings);
      invalidateTemplateQueries(queryClient);
      void queryClient.invalidateQueries({ queryKey: queryKeys.workflowCategoryTimelines() });
      void queryClient.invalidateQueries({ queryKey: queryKeys.workflowBEquivalent() });
      for (const key of [['gantt'], ['capacity'], ['projects'], ['dashboard'], queryKeys.workflowTemplate(), ['chambers']]) {
        void queryClient.invalidateQueries({ queryKey: key });
      }
    },
  });
}
