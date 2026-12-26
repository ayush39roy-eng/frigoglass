import * as React from 'react';
import { TriangleAlert } from 'lucide-react';

import { STEP_KIND_META } from '@/components/shared/step-kind-meta';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import type { ProjectStepRead, ProjectStepWriteResponse } from '@/lib/api/project-steps';
import { cn } from '@/lib/utils';
import { StepChecklist } from '@/surfaces/workflow-settings/components/add-step-dialog';
import { defaultPredecessors, defaultSuccessors, orderedSteps, sameSet } from '@/surfaces/workflow-settings/lib/add-step';
import { WORKFLOW_STEP_KINDS, type WorkflowStepKind } from '@/types/enums';

import {
  PROJECT_STEP_DIALOG_COPY as COPY,
  addPrecedenceIsDefault,
  buildCreateRequest,
  buildUpdateRequest,
  chambersRequired,
  formIssues,
  hasIssues,
  initialAddForm,
  initialEditForm,
  projectStepErrorMessage,
  type ProjectStepForm,
} from '../lib/project-step-form';

/**
 * P69 (ADR 0078, R69-3 / R69-8 as ruled): "Add step to this project" and
 * "Edit step" for a project-only step. Built from the Workflow Settings
 * add-step dialog's parts (the step checklists and the default precedence).
 * Fields: name, optional code, kind, the step it is placed after (add only),
 * predecessors / successors, weeks, and for a lab step its room weeks and the
 * chambers it may book. Every rule is the server's; the browser flags blanks,
 * ranges, a step ticked in both lists and a lab step with weeks but no chamber.
 */

const SELECT_CLASS = cn(
  'flex h-8 w-full rounded border border-border-strong bg-surface px-2 text-sm text-text',
  'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-canvas',
  'disabled:cursor-not-allowed disabled:opacity-60',
);

export interface ChamberOption {
  id: string;
  code: string;
}

export type ProjectStepDialogMode = { kind: 'add' } | { kind: 'edit'; step: ProjectStepRead };

export function ProjectStepDialog({
  mode,
  onClose,
  steps,
  chambers,
  chambersError = false,
  hasHelpers = false,
  onSubmit,
}: {
  /** null = closed. */
  mode: ProjectStepDialogMode | null;
  onClose: () => void;
  /** The project's live steps, in row order. */
  steps: readonly ProjectStepRead[];
  /** The chambers of the project's lab region (undefined while loading). */
  chambers: readonly ChamberOption[] | undefined;
  chambersError?: boolean;
  /** Edit: the step has helpers (kind must stay design, R69-8). */
  hasHelpers?: boolean;
  onSubmit: (request: { kind: 'add'; body: ReturnType<typeof buildCreateRequest> } | { kind: 'edit'; stepId: string; body: ReturnType<typeof buildUpdateRequest> }) => Promise<ProjectStepWriteResponse>;
}): React.JSX.Element {
  const open = mode !== null;
  return (
    <Dialog open={open} onOpenChange={(next) => (next ? undefined : onClose())}>
      <DialogContent className="max-h-[90vh] max-w-2xl overflow-y-auto" data-testid="project-step-dialog">
        <DialogHeader>
          <DialogTitle>{mode?.kind === 'edit' ? `${COPY.editTitle}: ${mode.step.name}` : COPY.addTitle}</DialogTitle>
          <DialogDescription>{COPY.help}</DialogDescription>
        </DialogHeader>
        {mode ? (
          <ProjectStepFormBody
            key={mode.kind === 'edit' ? mode.step.step_id : 'add'}
            mode={mode}
            steps={steps}
            chambers={chambers}
            chambersError={chambersError}
            hasHelpers={hasHelpers}
            onCancel={onClose}
            onSubmit={onSubmit}
            onDone={onClose}
          />
        ) : null}
      </DialogContent>
    </Dialog>
  );
}

