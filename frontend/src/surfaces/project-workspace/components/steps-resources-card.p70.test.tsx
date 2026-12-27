import { beforeEach, describe, expect, it, vi } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import axe from 'axe-core';
import { Route, Routes } from 'react-router-dom';

import { renderWithProviders } from '@/test/render';
import { ROLE_MATRIX } from '@/test/roles';
import { permissionsFrom } from '@/test/session';
import { ApiError } from '@/lib/api/client';
import { API_ERROR_MESSAGES } from '@/lib/api/error-messages';
import type { ProjectStepRead } from '@/lib/api/project-steps';
import type { StepHelperRead } from '@/lib/step-helpers';
import type { RoleName } from '@/types/enums';

const http = vi.hoisted(() => ({ get: vi.fn(), send: vi.fn(), upload: vi.fn(), download: vi.fn() }));
vi.mock('@/lib/api/client', async () => {
  const actual = await vi.importActual<typeof import('@/lib/api/client')>('@/lib/api/client');
  return {
    ...actual,
    apiGet: (...a: unknown[]) => http.get(...a),
    apiSend: (...a: unknown[]) => http.send(...a),
    apiUpload: (...a: unknown[]) => http.upload(...a),
    apiDownload: (...a: unknown[]) => http.download(...a),
  };
});
const reg = vi.hoisted(() => ({ updateProject: vi.fn() }));
vi.mock('@/surfaces/registration/api/registration-api', async () => {
  const actual = await vi.importActual<typeof import('@/surfaces/registration/api/registration-api')>(
    '@/surfaces/registration/api/registration-api',
  );
  return { ...actual, updateProject: (...a: unknown[]) => reg.updateProject(...a) };
});
vi.mock('@/lib/api/reference', async () => {
  const actual = await vi.importActual<typeof import('@/lib/api/reference')>('@/lib/api/reference');
  return {
    ...actual,
    useHubs: () => ({
      data: [{ id: 'hub-1', name: 'R&D-Greece', lab_region: 'Greece', is_oem: false, capacity_hub_id: null, capacity_hub_name: null }],
    }),
  };
});

import type { FileRead, StepLinkRead, WorkspaceResponse, WorkspaceStage } from '../api/types';
import { stage, workspaceFixture } from '../test-fixtures';
import ProjectWorkspacePage from '../ProjectWorkspacePage';
import { STEPS_RESOURCES_COPY as COPY, removeStepAttachmentNote, safeLinkHref } from '../lib/step-resources';
import { FilesPanel } from './files-panel';
import { StepsResourcesCard } from './steps-resources-card';

/**
 * P70-T03 (ADR 0079, R70-1 … R70-9): the "Steps & resources" card.
 * Rows from the workspace read (steps, helpers, files and links per step, the
 * removed-steps group); helper dialog through `PATCH /projects/{id}` with the
 * full list + base and the 409 dialog; attach file (upload with `step_id`),
 * add / remove link, move / detach a file; the R70-5 sentence and the
 * "Recalculate needed" note; gating; link rendering safety; Engineer and
 * Executive Viewer read-only with no `/steps` call; axe at every impact.
 */
vi.setConfig({ testTimeout: 30_000 });

async function allAxeViolations(node: Element): Promise<string[]> {
  const result = await axe.run(node, {
    rules: { 'color-contrast': { enabled: false }, region: { enabled: false } },
    resultTypes: ['violations'],
  });
  return result.violations.map(
    (v) => `${v.id} (${v.impact ?? 'unknown'}): ${v.nodes.map((n) => n.target.join(' ')).join(', ')}`,
  );
}

function ps(id: string, name: string, kind: ProjectStepRead['kind'], order: number, over: Partial<ProjectStepRead> = {}): ProjectStepRead {
  return {
    step_id: id, code: id.split('-')[1]!, name, kind, sequence_order: order, is_project_step: false,
    predecessor_ids: [], successor_ids: [], chamber_ids: [], weeks: 2, lab_hold_weeks: null,
    status: 'Not Started', step_excluded: false, ...over,
  };
}

const STEPS: ProjectStepRead[] = [
  ps('PDD-A', 'Marketing Brief', 'design', 1),
  ps('PDD-B', 'Feasibility Study', 'design', 2, { weeks: 4 }),
  ps('PDD-C', 'Business Case Approval', 'elapsed', 3),
  ps('PS-7', 'Customer sign-off', 'design', 4, { is_project_step: true, code: 'SIGN_OFF', weeks: 1 }),
];
const stepsRead = () => ({ project_id: 'p-1', workflow_id: 'PDD', steps: STEPS, project_step_count: 1, project_step_limit: 10 });

