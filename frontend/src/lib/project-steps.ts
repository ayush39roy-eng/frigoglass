/**
 * P69 (ADR 0078, DOMAIN_RULES "Project-only steps" R69-1…R69-10): a step added
 * to ONE project. Its id is `PS-<n>` (R69-2 as ruled), served on every step
 * list together with `is_project_step`. Presentation only: which steps a
 * project has, their order and their weeks are the server's.
 */

/** R69-2 (as ruled): every step id a request may name, on the server and here. */
export const STEP_ID_PATTERN = /^((PDD|OEM)-[A-Z]|PS-[1-9][0-9]{0,6})$/;

/** A project-only step id (`PS-12`). */
export const PROJECT_STEP_ID_PATTERN = /^PS-[1-9][0-9]{0,6}$/;

export function isStepId(id: string): boolean {
  return STEP_ID_PATTERN.test(id);
}

/** Whether an id names a project-only step. Read the served `is_project_step`
 *  where a row carries it; this is for lists that serve only the id (facets). */
export function isProjectStepId(id: string): boolean {
  return PROJECT_STEP_ID_PATTERN.test(id);
}

/** The short label of a step in narrow places: the letter of a workflow step
 *  (`PDD-E` → `E`), the whole id of a project-only step (`PS-12`). */
export function stepShortLabel(id: string): string {
  if (isProjectStepId(id)) return id;
  const i = id.lastIndexOf('-');
  return i >= 0 ? id.slice(i + 1) : id;
}

export const PROJECT_STEP_COPY = {
  tag: 'This project only',
  tagTitle: 'Added to this project only. Other projects do not have this step.',
} as const;
