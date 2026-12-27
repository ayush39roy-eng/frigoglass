/**
 * P70 (ADR 0079, DOMAIN_RULES "Steps & resources card and step attachments"
 * R70-1 … R70-10): copy and presentation helpers for the project page's
 * "Steps & resources" card. Presentation only: which steps a project has,
 * their weeks, its helpers and whether it is multi-resource are all served.
 * Grouping attachments by the step id they carry is display, not a rule: the
 * server stores the id and decides what a live step is on every write (R70-8).
 */

import type { StepHelperRead } from '@/lib/step-helpers';

import type { FileRead, StepLinkRead, WorkspaceStage } from '../api/types';
import { groupFiles, type FileGroup } from './file-validation';

export const STEPS_RESOURCES_COPY = {
  title: 'Steps & resources',
  /** R70-5: the card and the Multi-resource badge say this sentence verbatim. */
  explanation: 'Projects with a helper or 2+ leaders are scheduled first, with the VIP group, after the next Recalculate.',
  /** R70-5: helpers or 2+ leaders, and the served `multi_resource` is still false. */
  recalcNeeded:
    'This project has a helper or 2+ leaders, but the current plan does not schedule it first yet. Press Recalculate schedule for that to apply.',
  helpers: 'Helpers',
  noHelpers: 'No helpers',
  addHelper: 'Add helper',
  editHelpers: 'Edit helpers',
  attachFile: 'Attach file',
  addLink: 'Add link',
  files: 'Files',
  links: 'Links',
  removedGroup: 'From removed or earlier steps',
  removedGroupHelp:
    'Files and links of a step that is no longer on this project. Nothing was deleted: move a file to another step, take it off the step, or remove a link.',
  noSteps: 'This project has no steps.',
  skipped: 'Skipped',
  moveFile: 'Move',
  detachFile: 'Take off the step',
  removeLink: 'Remove link',
  projectLevel: 'No step (project level)',
  readOnly: 'Read-only: your role can see the steps, helpers, files and links, but not change them.',
} as const;

/** "Ben Ortiz · 2 wk" / "Ben Ortiz · 3 days" / "Ben Ortiz · 1 day": a helper as typed (served). */
export function helperChipText(h: Pick<StepHelperRead, 'engineer_name' | 'amount' | 'unit'>): string {
  const amount = h.unit === 'weeks' ? `${String(h.amount)} wk` : `${String(h.amount)} ${h.amount === 1 ? 'day' : 'days'}`;
  return `${h.engineer_name} · ${amount}`;
}

/** The link's address for an `href`, only when it is an absolute http(s) URL.
 *  The server already refuses anything else (422 `BAD_URL`); this is a second
 *  guard so a stored value can never become a `javascript:` or `data:` link.
 *  Anything else renders as plain text, not as a link. */
export function safeLinkHref(url: string): string | null {
  let parsed: URL;
  try {
    parsed = new URL(url);
  } catch {
    return null;
  }
  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return null;
  if (parsed.host === '' || parsed.username !== '' || parsed.password !== '') return null;
  return parsed.href;
}

/** The host of a link, for its hover text; '' when it does not parse. */
export function linkHost(url: string): string {
  try {
    return new URL(url).host;
  } catch {
    return '';
  }
}

export interface StepAttachments {
  files: FileGroup[];
  links: StepLinkRead[];
}

export interface AttachmentsByStep {
  /** Live step id → its files (grouped by display name, newest version first) and links. */
  byStep: Map<string, StepAttachments>;
  /** R70-9: attachments whose step id is not a live step of the project. */
  removed: StepAttachments;
  /** Removed-step ids seen, in id order (named in the group). */
  removedStepIds: string[];
}

/**
 * Files and links by the step id they carry. A file group belongs to the step
 * of its newest version (the version the Files panel shows). Project-level
 * files (no step id) are not in the card; they stay in the Files panel.
 */
export function attachmentsByStep(
  stages: readonly Pick<WorkspaceStage, 'step_id'>[],
  files: readonly FileRead[],
  links: readonly StepLinkRead[],
): AttachmentsByStep {
  const live = new Set(stages.map((s) => s.step_id));
  const byStep = new Map<string, StepAttachments>();
  const removed: StepAttachments = { files: [], links: [] };
  const removedIds = new Set<string>();
  const bucket = (stepId: string): StepAttachments => {
    if (!live.has(stepId)) {
      removedIds.add(stepId);
      return removed;
    }
    let entry = byStep.get(stepId);
    if (!entry) byStep.set(stepId, (entry = { files: [], links: [] }));
    return entry;
  };
  for (const group of groupFiles(files)) {
    const stepId = group.versions[0]?.step_id;
    if (stepId) bucket(stepId).files.push(group);
  }
  for (const link of links) bucket(link.step_id).links.push(link);
  return { byStep, removed, removedStepIds: [...removedIds].sort() };
}

/** R70-9: the remove-step confirmation names how many attachments move to the group. */
export function removeStepAttachmentNote(attachments: StepAttachments | undefined): string {
  const files = attachments?.files.length ?? 0;
  const links = attachments?.links.length ?? 0;
  if (files === 0 && links === 0) return 'No files or links are attached to this step.';
  const parts = [
    files > 0 ? `${String(files)} ${files === 1 ? 'file' : 'files'}` : null,
    links > 0 ? `${String(links)} ${links === 1 ? 'link' : 'links'}` : null,
  ].filter((p): p is string => p !== null);
  const verb = files + links === 1 ? 'moves' : 'move';
  return `${parts.join(' and ')} on this step ${verb} to "${STEPS_RESOURCES_COPY.removedGroup}" on this page. Nothing is deleted.`;
}

/** P70 (ADR 0079, R70-6): the step a file is attached to, as text. */
export function fileStepText(stepId: string | null | undefined, stages: readonly Pick<WorkspaceStage, 'step_id' | 'name'>[]): string | null {
  if (!stepId) return null;
  const stage = stages.find((s) => s.step_id === stepId);
  return stage ? `Step ${stepId} ${stage.name}` : `Step ${stepId} (no longer on this project)`;
}
