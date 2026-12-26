import * as React from 'react';
import { CircleCheck, TriangleAlert, X } from 'lucide-react';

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
import { apiErrorMessage } from '@/lib/api/error-messages';
import { cn } from '@/lib/utils';
import { WORKFLOW_STEP_KINDS, type WorkflowStepKind } from '@/types/enums';

import type { WorkflowSetting, WorkflowSettingsCategory } from '../api/types';
import { useCreateStep } from '../hooks/use-workflow-settings';
import {
  ADD_STEP_COPY,
  buildStepCreateRequest,
  defaultPredecessors,
  defaultSuccessors,
  formIssues,
  hasIssues,
  initialAddStepForm,
  orderedSteps,
  precedenceIsDefault,
  stepAddedMessage,
  type AddStepForm,
} from '../lib/add-step';

/**
 * P64 (ADR 0073, R64-1…R64-8): "Add step" on Workflow Settings → Steps &
 * precedence. Super Admin only — the caller renders the button for Super Admin
 * alone (ADR 0058 pattern); the server answers anyone else with 403.
 *
 * The dialog collects the name, kind, the step it is placed after, its
 * predecessors and successors (defaults read from the served precedence) and
 * the weeks per category (room weeks too for a lab step). Every check is the
 * server's; the browser only flags blanks, out-of-range numbers and a step
 * ticked in both lists, and warns when the precedence is not the default
 * (I69: only the defaults keep every existing plan unchanged).
 */

const SELECT_CLASS = cn(
  'flex h-8 w-full rounded border border-border-strong bg-surface px-2 text-sm text-text',
  'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-canvas',
);

export function AddStepDialog({
  open,
  onOpenChange,
  workflow,
  categories,
  onAdded,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  workflow: WorkflowSetting;
  /** Every category of the settings payload; this workflow's are used, in rank order. */
  categories: readonly WorkflowSettingsCategory[];
  onAdded: (message: string) => void;
}): React.JSX.Element {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90vh] max-w-2xl overflow-y-auto" data-testid="add-step-dialog">
        <DialogHeader>
          <DialogTitle>Add a step to {workflow.id}</DialogTitle>
          <DialogDescription>{ADD_STEP_COPY.help}</DialogDescription>
        </DialogHeader>
        {open ? (
          <AddStepFormBody
            workflow={workflow}
            categories={categories}
            onCancel={() => onOpenChange(false)}
            onAdded={(message) => {
              onOpenChange(false);
              onAdded(message);
            }}
          />
        ) : null}
      </DialogContent>
    </Dialog>
  );
}

/** P69: shared with the project's own "Add step" dialog (Project Workspace). */
export function StepChecklist({
  legend,
  testId,
  steps,
  value,
  onChange,
  overlap,
  describedBy,
}: {
  legend: string;
  testId: string;
  steps: readonly { step_id: string; name: string }[];
  value: readonly string[];
  onChange: (next: string[]) => void;
  overlap: ReadonlySet<string>;
  describedBy?: string;
}): React.JSX.Element {
  return (
    <fieldset className="min-w-0 space-y-1" data-testid={testId} aria-describedby={describedBy}>
      <legend className="text-sm font-medium text-text">{legend}</legend>
      <div className="max-h-40 space-y-0.5 overflow-y-auto rounded border border-border p-1">
        {steps.map((s) => {
          const checked = value.includes(s.step_id);
          return (
            <label
              key={s.step_id}
              className={cn(
                'flex items-center gap-2 rounded px-1 py-0.5 text-xs text-text hover:bg-surface-raised',
                overlap.has(s.step_id) && 'bg-danger-subtle',
              )}
            >
              <Checkbox
                checked={checked}
                onCheckedChange={(next) =>
                  onChange(next === true ? [...value, s.step_id] : value.filter((v) => v !== s.step_id))
                }
                aria-label={`${s.step_id} ${s.name}`}
                data-step={s.step_id}
              />
              <span className="w-12 shrink-0 font-mono text-2xs text-text-muted">{s.step_id}</span>
              <span className="min-w-0 truncate">{s.name}</span>
            </label>
          );
        })}
      </div>
    </fieldset>
  );
}

