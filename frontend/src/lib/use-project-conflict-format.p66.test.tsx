import { describe, expect, it, vi } from 'vitest';
import { renderHook } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import * as React from 'react';

import type { EditConflict } from '@/lib/api/edit-conflict';
import { conflictFieldLabel } from '@/components/shared/edit-conflict-meta';

vi.mock('@/lib/api/reference', () => ({ useHubs: () => ({ data: [] }) }));

import { useProjectConflictFormat } from './use-project-conflict-format';

/* P66-T04 (ADR 0075): a conflict on the leader team names the engineers, main first. */

function conflict(field: string): EditConflict {
  return { field, your_value: null, current_value: null, changed_by: null, changed_at: null } as EditConflict;
}

describe('project conflict format — leader team', () => {
  it('names the team from the cached engineer lists; an unknown id is shown as served; [] is "No leader"', () => {
    const client = new QueryClient();
    client.setQueryData(['engineers', 'hub-1'], [
      { id: 'eng-a', name: 'Anna' },
      { id: 'eng-b', name: 'Ben' },
    ]);
    const wrapper = ({ children }: { children: React.ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
    const { result } = renderHook(() => useProjectConflictFormat(), { wrapper });
    const fmt = result.current;
    expect(fmt(conflict('leader_engineer_ids'), ['eng-b', 'eng-a', 'eng-zz'])).toBe('Ben (main), Anna, eng-zz');
    expect(fmt(conflict('leader_engineer_ids'), ['eng-a'])).toBe('Anna');
    expect(fmt(conflict('leader_engineer_ids'), [])).toBe('No leader');
    expect(fmt(conflict('leader_engineer_id'), 'eng-b')).toBe('Ben');
    expect(conflictFieldLabel('leader_engineer_ids')).toBe('Leaders');
  });
});
