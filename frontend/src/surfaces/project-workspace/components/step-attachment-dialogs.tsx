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
import { Input } from '@/components/ui/input';
import { ApiError } from '@/lib/api/client';
import { CONFLICT_COPY, sendEditWithBase } from '@/lib/api/edit-conflict';
import { apiErrorMessage } from '@/lib/api/error-messages';
import { queryKeys } from '@/lib/query-keys';
import { useEditConflict } from '@/lib/use-edit-conflict';
import { useEditSession } from '@/stores/edit-session';
import { cn } from '@/lib/utils';

import { FILE_CATEGORIES, type FileRead, type StepLinkRead } from '../api/types';
import { patchFile } from '../api/workspace-api';
import { useAddStepLink, useRemoveStepLink, useUploadFile } from '../hooks/use-workspace';
import { ALLOWED_EXTENSIONS, isFileCategory, validateFileDraft, type FileDraft } from '../lib/file-validation';
import { STEPS_RESOURCES_COPY } from '../lib/step-resources';

/**
 * P70 (ADR 0079, R70-6 / R70-7 / R70-9): the "Steps & resources" card's
 * attachment dialogs: attach a file to a step (upload with `step_id`), add a
 * link to a step, move a file to another step (or off its step) and remove a
 * link. The server checks every rule (file type and size, URL rules, at most
 * 50 links per step, the step being on the project); its codes are shown as
 * plain text. None of this is engine input (I75).
 */

const SELECT_CLASS = cn(
  'flex h-8 w-full rounded border border-border-strong bg-surface px-2 text-sm text-text',
  'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-canvas',
);

export interface AttachTarget {
  step_id: string;
  name: string;
}

function forbiddenOr(err: unknown, forbidden: string, fallback: string): string {
  if (err instanceof ApiError && err.isForbidden && !err.code) return forbidden;
  return apiErrorMessage(err, fallback);
}

// ---- Attach file ------------------------------------------------------------

const EMPTY_DRAFT: FileDraft = { file: null, display_name: '', category: '', description: '' };

export function AttachFileDialog({
  projectId,
  step,
  onClose,
  onDone,
}: {
  projectId: string;
  step: AttachTarget | null;
  onClose: () => void;
  onDone: (message: string) => void;
}): React.JSX.Element {
  return (
    <Dialog open={step !== null} onOpenChange={(open) => (open ? undefined : onClose())}>
      <DialogContent className="max-w-lg" data-testid="attach-file-dialog">
        <DialogHeader>
          <DialogTitle>{step ? `Attach a file to ${step.name}` : STEPS_RESOURCES_COPY.attachFile}</DialogTitle>
          <DialogDescription>The file is stored with the project and listed under this step and in Files.</DialogDescription>
        </DialogHeader>
        {step ? <AttachFileForm key={step.step_id} projectId={projectId} step={step} onCancel={onClose} onDone={onDone} /> : null}
      </DialogContent>
    </Dialog>
  );
}