function AddStepFormBody({
  workflow,
  categories,
  onCancel,
  onAdded,
}: {
  workflow: WorkflowSetting;
  categories: readonly WorkflowSettingsCategory[];
  onCancel: () => void;
  onAdded: (message: string) => void;
}): React.JSX.Element {
  const id = React.useId();
  const steps = React.useMemo(() => orderedSteps(workflow.steps), [workflow.steps]);
  const cats = React.useMemo(
    () =>
      [...categories]
        .filter((c) => c.workflow_id === workflow.id)
        .sort((a, b) => a.rank - b.rank)
        .map((c) => ({ code: c.code, label: c.label })),
    [categories, workflow.id],
  );
  const catCodes = React.useMemo(() => cats.map((c) => c.code), [cats]);
  const [form, setForm] = React.useState<AddStepForm>(() => initialAddStepForm(steps, catCodes));
  const [touched, setTouched] = React.useState(false);
  const [serverError, setServerError] = React.useState<string | null>(null);
  const create = useCreateStep();

  const issues = formIssues(form, catCodes);
  const overlap = new Set(issues.overlap);
  const isDefault = precedenceIsDefault(steps, form);
  const lab = form.kind === 'lab';
  const patch = (next: Partial<AddStepForm>) => {
    setForm((prev) => ({ ...prev, ...next }));
    setServerError(null);
  };

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    setTouched(true);
    setServerError(null);
    if (hasIssues(issues)) return;
    const body = buildStepCreateRequest(steps, form, catCodes);
    create.mutate(
      { workflowId: workflow.id, body },
      {
        onSuccess: (res) => onAdded(stepAddedMessage(body.name, res.projects_updated)),
        onError: (err) => setServerError(apiErrorMessage(err, ADD_STEP_COPY.failed)),
      },
    );
  };

  const nameErr = touched && issues.name;
  const weeksErr = issues.weeks.length > 0;
  const roomErr = issues.roomWeeks.length > 0;

  return (
    <form className="space-y-4" onSubmit={submit} noValidate>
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
              {ADD_STEP_COPY.nameRequired}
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
            onChange={(e) => patch({ kind: e.target.value as WorkflowStepKind })}
            aria-describedby={`${id}-kind-help`}
          >
            {WORKFLOW_STEP_KINDS.map((k) => (
              <option key={k} value={k}>
                {STEP_KIND_META[k].label}
              </option>
            ))}
          </select>
          <p id={`${id}-kind-help`} className="text-2xs text-text-muted">
            {STEP_KIND_META[form.kind].description}
          </p>
        </div>
        <div className="space-y-1">
          <Label htmlFor={`${id}-after`}>Place after</Label>
          <select
            id={`${id}-after`}
            className={SELECT_CLASS}
            value={form.afterId}
            data-testid="add-step-after"
            onChange={(e) => {
              const afterId = e.target.value;
              patch({ afterId, predecessors: defaultPredecessors(afterId), successors: defaultSuccessors(steps, afterId) });
            }}
          >
            {steps.map((s) => (
              <option key={s.step_id} value={s.step_id}>
                {s.step_id} · {s.name}
              </option>
            ))}
          </select>
        </div>
      </div>

      <div className="grid gap-3 sm:grid-cols-2">
        <StepChecklist
          legend="Waits for (predecessors)"
          testId="add-step-predecessors"
          steps={steps}
          value={form.predecessors}
          onChange={(predecessors) => patch({ predecessors })}
          overlap={overlap}
        />
        <StepChecklist
          legend="Steps that wait for it (successors)"
          testId="add-step-successors"
          steps={steps}
          value={form.successors}
          onChange={(successors) => patch({ successors })}
          overlap={overlap}
        />
      </div>
      {issues.overlap.length > 0 ? (
        <p role="alert" className="text-2xs text-danger" data-testid="add-step-overlap">
          {ADD_STEP_COPY.overlap} ({issues.overlap.join(', ')})
        </p>
      ) : null}
      {!isDefault ? (
        <p
          className="flex items-start gap-1.5 rounded border border-warning/40 bg-warning-subtle px-2 py-1.5 text-2xs text-warning-subtle-fg"
          data-testid="add-step-precedence-warning"
          role="status"
        >
          <TriangleAlert className="mt-px size-3.5 shrink-0" aria-hidden="true" />
          {ADD_STEP_COPY.precedenceWarning}
        </p>
      ) : null}

      <div className="space-y-1">
        <table className="w-full border-collapse text-xs" aria-label="Weeks per category" data-testid="add-step-weeks">
          <thead>
            <tr className="border-b border-border text-left text-2xs font-semibold text-text-muted">
              <th scope="col" className="py-1 pr-2">
                Category
              </th>
              <th scope="col" className="py-1 pr-2">
                Weeks (0–104)
              </th>
              {lab ? (
                <th scope="col" className="py-1">
                  Room weeks (empty = Full)
                </th>
              ) : null}
            </tr>
          </thead>
          <tbody>
            {cats.map((c) => {
              const badWeeks = issues.weeks.includes(c.code);
              const badRoom = issues.roomWeeks.includes(c.code);
              return (
                <tr key={c.code} className="border-b border-border/60 last:border-0">
                  <th scope="row" className="py-1 pr-2 text-left font-medium text-text">
                    {c.label !== c.code ? `${c.code} — ${c.label}` : c.code}
                  </th>
                  <td className="py-1 pr-2">
                    <Input
                      type="number"
                      inputMode="numeric"
                      min={0}
                      max={104}
                      step={1}
                      className="h-7 w-20"
                      value={form.weeks[c.code] ?? ''}
                      onChange={(e) => patch({ weeks: { ...form.weeks, [c.code]: e.target.value } })}
                      aria-label={`${c.code} weeks`}
                      aria-invalid={badWeeks || undefined}
                      data-testid={`add-step-weeks-${c.code}`}
                    />
                  </td>
                  {lab ? (
                    <td className="py-1">
                      <Input
                        type="number"
                        inputMode="numeric"
                        min={0}
                        step={1}
                        className="h-7 w-20"
                        placeholder="Full"
                        value={form.roomWeeks[c.code] ?? ''}
                        onChange={(e) => patch({ roomWeeks: { ...form.roomWeeks, [c.code]: e.target.value } })}
                        aria-label={`${c.code} room weeks (empty = Full)`}
                        aria-invalid={badRoom || undefined}
                        data-testid={`add-step-room-${c.code}`}
                      />
                    </td>
                  ) : null}
                </tr>
              );
            })}
          </tbody>
        </table>
        {weeksErr ? (
          <p role="alert" className="text-2xs text-danger">
            {ADD_STEP_COPY.weeksRange}
          </p>
        ) : null}
        {roomErr ? (
          <p role="alert" className="text-2xs text-danger">
            {ADD_STEP_COPY.roomRange}
          </p>
        ) : null}
        {lab ? (
          <p className="text-2xs text-text-muted">
            No chamber accepts a new lab step until a Super Admin ticks it on a chamber (Chambers tab).
          </p>
        ) : null}
      </div>

      {serverError ? (
        <p role="alert" className="text-sm text-danger" data-testid="add-step-error">
          {serverError}
        </p>
      ) : null}
      <DialogFooter>
        <Button type="button" variant="ghost" onClick={onCancel} disabled={create.isPending}>
          Cancel
        </Button>
        <Button type="submit" disabled={create.isPending || issues.overlap.length > 0 || weeksErr || roomErr}>
          {create.isPending ? 'Adding…' : 'Add step'}
        </Button>
      </DialogFooter>
    </form>
  );
}

