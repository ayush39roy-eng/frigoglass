import * as React from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Pencil, Plus, Trash2, TriangleAlert } from 'lucide-react';

import { RunProgressStatus } from '@/components/shared/run-progress-status';
import { StepKindBadge } from '@/components/shared/step-kind-badge';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { useHubs } from '@/lib/api/reference';
import {
  useAddProjectStep,
  useProjectSteps,
  useRemoveProjectStep,
  useUpdateProjectStep,
  type ProjectStepRead,
  type ProjectStepWriteResponse,
} from '@/lib/api/project-steps';
import { PROJECT_STEP_COPY, stepShortLabel } from '@/lib/project-steps';
import { useFollowUpRunWatcher } from '@/lib/use-follow-up-run';
import { invalidateRunDerivedQueries, useScheduleRunFollow } from '@/lib/use-schedule-run-follow';
import { isDeferringRecalc } from '@/stores/recalc-mode';
import { queryKeys } from '@/lib/query-keys';
import { fetchChambers } from '@/surfaces/planning/api/planning-api';
import { usePermission } from '@/stores/session';

import type { WorkspaceProject, WorkspaceStage } from '../api/types';
import {
  PROJECT_STEP_DIALOG_COPY as COPY,
  PROJECT_STEP_WARNING_COPY,
  projectStepErrorMessage,
  recalcStatusCopy,
} from '../lib/project-step-form';
import { ProjectStepDialog, type ProjectStepDialogMode } from './project-step-dialog';

/**
 * P69 (ADR 0078, R69-1 … R69-10): the project's steps (`GET
 * /projects/{id}/steps`, in the project's row order) with its project-only
 * steps marked "This project only". Whoever may edit the project's details
 * (Admin, Super Admin) adds a step to this project, edits and removes its own
 * steps; everyone else sees the list read-only. Every write recalculates like
 * other project saves; the served warnings and the recalc status show below.
 *
 * P67-69-R03: `GET /projects/{id}/steps` needs Project Registration READ.
 * Workspace readers without it (Engineer, Executive Viewer) get nothing here:
 * no request, no alert, no empty card. They still see project-only steps
 * marked in the stage list through the served `WorkspaceStage.is_project_step`.
 */
export function ProjectStepsSection(props: ProjectStepsSectionProps): React.JSX.Element | null {
  const canRead = usePermission('project_registration').read;
  if (!canRead) return null;
  return <ProjectStepsSectionBody {...props} />;
}

interface ProjectStepsSectionProps {
  project: WorkspaceProject;
  /** The Workspace stages: their served progress fields tell the remove dialog
   *  whether progress or actual weeks are recorded. */
  stages: readonly WorkspaceStage[];
  canEdit: boolean;
}