function stagesFrom(steps: readonly ProjectStepRead[]): WorkspaceStage[] {
  return steps.map((p, i) =>
    stage(i, { step_id: p.step_id, code: p.code, name: p.name, kind: p.kind, sequence_order: p.sequence_order, plan_weeks: p.weeks, is_project_step: p.is_project_step }),
  );
}

function helper(step_id: string, step_name: string, engineer_id: string, engineer_name: string, amount: number, unit: 'weeks' | 'days'): StepHelperRead {
  return { step_id, step_name, engineer_id, engineer_name, amount, unit, help_days: unit === 'weeks' ? amount * 5 : amount, added_week: 31 };
}

function file(id: string, name: string, step_id: string | null, over: Partial<FileRead> = {}): FileRead {
  return {
    id, display_name: name, category: 'Drawing', description: null, version: 1, size_bytes: 1000,
    content_type: 'application/pdf', uploaded_by_name: 'Sam Super', created_at: '2026-12-20T09:00:00Z', step_id, ...over,
  };
}

function link(id: string, step_id: string, url: string, title: string): StepLinkRead {
  return { id, step_id, url, title, created_by_name: 'Sam Super', created_at: '2026-12-21T09:00:00Z' };
}

const HELPERS = [
  helper('PDD-B', 'Feasibility Study', 'eng-2', 'Ben Ortiz', 2, 'weeks'),
  helper('PDD-B', 'Feasibility Study', 'eng-3', 'Chris Diaz', 3, 'days'),
];
const FILES = [
  file('f-1', 'Concept sketch', 'PDD-B'),
  file('f-2', 'Old drawing', 'PS-3'),
  file('f-3', 'Charter', null),
];
const LINKS = [
  link('l-1', 'PDD-A', 'https://share.example.com/brief?x=1', 'Brief folder'),
  link('l-2', 'PS-3', 'https://wiki.example.com/old', 'Old wiki'),
];

function wsData(over: Partial<WorkspaceResponse['project']> = {}, extra: Partial<WorkspaceResponse> = {}): WorkspaceResponse {
  const base = workspaceFixture();
  return {
    ...base,
    project: { ...base.project, id: 'p-1', hub_id: 'hub-1', step_helpers: HELPERS, multi_resource: true, ...over },
    stages: stagesFrom(STEPS),
    files: FILES,
    step_links: LINKS,
    ...extra,
  };
}

function renderCard(data = wsData(), canWrite = true, options?: Parameters<typeof renderWithProviders>[1]) {
  return renderWithProviders(<StepsResourcesCard data={data} canWrite={canWrite} />, options);
}

function stepsCalls(): unknown[][] {
  return http.get.mock.calls.filter((c) => String(c[0]).endsWith('/steps'));
}

const ENGINEERS = [
  { id: 'eng-1', name: 'Anna Leader', hub_id: 'hub-1' },
  { id: 'eng-2', name: 'Ben Ortiz', hub_id: 'hub-1' },
  { id: 'eng-3', name: 'Chris Diaz', hub_id: 'hub-1' },
  { id: 'eng-4', name: 'Dana Fox', hub_id: 'hub-1' },
];

beforeEach(() => {
  vi.clearAllMocks();
  http.get.mockImplementation((path: string) => {
    if (path === '/projects/p-1/steps') return Promise.resolve(stepsRead());
    if (path === '/chambers') return Promise.resolve([]);
    if (path === '/engineers') return Promise.resolve(ENGINEERS);
    return Promise.reject(new Error(`unexpected GET ${path}`));
  });
});

