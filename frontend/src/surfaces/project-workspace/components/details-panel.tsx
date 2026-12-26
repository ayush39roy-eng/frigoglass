import * as React from 'react';
import { Pencil } from 'lucide-react';
import { useMutation, useQueryClient } from '@tanstack/react-query';

import { CHARTER_FIELDS, CHARTER_NOT_SET } from '@/components/shared/charter-fields-meta';
import { ProjectStatusBadge } from '@/components/shared/project-status-badge';
import { usePriorityMoveHost } from '@/components/shared/priority-move/priority-move-context';
import { applyFormPriorityMove } from '@/components/shared/priority-move/form-priority-move';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { CONFLICT_COPY, sendEditWithBase } from '@/lib/api/edit-conflict';
import { useHubs } from '@/lib/api/reference';
import { formatCurrency, formatDecimal, formatPlanWeek } from '@/lib/format';
import { NOT_APPLICABLE_LABEL, rowPriorityNotApplicable } from '@/lib/priority-applicability';
import { queryKeys } from '@/lib/query-keys';
import { invalidateProjectWriteReaders, invalidateScoreReaders } from '@/lib/score-readers';
import { leaderTeamText } from '@/lib/leader-team';
import { helperText, STEP_HELPER_COPY, withServedEditFields } from '@/lib/step-helpers';
import { scoringTagsText } from '@/lib/scoring-tags';
import { useEditConflict } from '@/lib/use-edit-conflict';
import { useProjectConflictFormat } from '@/lib/use-project-conflict-format';
import { useEditSession } from '@/stores/edit-session';
import { PROJECT_TYPE_LABELS } from '@/types/enums';
import { updateProject } from '@/surfaces/registration/api/registration-api';
import type { ProjectCreateRequest } from '@/surfaces/registration/api/types';
import { FormSubmitError } from '@/surfaces/registration/components/form-submit-error';
import { ProjectForm } from '@/surfaces/registration/components/project-form';
import { GlobalRankMarker } from '@/components/shared/global-rank-marker';
import { hubRankScope, rankFactsOf, rankTooltip } from '@/lib/hub-rank';
import { identityChanges } from '@/surfaces/projects/lib/identity-patch';

import type { WorkspaceResponse } from '../api/types';
import { RESTRICTED } from '../lib/people';
import { ScoringSection } from './scoring-section';

/**
 * Details (docs/PROJECT_AND_STACK.md §2): every Project Registration field,
 * including the P9 planning fields, editable in place through the SAME form
 * Registration uses (`ProjectForm variant="inline"` — one schema, one submit
 * path, one PATCH /projects/{id}). Financial fields are shown to roles that can
 * read them and never logged or put in a URL. The scoring dimensions follow.
 */
