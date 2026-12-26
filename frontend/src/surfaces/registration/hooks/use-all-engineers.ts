import { useQuery } from '@tanstack/react-query';

import { ApiError } from '@/lib/api/client';
import { queryKeys } from '@/lib/query-keys';

import { fetchEngineerOptions } from '../api/engineers-api';

function retryUnlessAuth(failureCount: number, error: Error): boolean {
  if (error instanceof ApiError && (error.isForbidden || error.isUnauthorized)) return false;
  return failureCount < 1;
}

/** P68 (ADR 0077, R68-2): every active engineer the caller may see (any hub:
 *  a helper may come from another hub). `GET /engineers` without `hub_id`;
 *  the server scopes the list. Same key as "no hub" elsewhere. */
export function useAllActiveEngineers(enabled = true) {
  return useQuery({
    queryKey: queryKeys.engineers(),
    queryFn: ({ signal }) => fetchEngineerOptions(undefined, { signal }),
    enabled,
    retry: retryUnlessAuth,
    staleTime: 60_000,
  });
}