describe('Steps & resources card: rows (R70-2)', () => {
  it('shows every live step with id, name, kind, weeks, the project-only mark, helpers, files and links', async () => {
    renderCard();
    const list = await screen.findByTestId('project-steps-list');
    const items = within(list).getAllByRole('listitem').filter((li) => li.parentElement === list);
    expect(items.map((li) => li.getAttribute('data-testid'))).toEqual([
      'project-step-PDD-A', 'project-step-PDD-B', 'project-step-PDD-C', 'project-step-PS-7',
    ]);
    const b = screen.getByTestId('project-step-PDD-B');
    expect(within(b).getByText('PDD-B')).toBeInTheDocument();
    expect(within(b).getByText('Feasibility Study')).toBeInTheDocument();
    expect(screen.getByTestId('project-step-weeks-PDD-B')).toHaveTextContent('4 wk');
    expect(screen.getByTestId('step-helpers-PDD-B')).toHaveTextContent('Ben Ortiz · 2 wk');
    expect(screen.getByTestId('step-helpers-PDD-B')).toHaveTextContent('Chris Diaz · 3 days');
    expect(within(b).getByTestId('step-file-f-1')).toHaveTextContent('Concept sketch');
    expect(screen.getByTestId('project-step-PS-7')).toHaveTextContent('This project only');
    expect(screen.getByTestId('project-step-PDD-A')).not.toHaveTextContent('This project only');
    expect(within(screen.getByTestId('project-step-PDD-A')).getByRole('link', { name: /Brief folder/ })).toBeInTheDocument();
    // A project-level file stays in the Files panel only.
    expect(screen.queryByText('Charter')).toBeNull();
  });

  it('lists attachments of a step no longer on the project under "From removed or earlier steps" (R70-9)', async () => {
    renderCard();
    const group = await screen.findByTestId('steps-resources-removed');
    expect(within(group).getByRole('heading', { name: COPY.removedGroup })).toBeInTheDocument();
    expect(within(group).getByTestId('step-file-f-2')).toHaveTextContent('Old drawing');
    expect(within(group).getByTestId('step-file-f-2')).toHaveTextContent('was PS-3');
    expect(within(group).getByTestId('step-link-l-2')).toHaveTextContent('Old wiki');
    expect(within(group).getByTestId('step-file-move-f-2')).toBeInTheDocument();
    expect(within(group).getByTestId('step-link-remove-l-2')).toBeInTheDocument();
  });

  it('no removed group when every attachment is on a live step; no links, no anchors', async () => {
    renderCard(wsData({}, { files: [FILES[0]!], step_links: [] }));
    await screen.findByTestId('project-steps-list');
    expect(screen.queryByTestId('steps-resources-removed')).toBeNull();
    expect(screen.queryByRole('link')).toBeNull();
  });
});

describe('Steps & resources card: explanation (R70-5)', () => {
  it('says the sentence verbatim', async () => {
    renderCard();
    expect(await screen.findByTestId('steps-resources-explanation')).toHaveTextContent(
      'Projects with a helper or 2+ leaders are scheduled first, with the VIP group, after the next Recalculate.',
    );
    expect(COPY.explanation).toContain('scheduled first, with the VIP group');
  });

  it.each([
    ['helpers, served multi_resource false', { step_helpers: HELPERS, multi_resource: false }, true],
    ['2 leaders, served multi_resource false', {
      step_helpers: [], multi_resource: false,
      leaders: [{ engineer_id: 'eng-1', name: 'Anna Leader' }, { engineer_id: 'eng-4', name: 'Dana Fox' }],
    }, true],
    ['helpers, served multi_resource true', { step_helpers: HELPERS, multi_resource: true }, false],
    ['no helpers, 1 leader', { step_helpers: [], multi_resource: false }, false],
  ] as const)('"Recalculate needed": %s', async (_label, over, shown) => {
    renderCard(wsData(over as Partial<WorkspaceResponse['project']>));
    await screen.findByTestId('project-steps-list');
    if (shown) expect(screen.getByTestId('steps-resources-recalc-needed')).toHaveTextContent(/Recalculate/);
    else expect(screen.queryByTestId('steps-resources-recalc-needed')).toBeNull();
  });
});

describe('Steps & resources card: link rendering safety (R70-7)', () => {
  it('renders an http(s) link as text in an anchor that opens a new tab without an opener', async () => {
    renderCard();
    const a = within(await screen.findByTestId('step-link-l-1')).getByRole('link');
    expect(a).toHaveAttribute('href', 'https://share.example.com/brief?x=1');
    expect(a).toHaveAttribute('target', '_blank');
    expect(a).toHaveAttribute('rel', 'noopener noreferrer');
    expect(a).toHaveTextContent('Brief folder');
  });

  it.each(['javascript:alert(1)', 'data:text/html,<script>alert(1)</script>', 'vbscript:msgbox', 'file:///etc/passwd', 'https://user:pw@evil.example.com/', 'not a url'])(
    'a stored value %s is never an anchor (text only)',
    async (url) => {
      renderCard(wsData({}, { step_links: [link('l-9', 'PDD-A', url, 'Suspicious')] }));
      const row = await screen.findByTestId('step-link-l-9');
      expect(within(row).queryByRole('link')).toBeNull();
      expect(row.querySelector('a')).toBeNull();
      expect(within(row).getByTestId('step-link-text-l-9')).toHaveTextContent('Suspicious');
      expect(safeLinkHref(url)).toBeNull();
    },
  );

  it('a title with markup is shown as text, never parsed', async () => {
    const title = '<img src=x onerror="alert(1)"><b>bold</b>';
    const { container } = renderCard(wsData({}, { step_links: [link('l-8', 'PDD-A', 'https://ok.example.com/', title)] }));
    const row = await screen.findByTestId('step-link-l-8');
    expect(within(row).getByRole('link')).toHaveTextContent(title);
    expect(container.querySelector('img')).toBeNull();
    expect(container.querySelector('b')).toBeNull();
  });
});

