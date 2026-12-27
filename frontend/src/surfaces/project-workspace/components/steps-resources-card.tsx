import * as React from 'react';
import { Download, ExternalLink, FileUp, Info, Link2, Pencil, Plus, Trash2, TriangleAlert, UserPlus, Users } from 'lucide-react';

import { StepKindBadge } from '@/components/shared/step-kind-badge';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { saveBlob } from '@/lib/download';
import { PROJECT_STEP_COPY } from '@/lib/project-steps';
import { helpersOfStep } from '@/lib/step-helpers';
import { usePermission } from '@/stores/session';

import type { FileRead, StepLinkRead, WorkspaceResponse, WorkspaceStage } from '../api/types';
import { downloadFile } from '../api/workspace-api';
import type { FileGroup } from '../lib/file-validation';
import { PROJECT_STEP_DIALOG_COPY, projectStepErrorMessage } from '../lib/project-step-form';
import {
  STEPS_RESOURCES_COPY as COPY,
  attachmentsByStep,
  helperChipText,
  linkHost,
  removeStepAttachmentNote,
  safeLinkHref,
  type StepAttachments,
} from '../lib/step-resources';
import { useProjectStepActions } from '../hooks/use-project-step-actions';
import { ProjectStepNotice, RemoveStepDialog } from './project-step-actions';
import { ProjectStepDialog, type ProjectStepDialogMode } from './project-step-dialog';
import { AddLinkDialog, AttachFileDialog, MoveFileDialog, RemoveLinkDialog, type AttachTarget } from './step-attachment-dialogs';
import { StepHelpersDialog, type HelperStep } from './step-helpers-dialog';

/**
 * P70 (ADR 0079, R70-1 … R70-9): the project page's "Steps & resources" card,
 * full width directly under the header and its notices. One row per live step
 * of the project (the workspace stages, in row order): its id, name, kind,
 * plan weeks, the "This project only" mark, its helpers and its files and
 * links. Attachments of a step that is no longer live are listed last, under
 * "From removed or earlier steps" (R70-9).
 *
 * Read (R70-2): the workspace read only, so every workspace reader (Engineer
 * and Executive Viewer too) sees the card read-only. `GET /projects/{id}/steps`
 * is made only with Project Registration READ (P67-69-R03: no false 403).
 *
 * Actions (the server re-checks every one):
 * - helpers on a design step, and add / edit / remove of the project's own
 *   steps: `project_workspace.write && project_registration.write` (R70-3/4);
 * - attach a file, add a link, move a file, remove a link:
 *   `project_workspace.write` (R70-6/7). A per-project Editor / Admin grant is
 *   not known to the browser, so a grant holder without Workspace WRITE
 *   attaches through the Files panel's server checks only.
 */