const TOAST_MS = 6_000;

/** P64: the "Step … added to … projects" confirmation (non-modal, bottom-right). */
export function StepAddedToast({ message, onDismiss }: { message: string | null; onDismiss: () => void }): React.JSX.Element | null {
  React.useEffect(() => {
    if (message === null) return undefined;
    const t = window.setTimeout(onDismiss, TOAST_MS);
    return () => window.clearTimeout(t);
  }, [message, onDismiss]);
  if (message === null) return null;
  return (
    <div
      role="status"
      aria-live="polite"
      className={cn(
        'fixed bottom-4 right-4 z-40 flex w-[min(24rem,calc(100vw-2rem))] items-start gap-2',
        'rounded-dash border-[1.5px] border-dash-hairline bg-surface p-3 text-sm text-text shadow-pop',
        'motion-safe:animate-in motion-safe:fade-in-0 motion-safe:slide-in-from-bottom-2',
      )}
      data-testid="step-added-toast"
      onKeyDown={(e) => {
        if (e.key === 'Escape') onDismiss();
      }}
    >
      <CircleCheck className="mt-0.5 size-4 shrink-0 text-success" aria-hidden="true" />
      <p className="min-w-0 flex-1">{message}</p>
      <button
        type="button"
        onClick={onDismiss}
        aria-label="Close"
        className="rounded p-0.5 text-text-muted transition-colors hover:bg-surface-raised hover:text-text focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        <X className="size-4" aria-hidden="true" />
      </button>
    </div>
  );
}