describe('Steps & resources card: gating', () => {
  it('Super Admin: helper buttons on design steps only, attach / link on every step, edit / remove on project-only steps', async () => {
    renderCard();
    await screen.findByTestId('project-steps-count');
    expect(screen.getByTestId('step-helpers-edit-PDD-A')).toHaveTextContent('Add helper');
    expect(screen.getByTestId('step-helpers-edit-PDD-B')).toHaveTextContent('Edit helpers');
    expect(screen.queryByTestId('step-helpers-edit-PDD-C')).toBeNull();
    for (const id of ['PDD-A', 'PDD-B', 'PDD-C', 'PS-7']) {
      expect(screen.getByTestId(`step-attach-${id}`)).toBeInTheDocument();
      expect(screen.getByTestId(`step-link-add-${id}`)).toBeInTheDocument();
    }
    expect(screen.getByTestId('project-step-edit-PS-7')).toBeEnabled();
    expect(screen.queryByTestId('project-step-edit-PDD-A')).toBeNull();
    expect(screen.getByTestId('project-step-add')).toHaveTextContent('Add step to this project');
  });

  it('Workspace WRITE without Registration WRITE: attach and link only (no helpers, no step changes)', async () => {
    renderCard(wsData(), true, {
      session: { roles: ['Engineer'], permissions: permissionsFrom({ project_workspace: 'rw', project_registration: 'r' }) },
    });
    await screen.findByTestId('project-steps-count');
    expect(screen.getByTestId('step-attach-PDD-A')).toBeInTheDocument();
    expect(screen.getByTestId('step-link-remove-l-1')).toBeInTheDocument();
    expect(screen.queryByTestId('step-helpers-edit-PDD-A')).toBeNull();
    expect(screen.queryByTestId('project-step-add')).toBeNull();
    expect(screen.queryByTestId('project-step-edit-PS-7')).toBeNull();
    expect(http.get).not.toHaveBeenCalledWith('/chambers', expect.anything());
  });

  const NO_REG_READ: RoleName[] = ['Engineer', 'Executive Viewer'];
  it.each(NO_REG_READ)('%s: read-only card from the workspace, no /steps call, no alert, links still open', async (role) => {
    http.get.mockImplementation((path: string) => {
      if (path.endsWith('/steps')) return Promise.reject(new ApiError(403, 'Forbidden', 'no'));
      return Promise.reject(new Error(`unexpected GET ${path}`));
    });
    const { container } = renderCard(wsData(), false, { session: { roles: [role], permissions: ROLE_MATRIX[role] } });
    await screen.findByTestId('project-steps-list');
    await new Promise((r) => setTimeout(r, 50));
    expect(stepsCalls()).toEqual([]);
    expect(http.get).not.toHaveBeenCalled();
    expect(screen.queryByRole('alert')).toBeNull();
    expect(screen.getByTestId('steps-resources-read-only')).toBeInTheDocument();
    expect(screen.getByTestId('step-helpers-PDD-B')).toHaveTextContent('Ben Ortiz · 2 wk');
    expect(within(screen.getByTestId('step-link-l-1')).getByRole('link')).toBeInTheDocument();
    expect(within(container).queryByRole('button', { name: /Add helper|Edit helpers|Attach file|Add link|Move|Remove/ })).toBeNull();
    // Downloading stays available to readers, as in the Files panel.
    expect(screen.getByRole('button', { name: 'Download Concept sketch v1' })).toBeInTheDocument();
    expect(await allAxeViolations(container)).toEqual([]);
  });
});

