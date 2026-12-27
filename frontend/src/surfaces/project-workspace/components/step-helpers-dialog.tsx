import * as React from 'react';
import { useQueryClient } from '@tanstack/react-query';

import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { ApiError } from '@/lib/api/client';
import { CONFLICT_COPY, sendEditWithBase } from '@/lib/api/edit-conflict';
import { apiErrorMessage } from '@/lib/api/error-messages';
import { servedLeaderIds } from '@/lib/leader-team';
import { queryKeys } from '@/lib/query-keys';
import { invalidateProjectWriteReaders } from '@/lib/score-readers';
import {
  STEP_HELPER_COPY,
  canonicalHelpers,
  draftsFromServed,
  draftsToWrite,
  helpersOfStep,
  isStepHelperError,
  sameHelpers,
  servedStepHelpers,
  withServedEditFields,
  type StepHelperDraft,
} from '@/lib/step-helpers';
import { useEditConflict } from '@/lib/use-edit-conflict';
import { useProjectConflictFormat } from '@/lib/use-project-conflict-format';
import { useEditSession } from '@/stores/edit-session';
import { updateProject } from '@/surfaces/registration/api/registration-api';
import { StepHelpersField } from '@/surfaces/registration/components/step-helpers-field';
import { useAllActiveEngineers } from '@/surfaces/registration/hooks/use-all-engineers';

import type { WorkspaceProject } from '../api/types';
import { STEPS_RESOURCES_COPY } from '../lib/step-resources';

/**
 * P70 (ADR 0079, R70-3): "Add helper" / "Edit helpers" for ONE design step,
 * from the "Steps & resources" card. Reuses the Edit form's Step helpers field
 * (P68, ADR 0077) with only this step offered. The save is the same
 * `PATCH /projects/{id}` as the Edit form: the FULL `step_helpers` list (the
 * other steps' helpers sent back as served) and `base.step_helpers` (ADR 0059),
 * through the same 409 conflict dialog. Every rule is the server's (422
 * `HELPER_*` lands on the field with the same copy). The PATCH marks the plan
 * stale; the new helpers apply on the next Recalculate.
 */
export interface HelperStep {
  step_id: string;
  name: string;
}

export function StepHelpersDialog({
  project,
  step,
  onClose,
  onSaved,
}: {
  project: WorkspaceProject;
  /** The design step being edited; null = closed. */
  step: HelperStep | null;
  onClose: () => void;
  /** After a save (or "Use theirs"): a status line for the card. */
  onSaved: (message: string) => void;
}): React.JSX.Element {
  const conflict = useEditConflict(useProjectConflictFormat());
  return (
    <>
      <Dialog open={step !== null} onOpenChange={(open) => (open ? undefined : onClose())}>
        <DialogContent className="max-h-[90vh] max-w-2xl overflow-y-auto" data-testid="step-helpers-dialog">
          <DialogHeader>
            <DialogTitle>{step ? `Helpers on ${step.name}` : STEPS_RESOURCES_COPY.helpers}</DialogTitle>
            <DialogDescription>{STEPS_RESOURCES_COPY.explanation}</DialogDescription>
          </DialogHeader>
          {step ? (
            <StepHelpersForm
              key={step.step_id}
              project={project}
              step={step}
              ask={conflict.ask}
              onCancel={onClose}
              onSaved={(message) => {
                onSaved(message);
                onClose();
              }}
            />
          ) : null}
        </DialogContent>
      </Dialog>
      {conflict.dialog}
    </>
  );
}