function ProjectStepFormBody({
  mode,
  steps,
  chambers,
  chambersError,
  hasHelpers,
  onCancel,
  onSubmit,
  onDone,
}: {
  mode: ProjectStepDialogMode;
  steps: readonly ProjectStepRead[];
  chambers: readonly ChamberOption[] | undefined;
  chambersError: boolean;
  hasHelpers: boolean;
  onCancel: () => void;
  onSubmit: Parameters<typeof ProjectStepDialog>[0]['onSubmit'];
  onDone: () => void;
}): React.JSX.Element {
  const id = React.useId();
  const ordered = React.useMemo(() => orderedSteps(steps), [steps]);
  const editStep = mode.kind === 'edit' ? mode.step : null;
  // The step itself is never one of its own predecessors or successors.
  const others = React.useMemo(
    () => ordered.filter((s) => s.step_id !== editStep?.step_id).map((s) => ({ step_id: s.step_id, name: s.name })),
    [ordered, editStep],
  );
  const [form, setForm] = React.useState<ProjectStepForm>(() =>
    editStep ? initialEditForm(editStep) : initialAddForm(steps),
  );
  const [touched, setTouched] = React.useState(false);
  const [serverError, setServerError] = React.useState<string | null>(null);
  const [pending, setPending] = React.useState(false);

  const issues = formIssues(form);
  const overlap = new Set(issues.overlap);
  const lab = form.kind === 'lab';
  const needChambers = chambersRequired(form);
  const isDefault = editStep
    ? sameSet(form.predecessors, editStep.predecessor_ids) && sameSet(form.successors, editStep.successor_ids)
    : addPrecedenceIsDefault(steps, form);
  // R69-8: kind cannot change once the step has progress, nor away from design with helpers.
  const kindLocked = editStep !== null && editStep.status !== 'Not Started';
  const patch = (next: Partial<ProjectStepForm>) => {
    setForm((prev) => ({ ...prev, ...next }));
    setServerError(null);
  };

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setTouched(true);
    setServerError(null);
    if (hasIssues(issues)) return;
    setPending(true);
    try {
      if (editStep) {
        const body = buildUpdateRequest(steps, editStep, form);
        if (Object.keys(body).length === 0) {
          onDone();
          return;
        }
        await onSubmit({ kind: 'edit', stepId: editStep.step_id, body });
      } else {
        await onSubmit({ kind: 'add', body: buildCreateRequest(steps, form) });
      }
      onDone();
    } catch (err) {
      setServerError(projectStepErrorMessage(err, editStep ? COPY.editFailed : COPY.addFailed));
    } finally {
      setPending(false);
    }
  };

  const nameErr = touched && issues.name;
  const predErr = touched && issues.predecessors;
  const chamberErr = touched && issues.chambers;

  return (
    <form className="space-y-4" onSubmit={(e) => void submit(e)} noValidate>
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="space-y-1">
          <Label htmlFor={`${id}-name`}>Name</Label>
          <Input
            id={`${id}-name`}
            value={form.name}
            maxLength={200}
            placeholder="e.g. Customer sign-off"
            onChange={(e) => patch({ name: e.target.value })}
            aria-invalid={nameErr || undefined}
            aria-describedby={nameErr ? `${id}-name-err` : undefined}
            autoComplete="off"
          />
          {nameErr ? (
            <p id={`${id}-name-err`} role="alert" className="text-2xs text-danger">
              {COPY.nameRequired}
            </p>
          ) : null}
        </div>
        <div className="space-y-1">
          <Label htmlFor={`${id}-code`}>Code (optional)</Label>
          <Input
            id={`${id}-code`}
            value={form.code}
            maxLength={30}
            placeholder="Made from the name"
            onChange={(e) => patch({ code: e.target.value.toUpperCase() })}
            autoComplete="off"
          />
        </div>
        <div className="space-y-1">
          <Label htmlFor={`${id}-kind`}>Kind</Label>
          <select
            id={`${id}-kind`}
            className={SELECT_CLASS}
            value={form.kind}
            disabled={kindLocked}
            onChange={(e) => patch({ kind: e.target.value as WorkflowStepKind })}
            aria-describedby={`${id}-kind-help`}
            data-testid="project-step-kind"
          >
            {WORKFLOW_STEP_KINDS.map((k) => (
              <option key={k} value={k} disabled={hasHelpers && k !== 'design'}>
                {STEP_KIND_META[k].label}
              </option>
            ))}
          </select>
          <p id={`${id}-kind-help`} className="text-2xs text-text-muted">
            {kindLocked
              ? 'Progress is recorded on this step, so its kind cannot change.'
              : hasHelpers
                ? 'This step has helpers, so it stays a design step.'
                : STEP_KIND_META[form.kind].description}
          </p>
        </div>
        {editStep ? null : (
          <div className="space-y-1">
            <Label htmlFor={`${id}-after`}>Place after</Label>
            <select
              id={`${id}-after`}
              className={SELECT_CLASS}
              value={form.afterId}
              data-testid="project-step-after"
              onChange={(e) => {
                const afterId = e.target.value;
                patch({ afterId, predecessors: defaultPredecessors(afterId), successors: defaultSuccessors(steps, afterId) });
              }}
            >
              {ordered.map((s) => (
                <option key={s.step_id} value={s.step_id}>
                  {s.step_id} · {s.name}
                </option>
              ))}
            </select>
          </div>
        )}
      </div>

      <div className="grid gap-3 sm:grid-cols-2">
        <StepChecklist
          legend="Waits for (predecessors)"
          testId="project-step-predecessors"
          steps={others}
          value={form.predecessors}
          onChange={(predecessors) => patch({ predecessors })}
          overlap={overlap}
          {...(predErr ? { describedBy: `${id}-pred-err` } : {})}
        />
        <StepChecklist
          legend="Steps that wait for it (successors)"
          testId="project-step-successors"
          steps={others}
          value={form.successors}
          onChange={(successors) => patch({ successors })}
          overlap={overlap}
        />
      </div>
      {predErr ? (
        <p id={`${id}-pred-err`} role="alert" className="text-2xs text-danger">
          {COPY.predecessorsRequired}
        </p>
      ) : null}
      {issues.overlap.length > 0 ? (
        <p role="alert" className="text-2xs text-danger" data-testid="project-step-overlap">
          {COPY.overlap} ({issues.overlap.join(', ')})
        </p>
      ) : null}
      {!isDefault ? (
        <p
          className="flex items-start gap-1.5 rounded border border-warning/40 bg-warning-subtle px-2 py-1.5 text-2xs text-warning-subtle-fg"
          data-testid="project-step-precedence-warning"
          role="status"
        >
          <TriangleAlert className="mt-px size-3.5 shrink-0" aria-hidden="true" />
          {COPY.precedenceWarning}
        </p>
      ) : null}

      <div className="grid gap-3 sm:grid-cols-2">
        <div className="space-y-1">
          <Label htmlFor={`${id}-weeks`}>Weeks (0–104)</Label>
          <Input
            id={`${id}-weeks`}
            type="number"
            inputMode="numeric"
            min={0}
            max={104}
            step={1}
            className="h-8 w-24"
            value={form.weeks}
            onChange={(e) => patch({ weeks: e.target.value })}
            aria-invalid={issues.weeks || undefined}
            aria-describedby={issues.weeks ? `${id}-weeks-err` : undefined}
            data-testid="project-step-weeks"
          />
          {issues.weeks ? (
            <p id={`${id}-weeks-err`} role="alert" className="text-2xs text-danger">
              {COPY.weeksRange}
            </p>
          ) : null}
        </div>
        {lab ? (
          <div className="space-y-1">
            <Label htmlFor={`${id}-room`}>Lab hold weeks (empty = Full)</Label>
            <Input
              id={`${id}-room`}
              type="number"
              inputMode="numeric"
              min={0}
              step={1}
              className="h-8 w-24"
              placeholder="Full"
              value={form.roomWeeks}
              onChange={(e) => patch({ roomWeeks: e.target.value })}
              aria-invalid={issues.roomWeeks || undefined}
              aria-describedby={issues.roomWeeks ? `${id}-room-err` : undefined}
              data-testid="project-step-room"
            />
            {issues.roomWeeks ? (
              <p id={`${id}-room-err`} role="alert" className="text-2xs text-danger">
                {COPY.roomRange}
              </p>
            ) : null}
          </div>
        ) : null}
      </div>

      {lab ? (
        <fieldset className="min-w-0 space-y-1" data-testid="project-step-chambers" aria-describedby={`${id}-chambers-help${chamberErr ? ` ${id}-chambers-err` : ''}`}>
          <legend className="text-sm font-medium text-text">
            Chambers
            {needChambers ? <span className="text-danger"> *</span> : null}
          </legend>
          <p id={`${id}-chambers-help`} className="text-2xs text-text-muted">
            {COPY.chambersWhy}
          </p>
          {chambersError ? (
            <p className="text-2xs text-danger">{COPY.chambersUnavailable}</p>
          ) : chambers === undefined ? (
            <p className="text-2xs text-text-muted" aria-busy="true">
              Loading chambers…
            </p>
          ) : chambers.length === 0 ? (
            <p className="text-2xs text-text-muted">{COPY.noChambers}</p>
          ) : (
            <div className="max-h-40 space-y-0.5 overflow-y-auto rounded border border-border p-1">
              {chambers.map((c) => (
                <label key={c.id} className="flex items-center gap-2 rounded px-1 py-0.5 text-xs text-text hover:bg-surface-raised">
                  <Checkbox
                    checked={form.chamberIds.includes(c.id)}
                    onCheckedChange={(next) =>
                      patch({
                        chamberIds: next === true ? [...form.chamberIds, c.id] : form.chamberIds.filter((x) => x !== c.id),
                      })
                    }
                    aria-label={`Chamber ${c.code}`}
                    data-chamber={c.id}
                  />
                  <span className="font-mono">{c.code}</span>
                </label>
              ))}
            </div>
          )}
          {chamberErr ? (
            <p id={`${id}-chambers-err`} role="alert" className="text-2xs text-danger" data-testid="project-step-chambers-error">
              {COPY.chambersRequired}
            </p>
          ) : null}
        </fieldset>
      ) : null}

      {serverError ? (
        <p role="alert" className="text-sm text-danger" data-testid="project-step-error">
          {serverError}
        </p>
      ) : null}
      <DialogFooter>
        <Button type="button" variant="ghost" onClick={onCancel} disabled={pending}>
          Cancel
        </Button>
        <Button
          type="submit"
          disabled={pending || issues.overlap.length > 0 || issues.weeks || issues.roomWeeks}
          data-testid="project-step-submit"
        >
          {pending ? 'Saving…' : editStep ? 'Save step' : 'Add step'}
        </Button>
      </DialogFooter>
    </form>
  );
}
