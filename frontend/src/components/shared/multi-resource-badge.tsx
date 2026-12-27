import * as React from 'react';
import { Users } from 'lucide-react';

import { MULTI_RESOURCE_COPY } from '@/lib/step-helpers';
import { cn } from '@/lib/utils';

/**
 * P68 (ADR 0077, R68-8 as ruled): marks a project with more than one resource
 * (a leader team of 2 or more, or a helper on a step with work left). Such a
 * project is scheduled first, like a VIP. Renders the served `multi_resource`
 * flag only; nothing here decides it.
 *
 * `countsTowardYear` is the served flag where the row has it: a queued P3 or a
 * not-scheduled P4 / Q project is not moved ahead (R68-8), so its tooltip does
 * not say "scheduled first".
 */
export function MultiResourceBadge({
  className,
  countsTowardYear,
  compact = false,
  description,
}: {
  className?: string;
  countsTowardYear?: boolean | null | undefined;
  /** Icon only (narrow rows); the name stays for screen readers. */
  compact?: boolean;
  /** P70 (ADR 0079, R70-5): a longer description in place of the short
   *  tooltip (the Workspace header passes the explanation sentence). */
  description?: string;
}): React.JSX.Element {
  const short = countsTowardYear === false ? MULTI_RESOURCE_COPY.notCountingTitle : MULTI_RESOURCE_COPY.title;
  const title =
    description === undefined ? short : countsTowardYear === false ? `${short} ${description}` : description;
  return (
    <span
      className={cn(
        'inline-flex shrink-0 items-center gap-1 rounded-sm bg-primary-subtle px-1.5 py-0.5 text-2xs font-semibold leading-none text-primary-subtle-fg',
        className,
      )}
      title={title}
      data-testid="multi-resource-badge"
    >
      <Users className="size-3 shrink-0" aria-hidden="true" />
      {compact ? <span className="sr-only">{MULTI_RESOURCE_COPY.label}</span> : MULTI_RESOURCE_COPY.label}
      <span className="sr-only">{`: ${title}`}</span>
    </span>
  );
}