export function DetailsPanel({
  data,
  canEditDetails,
  canEditScores,
  financialsVisible,
}: {
  data: WorkspaceResponse;
  canEditDetails: boolean;
  canEditScores: boolean;
  /** `project_registration.read`. Without it the server nulls customer, TCOGS,
   *  selling price and gross margin — shown as "Restricted", not "—". */
  financialsVisible: boolean;
}): React.JSX.Element {
  const p = data.project;
  const money = (v: string): string => (financialsVisible ? v : RESTRICTED);
  const [editing, setEditing] = React.useState(false);
  /** P47 (ADR 0059): the project as it was when "Edit details" was pressed:
   *  the form starts from it, so it is each changed field's `base`. */
  const [opened, setOpened] = React.useState<typeof p | null>(null);
  const conflict = useEditConflict(useProjectConflictFormat());
  useEditSession(editing);
  const queryClient = useQueryClient();
  const hubsQuery = useHubs();
  const moveHost = usePriorityMoveHost();
  const update = useMutation({
    // P14 (ADR 0026): a changed priority is previewed and confirmed first; the
    // rest of the form is then PATCHed without it.
    mutationFn: async (body: ProjectCreateRequest) => {
      const rest = await applyFormPriorityMove(
        moveHost,
        { projectId: p.id, projectName: p.name, priority: p.priority, status: p.status },
        body,
      );
      const startedFrom = opened ?? p;
      // Only the changed fields, each with the value it started from: a field
      // left as is never overwrites someone else's newer value.
      const changes = identityChanges(rest, startedFrom, false);
      if (Object.keys(changes).length === 0) return null;
      const sent = await sendEditWithBase({
        body: changes,
        // P66 / P68: `base` of a changed team / helper list is the served list.
        original: withServedEditFields(startedFrom),
        send: (withBase) => updateProject(p.id, withBase),
        ask: conflict.ask,
        onUseTheirs: () => queryClient.invalidateQueries({ queryKey: queryKeys.projectWorkspace(p.id) }),
      });
      if (sent.outcome === 'dismissed') throw new FormSubmitError(CONFLICT_COPY.dismissed);
      return sent.outcome === 'saved' ? sent.data : null;
    },
    onSuccess: (result) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.projectWorkspace(p.id) });
      // The register (Dashboard keys), Gantt, boards and Matrix show the saved
      // status / leader too, not only `projects`.
      invalidateProjectWriteReaders(queryClient, result?.project ?? {});
      // P27 (ADR 0038): the form always sends `scoring_tags`; a newly set tag
      // pre-fills its dimension with 5 server-side (the PATCH carries no score).
      invalidateScoreReaders(queryClient);
      // P11 (ADR 0015): a priority change in this form schedules by itself; the
      // page's priority-move flow shows the progress and what moved.
      if (result?.recalc && moveHost) {
        moveHost.followPatch(
          { projectId: p.id, projectName: result.project.name, priority: p.priority, status: result.project.status },
          result.recalc,
          p.priority,
          result.project.priority,
        );
      }
    },
  });

  return (
    <Card data-testid="details-panel">
      <CardHeader>
        <CardTitle>Details</CardTitle>
        {canEditDetails && !editing ? (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => {
              setOpened(p);
              setEditing(true);
            }}
          >
            <Pencil />
            Edit details
          </Button>
        ) : null}
      </CardHeader>
      <CardContent className="space-y-5">
        {conflict.dialog}
        {editing ? (
          <ProjectForm
            variant="inline"
            mode="edit"
            project={p}
            hubs={hubsQuery.data ?? []}
            onOpenChange={(open) => setEditing(open)}
            onSubmit={(body) => update.mutateAsync(body)}
          />
        ) : (
          // P9-R03 (qa Q-F2): a <dl> may only contain dt/dd groups (or a div wrapping
          // exactly one dt + dd). The "Financial" sub-heading therefore sits BETWEEN
          // two lists as a real heading, not inside the <dl> as a div > span.
          <div className="space-y-2 text-xs" data-testid="details-read">
            <dl className="grid grid-cols-2 gap-x-4 gap-y-2 sm:grid-cols-3" aria-label="Project details">
              <Field label="Status" value={<ProjectStatusBadge status={p.status} />} />
              <Field label="Hub" value={p.hub} />
              <Field label="Workflow" value={p.workflow_id} />
              <Field label="Category" value={p.category ?? '—'} />
              <Field label="Type" value={p.type ? PROJECT_TYPE_LABELS[p.type] : '—'} />
              <Field label="Project nature" value={scoringTagsText(p.scoring_tags)} />
              {/* P66 (ADR 0075): the leader team, read-only; edited in the project's Edit form. */}
              <Field
                label="Leaders"
                value={
                  <span data-testid="details-leaders">
                    {leaderTeamText(p.leaders) ??
                      (p.leader_engineer_id === null ? 'No leader' : (p.leader_engineer_name ?? 'Name unavailable'))}
                  </span>
                }
              />
              {/* P68 (ADR 0077): the step helpers, read-only; edited in the project's Edit form. */}
              <Field
                label={STEP_HELPER_COPY.legend}
                wide
                value={
                  <span data-testid="details-step-helpers">
                    {(p.step_helpers ?? []).length === 0
                      ? 'None'
                      : (p.step_helpers ?? []).map((h) => `${h.step_name}: ${helperText(h)}`).join(' · ')}
                  </span>
                }
              />
              <Field label="Priority" value={rowPriorityNotApplicable(p) ? NOT_APPLICABLE_LABEL : (p.priority ?? '—')} />
              {/* P60 (ADR 0068) + P67 (ADR 0076): the served continuous hub number; the overall
                  number on hover and the globe marker (no hub filter here). */}
              <Field
                label="Rank"
                value={
                  p.priority !== null && typeof p.hub_overall_rank === 'number' && !rowPriorityNotApplicable(p) ? (
                    <span
                      className="inline-flex items-center gap-1 tabular-nums"
                      data-numeric=""
                      data-testid="details-hub-rank"
                      title={rankTooltip(rankFactsOf(p, p.priority, p.hub), false) ?? undefined}
                    >
                      #{p.hub_overall_rank} in {hubRankScope(p.hub, p.priority)}
                      <GlobalRankMarker rank={p.overall_rank} hidden={false} />
                    </span>
                  ) : (
                    '—'
                  )
                }
              />
              <Field label="Actual start week" value={p.actual_start_week === null ? '—' : formatPlanWeek(p.actual_start_week)} />
              <Field label="Delay (weeks)" value={String(p.delay_weeks)} />
              <Field label="Expected completion (week)" value={p.target_end_week === null ? 'Process-derived' : formatPlanWeek(p.target_end_week)} />
              <Field label="Certification testing" value={p.certification_testing_required ? 'Required' : 'Not required — lab steps skipped'} />
              {/* P30 (ADR 0041): the client's effort figures drive the step split. */}
              <Field label="Design effort (client)" value={weeksOrDash(p.design_effort_weeks, 'Lead-time table')} />
              <Field label="Lab effort (client)" value={weeksOrDash(p.lab_effort_weeks, 'Lead-time table')} />
              <Field label="Registration year" value={p.reg_year === null ? '—' : String(p.reg_year)} />
              <Field label="Carried over" value={p.carry_over ? 'Yes' : 'No'} />
              <Field label="External code" value={p.external_code ?? '—'} />
              {p.comments ? <Field label="Comments" value={p.comments} wide /> : null}
            </dl>
            {/* P24-T02 (ADR 0035): served read-only; not part of the edit form. */}
            <h3 id="details-charter-heading" className="label-caps mt-1 border-t border-border pt-2 text-text-muted">
              From the client workbook
            </h3>
            <dl
              className="grid grid-cols-2 gap-x-4 gap-y-2 sm:grid-cols-3"
              aria-labelledby="details-charter-heading"
              data-testid="details-charter"
            >
              {CHARTER_FIELDS.map(({ key, label }) => (
                <Field key={key} label={label} value={p[key] || CHARTER_NOT_SET} />
              ))}
              {/* P30 (API_CONTRACT_P30 §2): display-only workbook figures, served verbatim. */}
              <Field label="Safety lab weeks" value={weeksOrDash(p.safety_lab_weeks)} />
              <Field label="Actual design weeks" value={weeksOrDash(p.actual_design_weeks)} />
              <Field label="Actual testing weeks" value={weeksOrDash(p.actual_testing_weeks)} />
              <Field label="Safety cert. required" value={p.safety_certification_required ? 'Yes' : 'No'} />
              <Field label="Capacity flag" value={p.capacity_flag ? 'Yes' : 'No'} />
            </dl>
            <h3 id="details-financial-heading" className="label-caps mt-1 border-t border-border pt-2 text-text-muted">
              Financial — commercially sensitive
            </h3>
            <dl className="grid grid-cols-2 gap-x-4 gap-y-2 sm:grid-cols-3" aria-labelledby="details-financial-heading">
              <Field label="Customer" value={money(p.customer_name ?? '—')} />
              <Field label="TCOGS" value={money(p.tcogs_eur === null ? '—' : formatCurrency(p.tcogs_eur, 'EUR'))} />
              <Field label="Selling price" value={money(p.selling_price_eur === null ? '—' : formatCurrency(p.selling_price_eur, 'EUR'))} />
              <Field label="Gross margin" value={money(p.gross_margin_pct === null ? '—' : `${formatDecimal(p.gross_margin_pct)}%`)} />
              <Field label="CAPEX (kEUR)" value={p.capex_keur === null ? '—' : formatDecimal(p.capex_keur)} />
              <Field label="RM savings (kEUR)" value={p.rm_savings_keur === null ? '—' : formatDecimal(p.rm_savings_keur)} />
            </dl>
          </div>
        )}
        <ScoringSection
          key={JSON.stringify(data.priority_score)}
          projectId={p.id}
          score={data.priority_score}
          canWrite={canEditScores}
          tagDimensionKeys={p.tag_dimension_keys}
        />
      </CardContent>
    </Card>
  );
}

/** A served week figure (≤ 2 dp) or a dash / fallback text when null. */
function weeksOrDash(value: number | null, empty = '—'): string {
  return value === null ? empty : `${formatDecimal(value)} wk`;
}

function Field({ label, value, wide }: { label: string; value: React.ReactNode; wide?: boolean }): React.JSX.Element {
  return (
    <div className={wide ? 'col-span-full' : undefined}>
      <dt className="text-2xs text-text-subtle">{label}</dt>
      <dd className="text-text">{value}</dd>
    </div>
  );
}