describe('Steps & resources card: helpers dialog (R70-3)', () => {
  async function openHelpers(user: ReturnType<typeof userEvent.setup>, stepId: string) {
    await screen.findByTestId('project-steps-list');
    await user.click(screen.getByTestId(`step-helpers-edit-${stepId}`));
    return screen.findByTestId('step-helpers-dialog');
  }

  it('Add helper on one step sends the FULL list (other steps unchanged) with base.step_helpers', async () => {
    const user = userEvent.setup();
    reg.updateProject.mockResolvedValue({ project: wsData().project, recalc: null });
    renderCard();
    const dialog = await openHelpers(user, 'PDD-A');
    expect(within(dialog).getByRole('heading', { name: 'Helpers on Marketing Brief' })).toBeInTheDocument();
    expect(within(dialog).getByText(COPY.explanation)).toBeInTheDocument();
    await user.click(within(dialog).getByTestId('step-helpers-add'));
    const row = within(dialog).getByTestId('step-helper-row');
    // The only step offered is this one, pre-picked.
    expect(within(row).getByTestId('step-helper-step')).toHaveValue('PDD-A');
    await waitFor(() => expect(within(row).getAllByRole('option', { name: 'Dana Fox' })).toHaveLength(1));
    // The leader (eng-1) is not offered.
    expect(within(row).queryByRole('option', { name: 'Anna Leader' })).toBeNull();
    await user.selectOptions(within(row).getByTestId('step-helper-engineer'), 'eng-4');
    await user.type(within(row).getByTestId('step-helper-amount'), '4');
    await user.click(within(row).getByTestId('step-helper-unit-days'));
    expect(await allAxeViolations(dialog)).toEqual([]);
    await user.click(within(dialog).getByTestId('step-helpers-save'));
    await waitFor(() => expect(reg.updateProject).toHaveBeenCalledTimes(1));
    const [projectId, body] = reg.updateProject.mock.calls[0] as [string, Record<string, unknown>];
    expect(projectId).toBe('p-1');
    expect(body).toEqual({
      step_helpers: [
        { step_id: 'PDD-A', engineer_id: 'eng-4', amount: 4, unit: 'days' },
        { step_id: 'PDD-B', engineer_id: 'eng-2', amount: 2, unit: 'weeks' },
        { step_id: 'PDD-B', engineer_id: 'eng-3', amount: 3, unit: 'days' },
      ],
      base: {
        step_helpers: [
          { step_id: 'PDD-B', engineer_id: 'eng-2', amount: 2, unit: 'weeks' },
          { step_id: 'PDD-B', engineer_id: 'eng-3', amount: 3, unit: 'days' },
        ],
      },
    });
    await waitFor(() => expect(screen.queryByTestId('step-helpers-dialog')).toBeNull());
    expect(screen.getByTestId('steps-resources-status')).toHaveTextContent('Helpers on Marketing Brief saved.');
  });

  it('Edit helpers: removing one helper of a step keeps the others', async () => {
    const user = userEvent.setup();
    reg.updateProject.mockResolvedValue({ project: wsData().project, recalc: null });
    renderCard();
    const dialog = await openHelpers(user, 'PDD-B');
    const rows = within(dialog).getAllByTestId('step-helper-row');
    expect(rows).toHaveLength(2);
    await user.click(within(rows[1]!).getByTestId('step-helper-remove'));
    await user.click(within(dialog).getByTestId('step-helpers-save'));
    await waitFor(() => expect(reg.updateProject).toHaveBeenCalledTimes(1));
    expect((reg.updateProject.mock.calls[0] as [string, { step_helpers: unknown }])[1].step_helpers).toEqual([
      { step_id: 'PDD-B', engineer_id: 'eng-2', amount: 2, unit: 'weeks' },
    ]);
  });

  it('an incomplete row is held back in the browser', async () => {
    const user = userEvent.setup();
    renderCard();
    const dialog = await openHelpers(user, 'PDD-A');
    await user.click(within(dialog).getByTestId('step-helpers-add'));
    await user.click(within(dialog).getByTestId('step-helpers-save'));
    expect(await within(dialog).findByTestId('step-helpers-error')).toBeInTheDocument();
    expect(reg.updateProject).not.toHaveBeenCalled();
  });

  it.each(['HELPER_LIMIT', 'HELPER_IS_LEADER', 'HELPER_AMOUNT_RANGE', 'HELPER_INACTIVE'])(
    'a 422 %s lands on the field with readable copy',
    async (code) => {
      const user = userEvent.setup();
      reg.updateProject.mockRejectedValue(new ApiError(422, 'refused', `raw ${code}`, code));
      renderCard();
      const dialog = await openHelpers(user, 'PDD-B');
      await user.click(within(within(dialog).getAllByTestId('step-helper-row')[1]!).getByTestId('step-helper-remove'));
      await user.click(within(dialog).getByTestId('step-helpers-save'));
      const err = await within(dialog).findByTestId('step-helpers-error');
      expect(err).toHaveTextContent(API_ERROR_MESSAGES[code]!);
      expect(err).not.toHaveTextContent(code);
      expect(await allAxeViolations(dialog)).toEqual([]);
    },
  );

  it('a 409 EDIT_CONFLICT opens the conflict dialog; Keep mine resends with the stored base', async () => {
    const user = userEvent.setup();
    const conflictBody = {
      code: 'EDIT_CONFLICT',
      detail: 'Someone else changed this while you were editing.',
      conflicts: [{
        entity: 'project', id: 'p-1', label: 'Cooler Alpha', field: 'step_helpers',
        your_value: [], current_value: [{ step_id: 'PDD-B', engineer_id: 'eng-2', amount: 5, unit: 'weeks' }],
        changed_by: 'Other Admin', changed_at: '2026-12-26T10:00:00Z',
      }],
    };
    reg.updateProject
      .mockRejectedValueOnce(new ApiError(409, conflictBody.detail, conflictBody.detail, 'EDIT_CONFLICT', undefined, conflictBody))
      .mockResolvedValueOnce({ project: wsData().project, recalc: null });
    renderCard();
    const dialog = await openHelpers(user, 'PDD-B');
    await user.click(within(within(dialog).getAllByTestId('step-helper-row')[1]!).getByTestId('step-helper-remove'));
    await user.click(within(dialog).getByTestId('step-helpers-save'));
    const conflict = await screen.findByTestId('edit-conflict-dialog');
    await user.click(within(conflict).getByRole('button', { name: /Keep mine/ }));
    await waitFor(() => expect(reg.updateProject).toHaveBeenCalledTimes(2));
    expect((reg.updateProject.mock.calls[1] as [string, { base: unknown }])[1].base).toEqual({
      step_helpers: conflictBody.conflicts[0]!.current_value,
    });
  });
});