function AttachFileForm({
  projectId,
  step,
  onCancel,
  onDone,
}: {
  projectId: string;
  step: AttachTarget;
  onCancel: () => void;
  onDone: (message: string) => void;
}): React.JSX.Element {
  useEditSession(true);
  const upload = useUploadFile(projectId);
  const [draft, setDraft] = React.useState<FileDraft>(EMPTY_DRAFT);
  const [showErrors, setShowErrors] = React.useState(false);
  const [serverError, setServerError] = React.useState<string | null>(null);
  const errors = validateFileDraft(draft);
  const id = `attach-${step.step_id}`;

  const submit = async (): Promise<void> => {
    setShowErrors(true);
    if (Object.keys(errors).length > 0 || !draft.file || !isFileCategory(draft.category)) return;
    setServerError(null);
    try {
      await upload.mutateAsync({
        file: draft.file,
        display_name: draft.display_name.trim(),
        category: draft.category,
        description: draft.description.trim() || undefined,
        step_id: step.step_id,
      });
      onDone(`File ${draft.display_name.trim()} attached to ${step.name}.`);
    } catch (err) {
      setServerError(forbiddenOr(err, 'Your role cannot upload files to this project.', 'The file could not be uploaded.'));
    }
  };

  return (
    <form
      noValidate
      aria-label={`Attach a file to ${step.name}`}
      className="space-y-3"
      onSubmit={(e) => {
        e.preventDefault();
        void submit();
      }}
    >
      <div className="flex flex-col gap-0.5">
        <label htmlFor={`${id}-file`} className="text-2xs text-text-muted">
          File <span className="text-danger">*</span>
        </label>
        <input
          id={`${id}-file`}
          type="file"
          className="text-xs text-text file:mr-2 file:rounded file:border file:border-border-strong file:bg-surface file:px-2 file:py-1 file:text-xs"
          accept={ALLOWED_EXTENSIONS.map((e) => `.${e}`).join(',')}
          aria-invalid={showErrors && errors.file ? true : undefined}
          aria-describedby={`${id}-file-help`}
          onChange={(e) => {
            const file = e.target.files?.[0] ?? null;
            setServerError(null);
            setDraft((prev) => ({ ...prev, file, display_name: prev.display_name || (file?.name ?? '') }));
          }}
          data-testid="attach-file-input"
        />
        <span id={`${id}-file-help`} className="text-2xs text-text-subtle">
          Up to 50 MB · {ALLOWED_EXTENSIONS.join(', ')}
        </span>
        {showErrors && errors.file ? (
          <span role="alert" className="text-2xs text-danger">
            {errors.file}
          </span>
        ) : null}
      </div>
      <div className="grid gap-2 sm:grid-cols-2">
        <div className="flex flex-col gap-0.5">
          <label htmlFor={`${id}-name`} className="text-2xs text-text-muted">
            Display name <span className="text-danger">*</span>
          </label>
          <Input
            id={`${id}-name`}
            value={draft.display_name}
            onChange={(e) => setDraft((prev) => ({ ...prev, display_name: e.target.value }))}
            aria-invalid={showErrors && errors.display_name ? true : undefined}
          />
          {showErrors && errors.display_name ? (
            <span role="alert" className="text-2xs text-danger">
              {errors.display_name}
            </span>
          ) : null}
        </div>
        <div className="flex flex-col gap-0.5">
          <label htmlFor={`${id}-category`} className="text-2xs text-text-muted">
            Category <span className="text-danger">*</span>
          </label>
          <select
            id={`${id}-category`}
            className={SELECT_CLASS}
            value={draft.category}
            aria-invalid={showErrors && errors.category ? true : undefined}
            onChange={(e) => setDraft((prev) => ({ ...prev, category: e.target.value }))}
          >
            <option value="">Choose…</option>
            {FILE_CATEGORIES.map((c) => (
              <option key={c} value={c}>
                {c}
              </option>
            ))}
          </select>
          {showErrors && errors.category ? (
            <span role="alert" className="text-2xs text-danger">
              {errors.category}
            </span>
          ) : null}
        </div>
        <div className="flex flex-col gap-0.5 sm:col-span-2">
          <label htmlFor={`${id}-desc`} className="text-2xs text-text-muted">
            Description
          </label>
          <Input id={`${id}-desc`} value={draft.description} onChange={(e) => setDraft((prev) => ({ ...prev, description: e.target.value }))} />
        </div>
      </div>
      {serverError ? (
        <p role="alert" className="text-sm text-danger" data-testid="attach-file-error">
          {serverError}
        </p>
      ) : null}
      <DialogFooter>
        <Button type="button" variant="ghost" onClick={onCancel} disabled={upload.isPending}>
          Cancel
        </Button>
        <Button type="submit" disabled={upload.isPending} data-testid="attach-file-submit">
          {upload.isPending ? 'Uploading…' : 'Attach file'}
        </Button>
      </DialogFooter>
    </form>
  );
}

// ---- Add link -----------------------------------------------------------------

/** R70-7: the server's limits, used only to answer early; the server re-checks. */
const URL_MAX = 2048;
const TITLE_MAX = 200;