export function StepsResourcesCard({ data, canWrite }: { data: WorkspaceResponse; canWrite: boolean }): React.JSX.Element {
  const project = data.project;
  const reg = usePermission('project_registration');
  const canEditSteps = canWrite && reg.write;
  const canAttach = canWrite;
  const actions = useProjectStepActions(project, canEditSteps);

  const stages = React.useMemo(() => [...data.stages].sort((a, b) => a.sequence_order - b.sequence_order), [data.stages]);
  const links = React.useMemo(() => data.step_links ?? [], [data.step_links]);
  const attachments = React.useMemo(() => attachmentsByStep(stages, data.files, links), [stages, data.files, links]);
  const liveTargets: AttachTarget[] = React.useMemo(() => stages.map((s) => ({ step_id: s.step_id, name: s.name })), [stages]);

  const [status, setStatus] = React.useState<string | null>(null);
  const [helperStep, setHelperStep] = React.useState<HelperStep | null>(null);
  const [attachStep, setAttachStep] = React.useState<AttachTarget | null>(null);
  const [linkStep, setLinkStep] = React.useState<AttachTarget | null>(null);
  const [movingFile, setMovingFile] = React.useState<FileRead | null>(null);
  const [removingLink, setRemovingLink] = React.useState<StepLinkRead | null>(null);
  const [stepDialog, setStepDialog] = React.useState<ProjectStepDialogMode | null>(null);
  const [removingStepId, setRemovingStepId] = React.useState<string | null>(null);
  const [downloadError, setDownloadError] = React.useState<string | null>(null);

  const helpers = project.step_helpers ?? [];
  const leaderCount = project.leaders.length;
  // R70-5: helpers or 2+ leaders, but the served flag is still false.
  const recalcNeeded = (helpers.length > 0 || leaderCount >= 2) && project.multi_resource === false;

  const stepsRead = actions.query.data;
  const removingStep = removingStepId === null ? null : (actions.steps.find((s) => s.step_id === removingStepId) ?? null);
  const editingStep = stepDialog?.kind === 'edit' ? stepDialog.step : null;
  const editingHasHelpers = editingStep !== null && helpers.some((h) => h.step_id === editingStep.step_id);

  const download = (file: FileRead): void => {
    setDownloadError(null);
    downloadFile(project.id, file)
      .then(({ blob, filename }) => saveBlob(blob, filename))
      .catch(() => setDownloadError(`${file.display_name} could not be downloaded.`));
  };

  const removed = attachments.removed;
  const hasRemoved = removed.files.length > 0 || removed.links.length > 0;

  return (
    <Card data-testid="steps-resources-card" aria-labelledby="steps-resources-title">
      <CardHeader className="flex-wrap gap-2">
        <div className="min-w-0">
          <CardTitle id="steps-resources-title">{COPY.title}</CardTitle>
          {stepsRead ? (
            <p className="text-2xs text-text-muted" data-testid="project-steps-count">
              {`Steps added to this project only: ${String(stepsRead.project_step_count)} of ${String(stepsRead.project_step_limit)}.`}
            </p>
          ) : null}
        </div>
        {canEditSteps ? (
          <Button
            type="button"
            variant="secondary"
            size="sm"
            onClick={() => setStepDialog({ kind: 'add' })}
            disabled={!stepsRead}
            data-testid="project-step-add"
          >
            <Plus aria-hidden="true" />
            {PROJECT_STEP_DIALOG_COPY.addTitle}
          </Button>
        ) : null}
      </CardHeader>
      <CardContent className="space-y-3">
        <p className="flex items-start gap-1.5 text-xs text-text" data-testid="steps-resources-explanation">
          <Users className="mt-px size-3.5 shrink-0 text-primary" aria-hidden="true" />
          {COPY.explanation}
        </p>
        {recalcNeeded ? (
          <p
            className="flex items-start gap-1.5 rounded border border-warning/40 bg-warning-subtle px-2 py-1.5 text-2xs text-warning-subtle-fg"
            data-testid="steps-resources-recalc-needed"
          >
            <TriangleAlert className="mt-px size-3.5 shrink-0" aria-hidden="true" />
            {COPY.recalcNeeded}
          </p>
        ) : null}
        {!canWrite ? (
          <p className="flex items-start gap-1.5 text-2xs text-text-muted" data-testid="steps-resources-read-only">
            <Info className="mt-px size-3.5 shrink-0" aria-hidden="true" />
            {COPY.readOnly}
          </p>
        ) : null}
        {status ? (
          <p role="status" className="text-2xs text-text" data-testid="steps-resources-status">
            {status}
          </p>
        ) : null}
        <ProjectStepNotice notice={actions.notice} runState={actions.runState} />
        {canEditSteps && actions.query.isError ? (
          <p className="text-xs text-danger" role="alert">
            {projectStepErrorMessage(actions.query.error, "The project's steps could not be loaded, so steps cannot be added or changed now.")}
          </p>
        ) : null}
        {downloadError ? (
          <p className="text-xs text-danger" role="alert">
            {downloadError}
          </p>
        ) : null}

        {stages.length === 0 ? (
          <p className="text-xs text-text-muted">{COPY.noSteps}</p>
        ) : (
          <ol className="rounded-lg border border-border" aria-label="Steps of this project" data-testid="project-steps-list">
            {stages.map((s) => (
              <StepRow
                key={s.step_id}
                stage={s}
                helpers={helpersOfStep(helpers, s.step_id)}
                attachments={attachments.byStep.get(s.step_id)}
                canEditSteps={canEditSteps}
                canAttach={canAttach}
                stepReadAvailable={actions.steps.some((p) => p.step_id === s.step_id)}
                onHelpers={() => setHelperStep({ step_id: s.step_id, name: s.name })}
                onAttach={() => setAttachStep({ step_id: s.step_id, name: s.name })}
                onAddLink={() => setLinkStep({ step_id: s.step_id, name: s.name })}
                onEdit={() => {
                  const step = actions.steps.find((p) => p.step_id === s.step_id);
                  if (step) setStepDialog({ kind: 'edit', step });
                }}
                onRemove={() => setRemovingStepId(s.step_id)}
                onDownload={download}
                onMoveFile={setMovingFile}
                onRemoveLink={setRemovingLink}
              />
            ))}
          </ol>
        )}

        {hasRemoved ? (
          <section
            className="space-y-2 rounded-lg border border-dashed border-border-strong px-3 py-2"
            aria-labelledby="steps-resources-removed-title"
            data-testid="steps-resources-removed"
          >
            <h3 id="steps-resources-removed-title" className="text-xs font-semibold text-text">
              {COPY.removedGroup}
            </h3>
            <p className="text-2xs text-text-muted">{COPY.removedGroupHelp}</p>
            <AttachmentLists
              attachments={removed}
              showStep
              canAttach={canAttach}
              onDownload={download}
              onMoveFile={setMovingFile}
              onRemoveLink={setRemovingLink}
            />
          </section>
        ) : null}
      </CardContent>

      {canEditSteps ? (
        <>
          <StepHelpersDialog project={project} step={helperStep} onClose={() => setHelperStep(null)} onSaved={setStatus} />
          <ProjectStepDialog
            mode={stepDialog}
            onClose={() => setStepDialog(null)}
            steps={actions.steps}
            chambers={actions.chambers}
            chambersError={actions.chambersError}
            hasHelpers={editingHasHelpers}
            onSubmit={actions.submit}
          />
          <RemoveStepDialog
            step={removingStep}
            stage={stages.find((st) => st.step_id === removingStepId) ?? null}
            attachmentNote={removingStepId === null ? undefined : removeStepAttachmentNote(attachments.byStep.get(removingStepId))}
            onClose={() => setRemovingStepId(null)}
            onConfirm={actions.removeStep}
          />
        </>
      ) : null}
      {canAttach ? (
        <>
          <AttachFileDialog
            projectId={project.id}
            step={attachStep}
            onClose={() => setAttachStep(null)}
            onDone={(message) => {
              setStatus(message);
              setAttachStep(null);
            }}
          />
          <AddLinkDialog
            projectId={project.id}
            step={linkStep}
            onClose={() => setLinkStep(null)}
            onDone={(message) => {
              setStatus(message);
              setLinkStep(null);
            }}
          />
          <MoveFileDialog
            projectId={project.id}
            file={movingFile}
            steps={liveTargets}
            onClose={() => setMovingFile(null)}
            onDone={(message) => {
              setStatus(message);
              setMovingFile(null);
            }}
          />
          <RemoveLinkDialog projectId={project.id} link={removingLink} onClose={() => setRemovingLink(null)} onDone={setStatus} />
        </>
      ) : null}
    </Card>
  );
}