describe('Steps & resources card: files and links per step (R70-6 / R70-7)', () => {
  it('Attach file uploads with the step id', async () => {
    const user = userEvent.setup();
    http.upload.mockResolvedValue(file('f-9', 'Spec', 'PDD-A'));
    renderCard();
    await screen.findByTestId('project-steps-list');
    await user.click(screen.getByTestId('step-attach-PDD-A'));
    const dialog = await screen.findByTestId('attach-file-dialog');
    await user.upload(within(dialog).getByTestId('attach-file-input'), new File(['x'], 'spec.pdf', { type: 'application/pdf' }));
    await user.selectOptions(within(dialog).getByLabelText(/Category/), 'Drawing');
    expect(await allAxeViolations(dialog)).toEqual([]);
    await user.click(within(dialog).getByTestId('attach-file-submit'));
    await waitFor(() => expect(http.upload).toHaveBeenCalledTimes(1));
    const [path, form] = http.upload.mock.calls[0] as [string, FormData];
    expect(path).toBe('/projects/p-1/files');
    expect(form.get('step_id')).toBe('PDD-A');
    expect(form.get('display_name')).toBe('spec.pdf');
    expect(form.get('category')).toBe('Drawing');
    await waitFor(() => expect(screen.queryByTestId('attach-file-dialog')).toBeNull());
    expect(screen.getByTestId('steps-resources-status')).toHaveTextContent('File spec.pdf attached to Marketing Brief.');
  });

  it('a 422 STEP_NOT_IN_PROJECT on upload shows readable copy', async () => {
    const user = userEvent.setup();
    http.upload.mockRejectedValue(new ApiError(422, 'refused', 'raw', 'STEP_NOT_IN_PROJECT'));
    renderCard();
    await screen.findByTestId('project-steps-list');
    await user.click(screen.getByTestId('step-attach-PDD-A'));
    const dialog = await screen.findByTestId('attach-file-dialog');
    await user.upload(within(dialog).getByTestId('attach-file-input'), new File(['x'], 'spec.pdf', { type: 'application/pdf' }));
    await user.selectOptions(within(dialog).getByLabelText(/Category/), 'Drawing');
    await user.click(within(dialog).getByTestId('attach-file-submit'));
    expect(await within(dialog).findByTestId('attach-file-error')).toHaveTextContent(API_ERROR_MESSAGES.STEP_NOT_IN_PROJECT!);
  });

  it('Add link posts {step_id, url, title}; an empty title is left out (the server uses the host)', async () => {
    const user = userEvent.setup();
    http.send.mockResolvedValue(link('l-5', 'PDD-C', 'https://a.example.com/x', 'a.example.com'));
    renderCard();
    await screen.findByTestId('project-steps-list');
    await user.click(screen.getByTestId('step-link-add-PDD-C'));
    let dialog = await screen.findByTestId('add-link-dialog');
    expect(await allAxeViolations(dialog)).toEqual([]);
    await user.type(within(dialog).getByTestId('add-link-url'), '  https://a.example.com/x  ');
    await user.click(within(dialog).getByTestId('add-link-submit'));
    await waitFor(() => expect(http.send).toHaveBeenCalledWith('POST', '/projects/p-1/step-links', { step_id: 'PDD-C', url: 'https://a.example.com/x' }));
    await waitFor(() => expect(screen.queryByTestId('add-link-dialog')).toBeNull());
    await user.click(screen.getByTestId('step-link-add-PDD-C'));
    dialog = await screen.findByTestId('add-link-dialog');
    await user.type(within(dialog).getByTestId('add-link-url'), 'https://b.example.com/');
    await user.type(within(dialog).getByTestId('add-link-title'), 'Test plan');
    await user.click(within(dialog).getByTestId('add-link-submit'));
    await waitFor(() =>
      expect(http.send).toHaveBeenLastCalledWith('POST', '/projects/p-1/step-links', { step_id: 'PDD-C', url: 'https://b.example.com/', title: 'Test plan' }),
    );
  });

  it('an empty address is held back in the browser', async () => {
    const user = userEvent.setup();
    renderCard();
    await screen.findByTestId('project-steps-list');
    await user.click(screen.getByTestId('step-link-add-PDD-A'));
    const dialog = await screen.findByTestId('add-link-dialog');
    await user.click(within(dialog).getByTestId('add-link-submit'));
    expect(await within(dialog).findByTestId('add-link-error')).toHaveTextContent('Enter the web address.');
    expect(http.send).not.toHaveBeenCalled();
  });

  it.each(['BAD_URL', 'LINK_LIMIT', 'STEP_NOT_IN_PROJECT'])('a 422 %s shows readable copy and keeps the dialog open', async (code) => {
    const user = userEvent.setup();
    http.send.mockRejectedValue(new ApiError(422, 'refused', `raw ${code}`, code));
    renderCard();
    await screen.findByTestId('project-steps-list');
    await user.click(screen.getByTestId('step-link-add-PDD-A'));
    const dialog = await screen.findByTestId('add-link-dialog');
    await user.type(within(dialog).getByTestId('add-link-url'), 'javascript:alert(1)');
    await user.click(within(dialog).getByTestId('add-link-submit'));
    const err = await within(dialog).findByTestId('add-link-error');
    expect(err).toHaveTextContent(API_ERROR_MESSAGES[code]!);
    expect(err).not.toHaveTextContent(code);
    expect(await allAxeViolations(dialog)).toEqual([]);
  });

  it('Remove link asks, then sends DELETE', async () => {
    const user = userEvent.setup();
    http.send.mockResolvedValue(undefined);
    renderCard();
    await screen.findByTestId('project-steps-list');
    await user.click(screen.getByTestId('step-link-remove-l-1'));
    const dialog = await screen.findByTestId('remove-link-dialog');
    expect(within(dialog).getByRole('heading', { name: 'Remove the link Brief folder?' })).toBeInTheDocument();
    expect(await allAxeViolations(dialog)).toEqual([]);
    await user.click(within(dialog).getByTestId('remove-link-confirm'));
    await waitFor(() => expect(http.send).toHaveBeenCalledWith('DELETE', '/projects/p-1/step-links/l-1'));
    expect(await screen.findByTestId('steps-resources-status')).toHaveTextContent('Link Brief folder removed.');
  });

  it('Move a removed-step file to a live step, with base; or take it off the step (null)', async () => {
    const user = userEvent.setup();
    http.send.mockResolvedValue(file('f-2', 'Old drawing', 'PDD-B'));
    renderCard();
    await screen.findByTestId('project-steps-list');
    await user.click(screen.getByTestId('step-file-move-f-2'));
    let dialog = await screen.findByTestId('move-file-dialog');
    // The removed step is not offered; the file starts at "No step".
    expect(within(dialog).getByTestId('move-file-step')).toHaveValue('__project__');
    expect(within(dialog).queryByRole('option', { name: /PS-3/ })).toBeNull();
    expect(await allAxeViolations(dialog)).toEqual([]);
    await user.selectOptions(within(dialog).getByTestId('move-file-step'), 'PDD-B');
    await user.click(within(dialog).getByTestId('move-file-submit'));
    await waitFor(() =>
      expect(http.send).toHaveBeenCalledWith('PATCH', '/projects/p-1/files/f-2', { step_id: 'PDD-B', base: { step_id: 'PS-3' } }),
    );
    await waitFor(() => expect(screen.queryByTestId('move-file-dialog')).toBeNull());
    await user.click(screen.getByTestId('step-file-move-f-1'));
    dialog = await screen.findByTestId('move-file-dialog');
    expect(within(dialog).getByTestId('move-file-step')).toHaveValue('PDD-B');
    await user.selectOptions(within(dialog).getByTestId('move-file-step'), '__project__');
    await user.click(within(dialog).getByTestId('move-file-submit'));
    await waitFor(() =>
      expect(http.send).toHaveBeenLastCalledWith('PATCH', '/projects/p-1/files/f-1', { step_id: null, base: { step_id: 'PDD-B' } }),
    );
  });

  it('the Files panel names each file\'s step (a removed step is said to be gone)', () => {
    renderWithProviders(<FilesPanel projectId="p-1" files={FILES} canWrite={false} stages={stagesFrom(STEPS)} />);
    expect(screen.getByTestId('file-step-f-1')).toHaveTextContent('Step PDD-B Feasibility Study');
    expect(screen.getByTestId('file-step-f-2')).toHaveTextContent('Step PS-3 (no longer on this project)');
    expect(screen.queryByTestId('file-step-f-3')).toBeNull();
  });
});

