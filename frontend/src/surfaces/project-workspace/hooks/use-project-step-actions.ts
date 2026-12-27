import * as React from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';

import { useHubs } from '@/lib/api/reference';
import {
  useAddProjectStep,
  useProjectSteps,
  useRemoveProjectStep,
  useUpdateProjectStep,
  type ProjectStepRead,
  type ProjectStepWriteResponse,
} from '@/lib/api/project-steps';
import { useFollowUpRunWatcher } from '@/lib/use-follow-up-run';
import { invalidateRunDerivedQueries, useScheduleRunFollow } from '@/lib/use-schedule-run-follow';
import { isDeferringRecalc } from '@/stores/recalc-mode';
import { queryKeys } from '@/lib/query-keys';
import { fetchChambers } from '@/surfaces/planning/api/planning-api';
import { usePermission } from '@/stores/session';

import type { WorkspaceProject } from '../api/types';
import type { ProjectStepDialog } from '../components/project-step-dialog';
import { PROJECT_STEP_WARNING_COPY, recalcStatusCopy } from '../lib/project-step-form';

export interface ProjectStepNoticeState {
  title: string;
  warnings: string[];
  status: string;
}

/**
 * P69 (ADR 0078, R69-1 … R69-10) actions on the project's own steps, used by
 * the "Steps & resources" card (P70, ADR 0079 R70-4; the old bottom-of-column
 * "Steps of this project" card is gone, its dialogs are reused). Add, edit and
 * remove go through `/projects/{id}/steps`; every write recalculates like
 * other project saves, and the served warnings and recalc status show in
 * {@link ProjectStepNotice}.
 *
 * P67-69-R03: `GET /projects/{id}/steps` needs Project Registration READ, so
 * the read is enabled only with it. Workspace readers without it (Engineer,
 * Executive Viewer) make no request and get no alert; the card shows them the
 * workspace stages read-only.
 */
export function useProjectStepActions(project: WorkspaceProject, canEdit: boolean) {
  const canRead = usePermission('project_registration').read;
  const query = useProjectSteps(project.id, canRead);
  const add = useAddProjectStep(project.id);
  const update = useUpdateProjectStep(project.id);
  const remove = useRemoveProjectStep(project.id);
  const [notice, setNotice] = React.useState<ProjectStepNoticeState | null>(null);
  const queryClient = useQueryClient();
  const run = useScheduleRunFollow();
  const followUp = useFollowUpRunWatcher();
  const canReadChambers = usePermission('capacity_planning').read;

  // The chambers of the project's lab region (R69-3: the server checks the region).
  const hubs = useHubs().data;
  const region = hubs?.find((h) => h.id === project.hub_id)?.lab_region;
  // The same key and fetch as Capacity Planning's chamber list; read only by an editor.
  const chambersQuery = useQuery({
    queryKey: queryKeys.chambers(),
    queryFn: ({ signal }) => fetchChambers({ signal }),
    enabled: canEdit && canReadChambers,
    retry: false,
  });
  const chambers = React.useMemo(
    () =>
      chambersQuery.data
        ?.filter((c) => region === undefined || c.lab_region === region)
        .map((c) => ({ id: c.id, code: c.code }))
        .sort((a, b) => a.code.localeCompare(b.code)),
    [chambersQuery.data, region],
  );

  const steps = React.useMemo(
    () => [...(query.data?.steps ?? [])].sort((a, b) => a.sequence_order - b.sequence_order),
    [query.data],
  );

  /** After a write: the served warnings, then the recalc as on other project saves. */
  const afterWrite = React.useCallback(
    async (title: string, res: ProjectStepWriteResponse) => {
      const manual = isDeferringRecalc();
      setNotice({
        title,
        warnings: res.warnings.map((w) => PROJECT_STEP_WARNING_COPY[w]),
        status: recalcStatusCopy(res.recalc_status, manual),
      });
      if (res.recalc_status === 'deferred' && !manual) followUp.start();
      if (res.recalc_status === 'queued' && res.schedule_run_id) {
        const signal = run.begin('Queuing the solver…');
        const outcome = await run.follow(res.schedule_run_id, signal, { completedMessage: 'Timeline updated.' });
        if (outcome.outcome === 'completed') invalidateRunDerivedQueries(queryClient);
      }
    },
    [followUp, queryClient, run],
  );

  const submit: React.ComponentProps<typeof ProjectStepDialog>['onSubmit'] = async (request) => {
    if (request.kind === 'add') {
      const res = await add.mutateAsync(request.body);
      void afterWrite(`Step ${res.step?.name ?? request.body.name} added to this project.`, res);
      return res;
    }
    const res = await update.mutateAsync({ stepId: request.stepId, body: request.body });
    void afterWrite(`Step ${res.step?.name ?? ''} saved.`, res);
    return res;
  };

  const removeStep = async (step: ProjectStepRead): Promise<void> => {
    const res = await remove.mutateAsync(step.step_id);
    void afterWrite(`Step ${step.name} removed from this project.`, res);
  };

  return {
    /** The `/steps` read (disabled without Registration READ). */
    query,
    steps,
    chambers: canReadChambers ? chambers : [],
    chambersError: chambersQuery.isError,
    notice,
    runState: run.state,
    submit,
    removeStep,
  };
}