function StepHelpersForm({
  project,
  step,
  ask,
  onCancel,
  onSaved,
}: {
  project: WorkspaceProject;
  step: HelperStep;
  ask: ReturnType<typeof useEditConflict>['ask'];
  onCancel: () => void;
  onSaved: (message: string) => void;
}): React.JSX.Element {
  const queryClient = useQueryClient();
  useEditSession(true);
  // The project as it was when the dialog opened: the other steps' helpers
  // are sent back from it and `base.step_helpers` is read from it.
  const [opened] = React.useState(project);
  const served = React.useMemo(() => opened.step_helpers ?? [], [opened]);
  const [drafts, setDrafts] = React.useState<StepHelperDraft[]>(() => draftsFromServed(helpersOfStep(served, step.step_id)));
  const [incomplete, setIncomplete] = React.useState(false);
  const [fieldError, setFieldError] = React.useState<{ message: string; at: string } | null>(null);
  const [formError, setFormError] = React.useState<string | null>(null);
  const [pending, setPending] = React.useState(false);
  const engineers = useAllActiveEngineers(true);
  const leaderIds = React.useMemo(() => servedLeaderIds(opened), [opened]);
  const draftsKey = JSON.stringify(drafts.map((d) => [d.stepId, d.engineerId, d.amount, d.unit]));

  const save = async (): Promise<void> => {
    setFormError(null);
    setFieldError(null);
    const mine = draftsToWrite(drafts);
    if (mine === null) {
      setIncomplete(true);
      setFormError('Nothing was saved. Check the helper rows marked above.');
      return;
    }
    const servedList = servedStepHelpers(opened);
    const full = canonicalHelpers([...servedList.filter((h) => h.step_id !== step.step_id), ...mine]);
    if (sameHelpers(full, servedList)) {
      onCancel();
      return;
    }
    setPending(true);
    try {
      const sent = await sendEditWithBase({
        body: { step_helpers: full },
        // P68: `base.step_helpers` is the served list in the write shape.
        original: withServedEditFields(opened),
        send: (withBase) => updateProject(opened.id, withBase),
        ask,
        onUseTheirs: () => queryClient.invalidateQueries({ queryKey: queryKeys.projectWorkspace(opened.id) }),
      });
      if (sent.outcome === 'dismissed') {
        setFormError(CONFLICT_COPY.dismissed);
        return;
      }
      void queryClient.invalidateQueries({ queryKey: queryKeys.projectWorkspace(opened.id) });
      invalidateProjectWriteReaders(queryClient, { step_helpers: full });
      onSaved(
        sent.outcome === 'saved'
          ? `Helpers on ${step.name} saved. They apply after the next Recalculate.`
          : CONFLICT_COPY.theirs,
      );
    } catch (err) {
      if (err instanceof ApiError && isStepHelperError(err.code)) {
        setFieldError({ message: apiErrorMessage(err, STEP_HELPER_COPY.hint), at: draftsKey });
        setFormError('Nothing was saved. Check the helper rows marked above.');
      } else if (err instanceof ApiError && err.isForbidden && !err.code) {
        setFormError('Your role cannot change the helpers of this project.');
      } else {
        setFormError(apiErrorMessage(err, 'The helpers could not be saved. Nothing was changed.'));
      }
    } finally {
      setPending(false);
    }
  };

  return (
    <form
      noValidate
      aria-label={`Helpers on ${step.name}`}
      onSubmit={(e) => {
        e.preventDefault();
        void save();
      }}
      className="space-y-3"
    >
      <StepHelpersField
        id={`ws-step-helpers-${step.step_id}`}
        value={drafts}
        onChange={setDrafts}
        steps={[step]}
        engineers={engineers.data}
        leaderIds={leaderIds}
        served={served}
        error={fieldError !== null && fieldError.at === draftsKey ? fieldError.message : undefined}
        incomplete={incomplete && draftsToWrite(drafts) === null}
      />
      {engineers.isError ? (
        <p className="text-2xs text-warning-subtle-fg" role="status">
          The engineer list could not be loaded. Try again in a moment.
        </p>
      ) : null}
      {formError ? (
        <p role="alert" className="text-sm text-danger" data-testid="step-helpers-dialog-error">
          {formError}
        </p>
      ) : null}
      <DialogFooter>
        <Button type="button" variant="ghost" onClick={onCancel} disabled={pending}>
          Cancel
        </Button>
        <Button type="submit" disabled={pending} data-testid="step-helpers-save">
          {pending ? 'Saving…' : 'Save helpers'}
        </Button>
      </DialogFooter>
    </form>
  );
}