describe('Steps & resources card: remove a project-only step (R70-9)', () => {
  it('the confirmation states how many attachments move to the removed group', async () => {
    const user = userEvent.setup();
    const data = wsData({}, {
      files: [file('f-7', 'Sign-off form', 'PS-7')],
      step_links: [link('l-7', 'PS-7', 'https://x.example.com/', 'Sign-off page'), link('l-8', 'PS-7', 'https://y.example.com/', 'Minutes')],
    });
    renderCard(data);
    await screen.findByTestId('project-steps-count');
    await user.click(screen.getByTestId('project-step-remove-PS-7'));
    const dialog = await screen.findByTestId('project-step-remove-dialog');
    expect(within(dialog).getByTestId('project-step-remove-attachments')).toHaveTextContent(
      '1 file and 2 links on this step move to "From removed or earlier steps" on this page. Nothing is deleted.',
    );
    expect(await allAxeViolations(dialog)).toEqual([]);
  });

  it('the note copy', () => {
    expect(removeStepAttachmentNote(undefined)).toBe('No files or links are attached to this step.');
    expect(removeStepAttachmentNote({ files: [], links: [link('l', 'PS-1', 'https://a.b/', 't')] })).toBe(
      '1 link on this step moves to "From removed or earlier steps" on this page. Nothing is deleted.',
    );
  });
});

