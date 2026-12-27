import { beforeEach, describe, expect, it, vi } from 'vitest';
import { screen, within } from '@testing-library/react';
import axe from 'axe-core';
import { Route, Routes } from 'react-router-dom';

import { renderWithProviders } from '@/test/render';
import { ROLE_MATRIX } from '@/test/roles';
import { ApiError } from '@/lib/api/client';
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

import type { FileRead, StepLinkRead, WorkspaceResponse } from '../api/types';
import { stage, workspaceFixture } from '../test-fixtures';
import ProjectWorkspacePage from '../ProjectWorkspacePage';

/**
 * P70-T04 (qa-inspector gate), R70-2 at PAGE level: Engineer and Executive
 * Viewer open the whole Project Workspace page (real ROLE_MATRIX permissions,
 * nothing mocked but the HTTP client). The card is shown read-only with its
 * helpers, files and links; there is no `GET /projects/{id}/steps` and no
 * `/chambers` call, no role="alert" anywhere on the page, no write control
 * in the card, and the card sits before the Ask the agent panel and the
 * Details panel (R70-1). The card-level tests (`steps-resources-card.p70` /
 * `.p67-69-gate`) render the card alone with `useHubs` mocked; this one
 * proves the page wiring.
 */

vi.setConfig({ testTimeout: 30_000 });

const FILES: FileRead[] = [
  {
    id: 'f-1', display_name: 'Concept sketch', category: 'Drawing', description: null, version: 1, size_bytes: 10,
    content_type: 'application/pdf', uploaded_by_name: null, created_at: '2026-12-20T09:00:00Z', step_id: 'PDD-B',
  },
  {
    id: 'f-2', display_name: 'Old drawing', category: 'Drawing', description: null, version: 1, size_bytes: 10,
    content_type: 'application/pdf', uploaded_by_name: null, created_at: '2026-12-20T09:00:00Z', step_id: 'PS-3',
  },
];
const LINKS: StepLinkRead[] = [
  { id: 'l-1', step_id: 'PDD-A', url: 'https://share.example.com/brief', title: 'Brief folder', created_by_name: null, created_at: '2026-12-21T09:00:00Z' },
];

function data(): WorkspaceResponse {
  const base = workspaceFixture();
  return {
    ...base,
    project: {
      ...base.project,
      id: 'p-1',
      step_helpers: [
        { step_id: 'PDD-B', step_name: 'Feasibility Study', engineer_id: 'eng-2', engineer_name: 'Ben Ortiz', amount: 2, unit: 'weeks', help_days: 10, added_week: 31 },
      ],
      multi_resource: true,
    },
    stages: [
      stage(0, { step_id: 'PDD-A', code: 'A', name: 'Marketing Brief', kind: 'design', sequence_order: 1 }),
      stage(1, { step_id: 'PDD-B', code: 'B', name: 'Feasibility Study', kind: 'design', sequence_order: 2 }),
    ],
    files: FILES,
    step_links: LINKS,
  };
}

const NO_REG_READ: RoleName[] = ['Engineer', 'Executive Viewer'];

beforeEach(() => {
  vi.clearAllMocks();
});

describe('P70 gate: Engineer / Executive Viewer on the full workspace page (R70-1, R70-2)', () => {
  it.each(NO_REG_READ)('%s: card read-only, no /steps or /chambers call, no alert, axe clean', async (role) => {
    expect(ROLE_MATRIX[role].project_registration?.read ?? false).toBe(false);
    const ws = data();
    http.get.mockImplementation((path: string) => {
      if (path.endsWith('/workspace')) return Promise.resolve(ws);
      if (path === '/hubs') return Promise.resolve([]);
      if (path.endsWith('/steps') || path === '/chambers') return Promise.reject(new ApiError(403, 'Forbidden', 'no'));
      return Promise.reject(new Error(`unexpected GET ${path}`));
    });
    renderWithProviders(
      <Routes>
        <Route path="*" element={<ProjectWorkspacePage />} />
      </Routes>,
      { session: { roles: [role], permissions: ROLE_MATRIX[role] } },
    );
    const page = await screen.findByTestId('project-workspace');
    const card = within(page).getByTestId('steps-resources-card');
    await new Promise((r) => setTimeout(r, 100));

    const paths = http.get.mock.calls.map((c) => String(c[0]));
    expect(paths.filter((p) => p.endsWith('/steps'))).toEqual([]);
    expect(paths).not.toContain('/chambers');
    expect(screen.queryAllByRole('alert')).toEqual([]);

    expect(within(card).getByTestId('steps-resources-read-only')).toBeInTheDocument();
    expect(within(card).getByTestId('step-helpers-PDD-B')).toHaveTextContent('Ben Ortiz · 2 wk');
    expect(within(card).getByTestId('step-file-f-1')).toBeInTheDocument();
    expect(within(card).getByTestId('steps-resources-removed')).toHaveTextContent('Old drawing');
    const anchor = within(within(card).getByTestId('step-link-l-1')).getByRole('link');
    expect(anchor).toHaveAttribute('target', '_blank');
    expect(anchor).toHaveAttribute('rel', 'noopener noreferrer');
    expect(
      within(card).queryByRole('button', { name: /Add helper|Edit helpers|Attach file|Add link|Move|Remove|Add step/ }),
    ).toBeNull();

    // R70-1: before Ask the agent and the two-column body.
    const ask = within(page).getByRole('heading', { name: /Ask the agent/i });
    const details = within(page).getByTestId('details-panel');
    expect(card.compareDocumentPosition(ask) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(card.compareDocumentPosition(details) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    // `heading-order` is off here only: on the PAGE every panel's CardTitle is an
    // <h3> under the header's <h1> (Ask the agent, Details, Progress, Files all
    // did this before P70; pre-existing, moderate). The card alone is checked at
    // every impact with it on in `steps-resources-card.p70.test.tsx`.
    const result = await axe.run(card, {
      rules: { 'color-contrast': { enabled: false }, region: { enabled: false }, 'heading-order': { enabled: false } },
      resultTypes: ['violations'],
    });
    expect(result.violations.map((v) => `${v.id} (${v.impact ?? '?'})`)).toEqual([]);
  });
});