function StepRow({
  stage,
  helpers,
  attachments,
  canEditSteps,
  canAttach,
  stepReadAvailable,
  onHelpers,
  onAttach,
  onAddLink,
  onEdit,
  onRemove,
  onDownload,
  onMoveFile,
  onRemoveLink,
}: {
  stage: WorkspaceStage;
  helpers: ReturnType<typeof helpersOfStep>;
  attachments: StepAttachments | undefined;
  canEditSteps: boolean;
  canAttach: boolean;
  /** The step is in the `/steps` read (needed by the edit / remove dialogs). */
  stepReadAvailable: boolean;
  onHelpers: () => void;
  onAttach: () => void;
  onAddLink: () => void;
  onEdit: () => void;
  onRemove: () => void;
  onDownload: (file: FileRead) => void;
  onMoveFile: (file: FileRead) => void;
  onRemoveLink: (link: StepLinkRead) => void;
}): React.JSX.Element {
  const s = stage;
  const isDesign = s.kind === 'design';
  const own = s.is_project_step === true;
  const hasAttachments = attachments !== undefined && (attachments.files.length > 0 || attachments.links.length > 0);
  return (
    <li className="space-y-1.5 border-b border-border px-3 py-2 text-xs last:border-0" data-testid={`project-step-${s.step_id}`}>
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-mono text-2xs text-text-muted">{s.step_id}</span>
        <StepKindBadge kind={s.kind} compact />
        <span className="min-w-0 flex-1 truncate font-medium text-text" title={s.name}>
          {s.name}
        </span>
        {own ? (
          <Badge tone="outline" className="border-dashed" title={PROJECT_STEP_COPY.tagTitle}>
            {PROJECT_STEP_COPY.tag}
          </Badge>
        ) : null}
        {s.skipped ? <Badge tone="neutral">{COPY.skipped}</Badge> : null}
        <span className="tabular-nums text-2xs text-text-muted" data-numeric="" data-testid={`project-step-weeks-${s.step_id}`}>
          {`${String(s.plan_weeks)} wk`}
        </span>
        <span className="flex flex-wrap items-center gap-1">
          {canEditSteps && isDesign ? (
            <Button
              type="button"
              variant="soft"
              size="sm"
              className="h-7"
              onClick={onHelpers}
              aria-label={`${helpers.length > 0 ? COPY.editHelpers : COPY.addHelper} on ${s.name}`}
              data-testid={`step-helpers-edit-${s.step_id}`}
            >
              <UserPlus aria-hidden="true" />
              {helpers.length > 0 ? COPY.editHelpers : COPY.addHelper}
            </Button>
          ) : null}
          {canAttach ? (
            <>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="h-7"
                onClick={onAttach}
                aria-label={`${COPY.attachFile} to ${s.name}`}
                data-testid={`step-attach-${s.step_id}`}
              >
                <FileUp aria-hidden="true" />
                {COPY.attachFile}
              </Button>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="h-7"
                onClick={onAddLink}
                aria-label={`${COPY.addLink} to ${s.name}`}
                data-testid={`step-link-add-${s.step_id}`}
              >
                <Link2 aria-hidden="true" />
                {COPY.addLink}
              </Button>
            </>
          ) : null}
          {canEditSteps && own ? (
            <>
              <Button
                type="button"
                variant="ghost"
                size="icon"
                className="size-7"
                aria-label={`Edit ${s.name}`}
                title="Edit"
                onClick={onEdit}
                disabled={!stepReadAvailable}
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
                onClick={onRemove}
                disabled={!stepReadAvailable}
                data-testid={`project-step-remove-${s.step_id}`}
              >
                <Trash2 />
              </Button>
            </>
          ) : null}
        </span>
      </div>
      {helpers.length > 0 ? (
        <p className="flex flex-wrap items-center gap-1 pl-1 text-2xs text-text-muted" data-testid={`step-helpers-${s.step_id}`}>
          <span className="font-semibold">{`${COPY.helpers}:`}</span>
          {helpers.map((h) => (
            <span key={h.engineer_id} className="rounded-sm bg-primary-subtle px-1.5 py-0.5 text-primary-subtle-fg">
              {helperChipText(h)}
            </span>
          ))}
        </p>
      ) : null}
      {hasAttachments ? (
        <AttachmentLists
          attachments={attachments}
          stepId={s.step_id}
          canAttach={canAttach}
          onDownload={onDownload}
          onMoveFile={onMoveFile}
          onRemoveLink={onRemoveLink}
        />
      ) : null}
    </li>
  );
}