function ProjectStepsSectionBody({ project, stages, canEdit }: ProjectStepsSectionProps): React.JSX.Element {
  const query = useProjectSteps(project.id);
  const add = useAddProjectStep(project.id);
  const update = useUpdateProjectStep(project.id);
  const remove = useRemoveProjectStep(project.id);
  const [dialog, setDialog] = React.useState<ProjectStepDialogMode | null>(null);
  const [removing, setRemoving] = React.useState<ProjectStepRead | null>(null);
  const [notice, setNotice] = React.useState<{ title: string; warnings: string[]; status: string } | null>(null);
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

  const editingStep = dialog?.kind === 'edit' ? dialog.step : null;
  const editingHasHelpers =
    editingStep !== null && (project.step_helpers ?? []).some((h) => h.step_id === editingStep.step_id);

  return (
    <Card data-testid="project-steps-section">
      <CardHeader>
        <CardTitle>Steps of this project</CardTitle>
        {canEdit ? (
          <Button
            type="button"
            variant="secondary"
            size="sm"
            onClick={() => setDialog({ kind: 'add' })}
            disabled={!query.data}
            data-testid="project-step-add"
          >
            <Plus aria-hidden="true" />
            {COPY.addTitle}
          </Button>
        ) : null}
      </CardHeader>
      <CardContent className="space-y-3">
        {query.data ? (
          <p className="text-2xs text-text-muted" data-testid="project-steps-count">
            {`Steps added to this project only: ${String(query.data.project_step_count)} of ${String(query.data.project_step_limit)}.`}
          </p>
        ) : null}
        {notice ? (
          <div
            role="status"
            className="space-y-1 rounded-lg border border-border bg-surface-sunken/40 px-3 py-2 text-2xs text-text"
            data-testid="project-step-notice"
          >
            <p className="font-semibold">{notice.title}</p>
            {notice.warnings.map((w) => (
              <p key={w} className="flex items-start gap-1.5 text-warning-subtle-fg" data-testid="project-step-warning">
                <TriangleAlert className="mt-px size-3.5 shrink-0" aria-hidden="true" />
                {w}
              </p>
            ))}
            <p data-testid="project-step-recalc">{notice.status}</p>
          </div>
        ) : null}
        <RunProgressStatus state={run.state} />
        {query.isPending ? (
          <p className="text-xs text-text-muted" aria-busy="true">
            Loading the project&apos;s steps…
          </p>
        ) : query.isError ? (
          <p className="text-xs text-danger" role="alert">
            {projectStepErrorMessage(query.error, "The project's steps could not be loaded.")}
          </p>
        ) : (
          <ol className="rounded-lg border border-border" aria-label="Steps of this project" data-testid="project-steps-list">
            {steps.map((s) => (
              <li
                key={s.step_id}
                className="flex flex-wrap items-center gap-2 border-b border-border px-3 py-1.5 text-xs last:border-0"
                data-testid={`project-step-${s.step_id}`}
              >
                <span className="min-w-6 font-mono text-2xs text-text-muted">{stepShortLabel(s.step_id)}</span>
                <StepKindBadge kind={s.kind} compact />
                <span className={s.step_excluded ? 'min-w-0 flex-1 truncate text-text-muted line-through' : 'min-w-0 flex-1 truncate text-text'}>
                  {s.name}
                </span>
                {s.is_project_step ? (
                  <Badge tone="outline" className="border-dashed" title={PROJECT_STEP_COPY.tagTitle}>
                    {PROJECT_STEP_COPY.tag}
                  </Badge>
                ) : null}
                <span className="tabular-nums text-2xs text-text-muted" data-numeric="">
                  {`${String(s.weeks)} wk`}
                </span>
                {canEdit && s.is_project_step ? (
                  <span className="flex items-center gap-0.5">
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon"
                      className="size-7"
                      aria-label={`Edit ${s.name}`}
                      title="Edit"
                      onClick={() => setDialog({ kind: 'edit', step: s })}
                      data-testid={`project-step-edit-${s.step_id}`}
                    >
                      <Pencil />
                    </Button>
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon"
                      className="size-7"
                      aria-label={`Remove ${s.name}`}
                      title="Remove"
                      onClick={() => setRemoving(s)}
                      data-testid={`project-step-remove-${s.step_id}`}
                    >
                      <Trash2 />
                    </Button>
                  </span>
                ) : null}
              </li>
            ))}
          </ol>
        )}
      </CardContent>
      {canEdit ? (
        <>
          <ProjectStepDialog
            mode={dialog}
            onClose={() => setDialog(null)}
            steps={steps}
            chambers={canReadChambers ? chambers : []}
            chambersError={chambersQuery.isError}
            hasHelpers={editingHasHelpers}
            onSubmit={submit}
          />
          <RemoveStepDialog
            step={removing}
            stage={stages.find((st) => st.step_id === removing?.step_id) ?? null}
            onClose={() => setRemoving(null)}
            onConfirm={async (step) => {
              const res = await remove.mutateAsync(step.step_id);
              void afterWrite(`Step ${step.name} removed from this project.`, res);
            }}
          />
        </>
      ) : null}
    </Card>
  );
}

/** R69-9 (as ruled): a step with progress or actuals can still be removed; the dialog warns. */
function hasRecordedWork(step: ProjectStepRead, stage: WorkspaceStage | null): boolean {
  if (step.status !== 'Not Started') return true;
  if (!stage) return false;
  return stage.percent_complete > 0 || stage.actual_start_week !== null || stage.actual_end_week !== null;
}

function RemoveStepDialog({
  step,
  stage,
  onClose,
  onConfirm,
}: {
  step: ProjectStepRead | null;
  stage: WorkspaceStage | null;
  onClose: () => void;
  onConfirm: (step: ProjectStepRead) => Promise<void>;
}): React.JSX.Element {
  const [error, setError] = React.useState<string | null>(null);
  const [pending, setPending] = React.useState(false);
  const warn = step !== null && hasRecordedWork(step, stage);
  return (
    <Dialog
      open={step !== null}
      onOpenChange={(open) => {
        if (!open && !pending) {
          setError(null);
          onClose();
        }
      }}
    >
      <DialogContent className="max-w-md" data-testid="project-step-remove-dialog">
        <DialogHeader>
          <DialogTitle>{step ? COPY.removeTitle(step.name) : ''}</DialogTitle>
          <DialogDescription>{COPY.removeBody}</DialogDescription>
        </DialogHeader>
        {warn ? (
          <p
            role="alert"
            className="flex items-start gap-1.5 rounded border border-warning/40 bg-warning-subtle px-2 py-1.5 text-2xs text-warning-subtle-fg"
            data-testid="project-step-remove-progress"
          >
            <TriangleAlert className="mt-px size-3.5 shrink-0" aria-hidden="true" />
            {COPY.removeProgressWarning}
          </p>
        ) : null}
        {error ? (
          <p role="alert" className="text-sm text-danger" data-testid="project-step-remove-error">
            {error}
          </p>
        ) : null}
        <DialogFooter>
          <Button type="button" variant="ghost" onClick={onClose} disabled={pending}>
            Cancel
          </Button>
          <Button
            type="button"
            variant="danger"
            disabled={pending || step === null}
            onClick={() => {
              if (!step) return;
              setPending(true);
              setError(null);
              onConfirm(step)
                .then(() => onClose())
                .catch((err: unknown) => setError(projectStepErrorMessage(err, COPY.removeFailed)))
                .finally(() => setPending(false));
            }}
            data-testid="project-step-remove-confirm"
          >
            {pending ? 'Removing…' : 'Remove step'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
