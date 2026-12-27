import * as React from 'react';
import { TriangleAlert } from 'lucide-react';

import { RunProgressStatus } from '@/components/shared/run-progress-status';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import type { ProjectStepRead } from '@/lib/api/project-steps';
import type { useScheduleRunFollow } from '@/lib/use-schedule-run-follow';

import type { WorkspaceStage } from '../api/types';
import type { ProjectStepNoticeState } from '../hooks/use-project-step-actions';
import { PROJECT_STEP_DIALOG_COPY as COPY, projectStepErrorMessage } from '../lib/project-step-form';

/**
 * P69 (ADR 0078) / P70 (ADR 0079 R70-4, R70-9): the step-write notice and the
 * remove confirmation of the "Steps & resources" card. The actions themselves
 * are `useProjectStepActions` (`../hooks/use-project-step-actions`).
 */

/** The last step write's served warnings and recalc status, plus the run's progress. */
export function ProjectStepNotice({
  notice,
  runState,
}: {
  notice: ProjectStepNoticeState | null;
  runState: ReturnType<typeof useScheduleRunFollow>['state'];
}): React.JSX.Element {
  return (
    <>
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
      <RunProgressStatus state={runState} />
    </>
  );
}

/** R69-9 (as ruled): a step with progress or actuals can still be removed; the dialog warns. */
function hasRecordedWork(step: ProjectStepRead, stage: WorkspaceStage | null): boolean {
  if (step.status !== 'Not Started') return true;
  if (!stage) return false;
  return stage.percent_complete > 0 || stage.actual_start_week !== null || stage.actual_end_week !== null;
}

/** The remove confirmation. P70 (R70-9): it states how many files and links
 *  move to "From removed or earlier steps" (`attachmentNote`). */
export function RemoveStepDialog({
  step,
  stage,
  attachmentNote,
  onClose,
  onConfirm,
}: {
  step: ProjectStepRead | null;
  stage: WorkspaceStage | null;
  attachmentNote?: string | undefined;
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
        {attachmentNote ? (
          <p className="text-2xs text-text" data-testid="project-step-remove-attachments">
            {attachmentNote}
          </p>
        ) : null}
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