describe('Steps & resources card: axe and placement (R70-1)', () => {
  it('the editor card has 0 violations at every impact', async () => {
    const { container } = renderCard();
    await screen.findByTestId('project-steps-count');
    expect(await allAxeViolations(container)).toEqual([]);
  });

  it('on the page: directly under the header and notices, above Ask the agent and the two columns', async () => {
    const data = wsData();
    http.get.mockImplementation((path: string) => {
      if (path.endsWith('/workspace')) return Promise.resolve(data);
      if (path.endsWith('/steps')) return Promise.resolve(stepsRead());
      if (path === '/chambers') return Promise.resolve([]);
      return Promise.reject(new Error(`unexpected GET ${path}`));
    });
    renderWithProviders(
      <Routes>
        <Route path="*" element={<ProjectWorkspacePage />} />
      </Routes>,
    );
    const page = await screen.findByTestId('project-workspace');
    const card = within(page).getByTestId('steps-resources-card');
    const details = within(page).getByTestId('details-panel');
    const ask = within(page).getByRole('heading', { name: /Ask the agent/i });
    expect(card.compareDocumentPosition(ask) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(card.compareDocumentPosition(details) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    // The old bottom-of-column card is gone.
    expect(screen.queryByTestId('project-steps-section')).toBeNull();
    expect(screen.getAllByTestId('project-steps-list')).toHaveLength(1);
  });
});