function AttachmentLists({
  attachments,
  stepId,
  showStep = false,
  canAttach,
  onDownload,
  onMoveFile,
  onRemoveLink,
}: {
  attachments: StepAttachments;
  stepId?: string;
  /** In the removed group: name the step id each attachment still carries. */
  showStep?: boolean;
  canAttach: boolean;
  onDownload: (file: FileRead) => void;
  onMoveFile: (file: FileRead) => void;
  onRemoveLink: (link: StepLinkRead) => void;
}): React.JSX.Element {
  const suffix = stepId ?? 'removed';
  return (
    <div className="space-y-1 pl-1">
      {attachments.files.length > 0 ? (
        <ul className="flex flex-col gap-0.5" aria-label={COPY.files} data-testid={`step-files-${suffix}`}>
          {attachments.files.map((g) => (
            <FileItem key={g.display_name} group={g} showStep={showStep} canAttach={canAttach} onDownload={onDownload} onMove={onMoveFile} />
          ))}
        </ul>
      ) : null}
      {attachments.links.length > 0 ? (
        <ul className="flex flex-col gap-0.5" aria-label={COPY.links} data-testid={`step-links-${suffix}`}>
          {attachments.links.map((l) => (
            <LinkItem key={l.id} link={l} showStep={showStep} canAttach={canAttach} onRemove={onRemoveLink} />
          ))}
        </ul>
      ) : null}
    </div>
  );
}

