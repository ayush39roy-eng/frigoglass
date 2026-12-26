import * as React from 'react';
import { useQueryClient } from '@tanstack/react-query';

import type { EditConflict } from '@/lib/api/edit-conflict';
import { useHubs } from '@/lib/api/reference';
import { helperAmountText } from '@/lib/step-helpers';

/**
 * P47-T03 (ADR 0059 C2): the conflict dialog's readable form of a project's
 * hub and leader ids, looked up in lists the app already holds (the served
 * hubs, any cached `['engineers', …]` list). Display only; an id that is not
 * found is shown as served.
 */
export function useProjectConflictFormat(): (conflict: EditConflict, value: unknown) => string | null {
  const queryClient = useQueryClient();
  const hubs = useHubs().data;
  return React.useCallback(
    (conflict: EditConflict, value: unknown) => {
      const engineerName = (id: string): string | null => {
        for (const [, data] of queryClient.getQueriesData<unknown>({ queryKey: ['engineers'] })) {
          if (!Array.isArray(data)) continue;
          const hit = (data as { id?: unknown; name?: unknown }[]).find((e) => e.id === id);
          if (hit && typeof hit.name === 'string') return hit.name;
        }
        return null;
      };
      // P66 (ADR 0075): the leader team, main leader first; an unknown id as served.
      if (conflict.field === 'leader_engineer_ids' && Array.isArray(value)) {
        if (value.length === 0) return 'No leader';
        return value
          .map((id, i) => {
            const name = typeof id === 'string' ? (engineerName(id) ?? id) : String(id);
            return i === 0 && value.length > 1 ? `${name} (main)` : name;
          })
          .join(', ');
      }
      // P68 (ADR 0077): the helper list `{step_id, engineer_id, amount, unit}`.
      if (conflict.field === 'step_helpers' && Array.isArray(value)) {
        if (value.length === 0) return 'No helpers';
        return value
          .map((h: unknown) => {
            if (!h || typeof h !== 'object') return String(h);
            const o = h as { step_id?: unknown; engineer_id?: unknown; amount?: unknown; unit?: unknown };
            const name = typeof o.engineer_id === 'string' ? (engineerName(o.engineer_id) ?? o.engineer_id) : '?';
            const amount = typeof o.amount === 'number' && (o.unit === 'weeks' || o.unit === 'days')
              ? helperAmountText({ amount: o.amount, unit: o.unit })
              : '';
            return `${String(o.step_id ?? '?')}: ${name}${amount ? `, ${amount}` : ''}`;
          })
          .join('; ');
      }
      if (typeof value !== 'string') return null;
      if (conflict.field === 'hub_id') return hubs?.find((h) => h.id === value)?.name ?? null;
      if (conflict.field === 'leader_engineer_id') return engineerName(value);
      return null;
    },
    [queryClient, hubs],
  );
}