export function AddLinkDialog({
  projectId,
  step,
  onClose,
  onDone,
}: {
  projectId: string;
  step: AttachTarget | null;
  onClose: () => void;
  onDone: (message: string) => void;
}): React.JSX.Element {
  return (
    <Dialog open={step !== null} onOpenChange={(open) => (open ? undefined : onClose())}>
      <DialogContent className="max-w-lg" data-testid="add-link-dialog">
        <DialogHeader>
          <DialogTitle>{step ? `Add a link to ${step.name}` : STEPS_RESOURCES_COPY.addLink}</DialogTitle>
          <DialogDescription>A web address (http:// or https://), for example a drawing or a shared folder.</DialogDescription>
        </DialogHeader>
        {step ? <AddLinkForm key={step.step_id} projectId={projectId} step={step} onCancel={onClose} onDone={onDone} /> : null}
      </DialogContent>
    </Dialog>
  );
}

function AddLinkForm({
  projectId,
  step,
  onCancel,
  onDone,
}: {
  projectId: string;
  step: AttachTarget;
  onCancel: () => void;
  onDone: (message: string) => void;
}): React.JSX.Element {
  useEditSession(true);
  const add = useAddStepLink(projectId);
  const [url, setUrl] = React.useState('');
  const [title, setTitle] = React.useState('');
  const [error, setError] = React.useState<string | null>(null);
  const id = `link-${step.step_id}`;

  const submit = async (): Promise<void> => {
    setError(null);
    const u = url.trim();
    const t = title.trim();
    if (u === '') {
      setError('Enter the web address.');
      return;
    }
    if (u.length > URL_MAX) {
      setError(`The web address can be at most ${String(URL_MAX)} characters.`);
      return;
    }
    if (t.length > TITLE_MAX) {
      setError(`The title can be at most ${String(TITLE_MAX)} characters.`);
      return;
    }
    try {
      await add.mutateAsync(t === '' ? { step_id: step.step_id, url: u } : { step_id: step.step_id, url: u, title: t });
      onDone(`Link added to ${step.name}.`);
    } catch (err) {
      setError(forbiddenOr(err, 'Your role cannot add links to this project.', 'The link could not be added.'));
    }
  };

  return (
    <form
      noValidate
      aria-label={`Add a link to ${step.name}`}
      className="space-y-3"
      onSubmit={(e) => {
        e.preventDefault();
        void submit();
      }}
    >
      <div className="flex flex-col gap-0.5">
        <label htmlFor={`${id}-url`} className="text-2xs text-text-muted">
          Web address <span className="text-danger">*</span>
        </label>
        <Input
          id={`${id}-url`}
          type="url"
          inputMode="url"
          placeholder="https://"
          value={url}
          onChange={(e) => setUrl(e.target.value)}
          aria-invalid={error !== null ? true : undefined}
          aria-describedby={error !== null ? `${id}-error` : undefined}
          data-testid="add-link-url"
        />
      </div>
      <div className="flex flex-col gap-0.5">
        <label htmlFor={`${id}-title`} className="text-2xs text-text-muted">
          Title (optional; the site name is used when empty)
        </label>
        <Input id={`${id}-title`} value={title} onChange={(e) => setTitle(e.target.value)} data-testid="add-link-title" />
      </div>
      {error ? (
        <p id={`${id}-error`} role="alert" className="text-sm text-danger" data-testid="add-link-error">
          {error}
        </p>
      ) : null}
      <DialogFooter>
        <Button type="button" variant="ghost" onClick={onCancel} disabled={add.isPending}>
          Cancel
        </Button>
        <Button type="submit" disabled={add.isPending} data-testid="add-link-submit">
          {add.isPending ? 'Adding…' : 'Add link'}
        </Button>
      </DialogFooter>
    </form>
  );
}

// ---- Move file ----------------------------------------------------------------

const PROJECT_LEVEL = '__project__';

export function MoveFileDialog({
  projectId,
  file,
  steps,
  onClose,
  onDone,
}: {
  projectId: string;
  /** The newest version of the file group; null = closed. */
  file: FileRead | null;
  /** The live steps of the project, in row order. */
  steps: readonly AttachTarget[];
  onClose: () => void;
  onDone: (message: string) => void;
}): React.JSX.Element {
  const conflict = useEditConflict();
  return (
    <>
      <Dialog open={file !== null} onOpenChange={(open) => (open ? undefined : onClose())}>
        <DialogContent className="max-w-md" data-testid="move-file-dialog">
          <DialogHeader>
            <DialogTitle>{file ? `Move ${file.display_name}` : STEPS_RESOURCES_COPY.moveFile}</DialogTitle>
            <DialogDescription>Choose the step this file belongs to, or keep it on the project only.</DialogDescription>
          </DialogHeader>
          {file ? (
            <MoveFileForm
              key={file.id}
              projectId={projectId}
              file={file}
              steps={steps}
              ask={conflict.ask}
              onCancel={onClose}
              onDone={onDone}
            />
          ) : null}
        </DialogContent>
      </Dialog>
      {conflict.dialog}
    </>
  );
}

function MoveFileForm({
  projectId,
  file,
  steps,
  ask,
  onCancel,
  onDone,
}: {
  projectId: string;
  file: FileRead;
  steps: readonly AttachTarget[];
  ask: ReturnType<typeof useEditConflict>['ask'];
  onCancel: () => void;
  onDone: (message: string) => void;
}): React.JSX.Element {
  useEditSession(true);
  const queryClient = useQueryClient();
  const current = file.step_id ?? null;
  const live = current !== null && steps.some((s) => s.step_id === current);
  const [target, setTarget] = React.useState<string>(live && current !== null ? current : PROJECT_LEVEL);
  const [error, setError] = React.useState<string | null>(null);
  const [pending, setPending] = React.useState(false);
  const id = `move-${file.id}`;

  const submit = async (): Promise<void> => {
    setError(null);
    const next = target === PROJECT_LEVEL ? null : target;
    if (next === current) {
      onCancel();
      return;
    }
    setPending(true);
    try {
      const sent = await sendEditWithBase({
        body: { step_id: next },
        original: { step_id: current },
        send: (withBase) => patchFile(projectId, file.id, withBase),
        ask,
        onUseTheirs: () => queryClient.invalidateQueries({ queryKey: queryKeys.projectWorkspace(projectId) }),
      });
      if (sent.outcome === 'dismissed') {
        setError(CONFLICT_COPY.dismissed);
        return;
      }
      void queryClient.invalidateQueries({ queryKey: queryKeys.projectWorkspace(projectId) });
      const where = next === null ? 'the project level' : (steps.find((s) => s.step_id === next)?.name ?? next);
      onDone(sent.outcome === 'saved' ? `${file.display_name} moved to ${where}.` : CONFLICT_COPY.theirs);
    } catch (err) {
      setError(forbiddenOr(err, 'Your role cannot move files on this project.', 'The file could not be moved. Nothing was changed.'));
    } finally {
      setPending(false);
    }
  };

  return (
    <form
      noValidate
      aria-label={`Move ${file.display_name}`}
      className="space-y-3"
      onSubmit={(e) => {
        e.preventDefault();
        void submit();
      }}
    >
      <div className="flex flex-col gap-0.5">
        <label htmlFor={`${id}-step`} className="text-2xs text-text-muted">
          Step
        </label>
        <select id={`${id}-step`} className={SELECT_CLASS} value={target} onChange={(e) => setTarget(e.target.value)} data-testid="move-file-step">
          <option value={PROJECT_LEVEL}>{STEPS_RESOURCES_COPY.projectLevel}</option>
          {steps.map((s) => (
            <option key={s.step_id} value={s.step_id}>
              {`${s.step_id} ${s.name}`}
            </option>
          ))}
        </select>
      </div>
      {error ? (
        <p role="alert" className="text-sm text-danger" data-testid="move-file-error">
          {error}
        </p>
      ) : null}
      <DialogFooter>
        <Button type="button" variant="ghost" onClick={onCancel} disabled={pending}>
          Cancel
        </Button>
        <Button type="submit" disabled={pending} data-testid="move-file-submit">
          {pending ? 'Saving…' : 'Save'}
        </Button>
      </DialogFooter>
    </form>
  );
}

// ---- Remove link ----------------------------------------------------------------

export function RemoveLinkDialog({
  projectId,
  link,
  onClose,
  onDone,
}: {
  projectId: string;
  link: StepLinkRead | null;
  onClose: () => void;
  onDone: (message: string) => void;
}): React.JSX.Element {
  const remove = useRemoveStepLink(projectId);
  const [error, setError] = React.useState<string | null>(null);
  return (
    <Dialog
      open={link !== null}
      onOpenChange={(open) => {
        if (!open && !remove.isPending) {
          setError(null);
          onClose();
        }
      }}
    >
      <DialogContent className="max-w-md" data-testid="remove-link-dialog">
        <DialogHeader>
          <DialogTitle>{link ? `Remove the link ${link.title}?` : STEPS_RESOURCES_COPY.removeLink}</DialogTitle>
          <DialogDescription>The link is taken off the step. The web page itself is not touched.</DialogDescription>
        </DialogHeader>
        {error ? (
          <p role="alert" className="text-sm text-danger" data-testid="remove-link-error">
            {error}
          </p>
        ) : null}
        <DialogFooter>
          <Button type="button" variant="ghost" onClick={onClose} disabled={remove.isPending}>
            Cancel
          </Button>
          <Button
            type="button"
            variant="danger"
            disabled={remove.isPending || link === null}
            onClick={() => {
              if (!link) return;
              setError(null);
              remove
                .mutateAsync(link.id)
                .then(() => {
                  onDone(`Link ${link.title} removed.`);
                  onClose();
                })
                .catch((err: unknown) =>
                  setError(forbiddenOr(err, 'Your role cannot remove links on this project.', 'The link could not be removed.')),
                );
            }}
            data-testid="remove-link-confirm"
          >
            {remove.isPending ? 'Removing…' : 'Remove link'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