function FileItem({
  group,
  showStep,
  canAttach,
  onDownload,
  onMove,
}: {
  group: FileGroup;
  showStep: boolean;
  canAttach: boolean;
  onDownload: (file: FileRead) => void;
  onMove: (file: FileRead) => void;
}): React.JSX.Element | null {
  const file = group.versions[0];
  if (!file) return null;
  return (
    <li className="flex flex-wrap items-center gap-1.5 text-2xs" data-testid={`step-file-${file.id}`}>
      <FileUp className="size-3 shrink-0 text-text-muted" aria-hidden="true" />
      <span className="min-w-0 truncate text-text" title={file.display_name}>
        {file.display_name}
      </span>
      <Badge tone="outline">v{file.version}</Badge>
      {showStep && file.step_id ? <span className="font-mono text-text-muted">{`was ${file.step_id}`}</span> : null}
      <Button
        type="button"
        variant="ghost"
        size="icon"
        className="size-6"
        onClick={() => onDownload(file)}
        aria-label={`Download ${file.display_name} v${String(file.version)}`}
      >
        <Download className="size-3" />
      </Button>
      {canAttach ? (
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="h-6 px-1.5 text-2xs"
          onClick={() => onMove(file)}
          aria-label={`${COPY.moveFile} ${file.display_name}`}
          data-testid={`step-file-move-${file.id}`}
        >
          {COPY.moveFile}
        </Button>
      ) : null}
    </li>
  );
}

function LinkItem({
  link,
  showStep,
  canAttach,
  onRemove,
}: {
  link: StepLinkRead;
  showStep: boolean;
  canAttach: boolean;
  onRemove: (link: StepLinkRead) => void;
}): React.JSX.Element {
  // R70-7: plain text in an anchor, opened in a new tab without an opener;
  // a value that is not an http(s) URL is shown as text, never as a link.
  const href = safeLinkHref(link.url);
  const host = linkHost(link.url);
  return (
    <li className="flex flex-wrap items-center gap-1.5 text-2xs" data-testid={`step-link-${link.id}`}>
      <ExternalLink className="size-3 shrink-0 text-text-muted" aria-hidden="true" />
      {href !== null ? (
        <a
          href={href}
          target="_blank"
          rel="noopener noreferrer"
          className="min-w-0 truncate font-medium text-primary underline underline-offset-2"
          title={host ? `${link.title} (${host}, opens in a new tab)` : `${link.title} (opens in a new tab)`}
        >
          {link.title}
          <span className="sr-only"> (opens in a new tab)</span>
        </a>
      ) : (
        <span className="min-w-0 truncate text-text" data-testid={`step-link-text-${link.id}`}>
          {link.title}
        </span>
      )}
      {host ? <span className="text-text-subtle">{host}</span> : null}
      {showStep ? <span className="font-mono text-text-muted">{`was ${link.step_id}`}</span> : null}
      {canAttach ? (
        <Button
          type="button"
          variant="ghost"
          size="icon"
          className="size-6"
          onClick={() => onRemove(link)}
          aria-label={`${COPY.removeLink} ${link.title}`}
          data-testid={`step-link-remove-${link.id}`}
        >
          <Trash2 className="size-3" />
        </Button>
      ) : null}
    </li>
  );
}
