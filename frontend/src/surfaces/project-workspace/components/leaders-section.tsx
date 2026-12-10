import * as React from 'react';
import { Pencil, Plus, Trash2, UsersRound } from 'lucide-react';
import { useQueryClient } from '@tanstack/react-query';
import { useLocation } from 'react-router-dom';

import { WeekText } from '@/components/shared/week-text';
import { WeekYearInput } from '@/components/shared/week-year-input';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Checkbox } from '@/components/ui/checkbox';
import { useIsSuperAdmin } from '@/lib/auth/super-admin';
import { ApiError } from '@/lib/api/client';
import { editConflicts } from '@/lib/api/edit-conflict';
import { LEADERS_COPY, leaderConflictValue, versionFrom } from '../lib/leaders-copy';
import { apiErrorMessage } from '@/lib/api/error-messages';
import {
  fetchProjectLeaders,
  putProjectLeaders,
  useProjectLeaders,
  type ProjectLeaderRow,
  type ProjectLeadersResponse,
} from '@/lib/api/project-leaders';
import {
  addLeaderRow,
  blankLeaderRow,
  draftFromServed,
  MAX_LEADER_ROWS,
  removeLeaderRow,
  toWriteRows,
  validateLeaderRows,
  type LeaderDraftRow,
  type LeaderRowError,
  type LeaderRowField,
} from '@/lib/leader-schedule';
import { useCurrentWeek } from '@/lib/plan-clock';
import { queryKeys } from '@/lib/query-keys';
import { invalidateProjectWriteReaders } from '@/lib/score-readers';
import { useEditConflict } from '@/lib/use-edit-conflict';
import { cn } from '@/lib/utils';
import { useEditSession } from '@/stores/edit-session';
import { useEngineerOptions } from '@/surfaces/registration/hooks/use-registration';
import { InactiveTag } from '@/surfaces/planning/components/inactive-tag';

/**
 * P65 (ADR 0074, R65-1…R65-3, R65-7): the project's leader schedule. Leaders
 * hand over by week range; a Super Admin edits the whole list and saves it in
 * one `PUT /projects/{id}/leaders` (with `base_version`, ADR 0059); every
 * other role reads it. The server validates (422 `LEADER_*`), sets the current
 * leader and marks the plan stale; nothing here schedules or derives (I9).
 */
export function LeadersSection({
  projectId,
  hubId,
  currentLeaderId,
  currentLeaderName,
}: {
  projectId: string;
  hubId: string;
  /** The project's served `leader_engineer_id` (the single leader). */
  currentLeaderId: string | null;
  currentLeaderName: string | null;
}): React.JSX.Element {
  const isSuperAdmin = useIsSuperAdmin();
  const query = useProjectLeaders(projectId);
  const queryClient = useQueryClient();
  const currentWeek = useCurrentWeek();
  const location = useLocation();
  const sectionRef = React.useRef<HTMLDivElement | null>(null);
  const headingId = React.useId();
  const helpId = React.useId();

  const [editing, setEditing] = React.useState(false);
  const [draft, setDraft] = React.useState<LeaderDraftRow[]>([]);
  /** The served list the edit started from (its version is the `base_version`). */
  const [opened, setOpened] = React.useState<ProjectLeadersResponse | null>(null);
  const [showErrors, setShowErrors] = React.useState(false);
  const [saving, setSaving] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const [notice, setNotice] = React.useState<string | null>(null);
  useEditSession(editing);
  const conflict = useEditConflict(leaderConflictValue);

  React.useEffect(() => {
    if (location.hash === '#leaders') sectionRef.current?.scrollIntoView?.({ block: 'start' });
  }, [location.hash]);

  const data = query.data;
  const served = React.useMemo(() => data?.rows ?? [], [data]);
  const engineers = useEngineerOptions(editing ? hubId || undefined : undefined);

  /** Served names of engineers the hub's active list does not carry. */
  const servedNames = React.useMemo(() => {
    const m = new Map<string, { name: string; active: boolean }>();
    for (const r of served) m.set(r.engineer_id, { name: r.engineer_name, active: r.engineer_active });
    if (currentLeaderId && currentLeaderName && !m.has(currentLeaderId)) {
      m.set(currentLeaderId, { name: currentLeaderName, active: true });
    }
    return m;
  }, [served, currentLeaderId, currentLeaderName]);
  const inactiveIds = React.useMemo(
    () => new Set([...servedNames].filter(([, v]) => !v.active).map(([id]) => id)),
    [servedNames],
  );
  const validation = React.useMemo(() => validateLeaderRows(draft, inactiveIds), [draft, inactiveIds]);

  const startEdit = (rows: LeaderDraftRow[]) => {
    setOpened(data ?? null);
    setDraft(rows);
    setShowErrors(false);
    setError(null);
    setNotice(null);
    setEditing(true);
  };
  const cancel = () => {
    setEditing(false);
    setError(null);
  };

  const save = async () => {
    setShowErrors(true);
    setError(null);
    if (!validation.ok) {
      setError(validation.general[0] ?? LEADERS_COPY.fixErrors);
      return;
    }
    const rows = toWriteRows(draft);
    let baseVersion = opened?.version ?? data?.version ?? null;
    setSaving(true);
    try {
      for (;;) {
        try {
          const res = await putProjectLeaders(projectId, { base_version: baseVersion, rows });
          queryClient.setQueryData(queryKeys.projectLeaders(projectId), res);
          void queryClient.invalidateQueries({ queryKey: queryKeys.projectWorkspace(projectId) });
          // The current leader (R65-3) shows on the register, Gantt, boards and Matrix.
          invalidateProjectWriteReaders(queryClient, { leader_engineer_id: res.current_leader_engineer_id });
          void queryClient.invalidateQueries({ queryKey: queryKeys.planFreshness() });
          setEditing(false);
          setNotice(LEADERS_COPY.saved);
          return;
        } catch (err) {
          const conflicts = editConflicts(err);
          if (conflicts === null) throw err;
          // The 409 lists `leaders` (their rows) and `version` (the stored
          // version, used by "Keep mine"); the dialog shows the rows only.
          const shown = conflicts.filter((c) => c.field !== 'version' && c.field !== 'base_version');
          const choice = await conflict.ask(
            shown.length > 0
              ? shown
              : [
                  {
                    entity: 'project',
                    id: projectId,
                    label: '',
                    field: 'leaders',
                    your_value: null,
                    current_value: null,
                    changed_by: null,
                    changed_at: null,
                  },
                ],
          );
          if (choice === 'mine') {
            // A deliberate overwrite: resend against the version stored now.
            baseVersion = versionFrom(conflicts) ?? (await fetchProjectLeaders(projectId)).version;
            continue;
          }
          if (choice === 'theirs') {
            await queryClient.invalidateQueries({ queryKey: queryKeys.projectLeaders(projectId) });
            setEditing(false);
            setNotice(LEADERS_COPY.theirs);
            return;
          }
          setError(LEADERS_COPY.dismissed);
          return;
        }
      }
    } catch (err) {
      setError(err instanceof ApiError ? apiErrorMessage(err, LEADERS_COPY.saveFailed) : LEADERS_COPY.saveFailed);
    } finally {
      setSaving(false);
    }
  };

  const update = (index: number, patch: Partial<LeaderDraftRow>) =>
    setDraft((rows) => rows.map((r, i) => (i === index ? { ...r, ...patch } : r)));

  const engineerOptions = React.useMemo(() => {
    const list = (engineers.data ?? []).map((e) => ({ id: e.id, name: e.name, active: true }));
    const ids = new Set(list.map((e) => e.id));
    for (const [id, v] of servedNames) if (!ids.has(id)) list.push({ id, name: v.name, active: v.active });
    return list;
  }, [engineers.data, servedNames]);

  return (
    <Card
      ref={sectionRef}
      id="leaders"
      role="region"
      aria-labelledby={headingId}
      data-testid="leaders-section"
      className="scroll-mt-20"
    >
      {conflict.dialog}
      <CardHeader>
        <CardTitle id={headingId} className="flex items-center gap-2">
          <UsersRound className="size-4 text-text-muted" aria-hidden="true" />
          {LEADERS_COPY.title}
        </CardTitle>
        {isSuperAdmin && !editing && served.length > 0 ? (
          <Button type="button" variant="ghost" size="sm" onClick={() => startEdit(draftFromServed(served))}>
            <Pencil />
            {LEADERS_COPY.edit}
          </Button>
        ) : null}
      </CardHeader>
      <CardContent className="space-y-3 text-xs">
        <p id={helpId} className="text-2xs text-text-muted">
          {LEADERS_COPY.help}
        </p>
        {query.isPending ? (
          <p className="text-text-muted" aria-busy="true">
            Loading leaders…
          </p>
        ) : query.isError && !editing ? (
          <p className="text-text-muted" data-testid="leaders-load-failed">
            {LEADERS_COPY.loadFailed}
          </p>
        ) : editing ? (
          <LeadersEditor
            rows={draft}
            options={engineerOptions}
            loadingOptions={engineers.isPending && !!hubId}
            errors={showErrors ? validation.rows : {}}
            helpId={helpId}
            onChange={update}
            onAdd={() => setDraft((rows) => addLeaderRow(rows))}
            onRemove={(i) => setDraft((rows) => removeLeaderRow(rows, i))}
          />
        ) : served.length === 0 ? (
          <div className="flex flex-wrap items-center gap-3" data-testid="leaders-single">
            <span className="text-text">
              One leader: <span className="font-semibold">{currentLeaderId === null ? LEADERS_COPY.noLeader : (currentLeaderName ?? 'Name unavailable')}</span>
            </span>
            {isSuperAdmin ? (
              <Button
                type="button"
                variant="secondary"
                size="sm"
                onClick={() =>
                  startEdit([
                    blankLeaderRow({
                      engineer_id: currentLeaderId ?? '',
                      from_week: currentWeek,
                    }),
                  ])
                }
              >
                <Plus />
                {LEADERS_COPY.addSchedule}
              </Button>
            ) : null}
          </div>
        ) : (
          <LeadersReadTable rows={served} currentLeaderId={data?.current_leader_engineer_id ?? null} />
        )}
        {!isSuperAdmin && served.length > 0 ? <p className="text-2xs text-text-subtle">{LEADERS_COPY.readOnly}</p> : null}
        {editing ? (
          <div className="flex flex-wrap items-center gap-2 border-t border-border pt-3">
            <Button type="button" size="sm" onClick={() => void save()} disabled={saving} aria-busy={saving || undefined}>
              {LEADERS_COPY.save}
            </Button>
            <Button type="button" variant="ghost" size="sm" onClick={cancel} disabled={saving}>
              {LEADERS_COPY.cancel}
            </Button>
            {draft.length === 0 ? <span className="text-2xs text-text-muted">{LEADERS_COPY.emptyList}</span> : null}
          </div>
        ) : null}
        {error ? (
          <p role="alert" className="text-2xs font-semibold text-danger" data-testid="leaders-error">
            {error}
          </p>
        ) : null}
        <p role="status" className={cn(notice ? 'w-fit rounded bg-success-subtle px-2 py-1 text-2xs font-semibold text-success-subtle-fg' : 'sr-only')} data-testid="leaders-notice">
          {notice ?? ''}
        </p>
      </CardContent>
    </Card>
  );
}

function LeadersReadTable({
  rows,
  currentLeaderId,
}: {
  rows: readonly ProjectLeaderRow[];
  currentLeaderId: string | null;
}): React.JSX.Element {
  return (
    <table className="w-full text-left text-xs" data-testid="leaders-read">
      <caption className="sr-only">Leader schedule</caption>
      <thead>
        <tr className="border-b border-border text-2xs text-text-subtle">
          <th scope="col" className="py-1 pr-2 font-medium">Leader</th>
          <th scope="col" className="py-1 pr-2 font-medium">From week</th>
          <th scope="col" className="py-1 pr-2 font-medium">To week</th>
          <th scope="col" className="py-1 text-right font-medium">% of time</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((r, i) => (
          <tr key={`${r.engineer_id}-${String(r.from_week)}-${String(i)}`} className="border-b border-border/60 last:border-0">
            <td className="py-1.5 pr-2">
              <span className="inline-flex flex-wrap items-center gap-1.5">
                <span className="font-medium text-text">{r.engineer_name}</span>
                {r.engineer_active ? null : <InactiveTag />}
                {r.engineer_id === currentLeaderId ? (
                  <span className="rounded-pill bg-primary-subtle px-1.5 text-2xs font-semibold text-primary-subtle-fg">Current</span>
                ) : null}
              </span>
            </td>
            <td className="py-1.5 pr-2 tabular-nums">
              <WeekText week={r.from_week} />
            </td>
            <td className="py-1.5 pr-2 tabular-nums">{r.to_week === null ? LEADERS_COPY.open : <WeekText week={r.to_week} />}</td>
            <td className="py-1.5 text-right tabular-nums" data-numeric="">
              {r.time_pct}%
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

const FIELD =
  'h-8 rounded border border-border-strong bg-surface px-2 text-xs text-text focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-50 aria-[invalid=true]:border-danger';

function LeadersEditor({
  rows,
  options,
  loadingOptions,
  errors,
  helpId,
  onChange,
  onAdd,
  onRemove,
}: {
  rows: readonly LeaderDraftRow[];
  options: readonly { id: string; name: string; active: boolean }[];
  loadingOptions: boolean;
  errors: Record<number, LeaderRowError[]>;
  helpId: string;
  onChange: (index: number, patch: Partial<LeaderDraftRow>) => void;
  onAdd: () => void;
  onRemove: (index: number) => void;
}): React.JSX.Element {
  const baseId = React.useId();
  return (
    <div className="space-y-2">
      <div className="overflow-x-auto">
        <table className="w-full min-w-[36rem] text-left text-xs" data-testid="leaders-edit" aria-describedby={helpId}>
          <caption className="sr-only">Leader schedule (editing)</caption>
          <thead>
            <tr className="border-b border-border text-2xs text-text-subtle">
              <th scope="col" className="py-1 pr-2 font-medium">Leader</th>
              <th scope="col" className="py-1 pr-2 font-medium">From week</th>
              <th scope="col" className="py-1 pr-2 font-medium">To week</th>
              <th scope="col" className="py-1 pr-2 font-medium">% of time</th>
              <th scope="col" className="py-1 font-medium">
                <span className="sr-only">Remove</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r, i) => {
              const n = i + 1;
              const id = `${baseId}-${r.key}`;
              const last = i === rows.length - 1;
              const errs = errors[i] ?? [];
              const errOf = (f: LeaderRowField) => errs.filter((e) => e.field === f);
              const errId = (f: LeaderRowField) => `${id}-${f}-error`;
              const invalid = (f: LeaderRowField) => errOf(f).length > 0;
              return (
                <tr key={r.key} className="border-b border-border/60 align-top last:border-0" data-testid="leaders-edit-row">
                  <td className="py-1.5 pr-2">
                    <label htmlFor={`${id}-leader`} className="sr-only">
                      Leader {n}
                    </label>
                    <select
                      id={`${id}-leader`}
                      className={cn(FIELD, 'w-full min-w-[10rem]')}
                      value={r.engineer_id}
                      aria-invalid={invalid('engineer_id') || undefined}
                      aria-describedby={invalid('engineer_id') ? errId('engineer_id') : undefined}
                      aria-busy={loadingOptions || undefined}
                      onChange={(e) => onChange(i, { engineer_id: e.currentTarget.value })}
                    >
                      <option value="">Choose a leader</option>
                      {options.map((o) => (
                        <option key={o.id} value={o.id}>
                          {o.active ? o.name : `${o.name} (inactive)`}
                        </option>
                      ))}
                    </select>
                    <RowErrors id={errId('engineer_id')} errors={errOf('engineer_id')} />
                  </td>
                  <td className="py-1.5 pr-2">
                    <WeekYearInput
                      id={`${id}-from`}
                      label="From week"
                      aria={`From week, leader ${String(n)}`}
                      value={r.from_week}
                      invalid={invalid('from_week')}
                      onChange={(w) => onChange(i, { from_week: w })}
                      className="[&>label]:sr-only"
                    />
                    <RowErrors id={errId('from_week')} errors={errOf('from_week')} />
                  </td>
                  <td className="py-1.5 pr-2">
                    {r.open ? (
                      <span className="flex h-8 items-center font-medium text-text" data-testid="leader-open">
                        {LEADERS_COPY.open}
                      </span>
                    ) : (
                      <WeekYearInput
                        id={`${id}-to`}
                        label="To week"
                        aria={`To week, leader ${String(n)}`}
                        value={r.to_week}
                        invalid={invalid('to_week')}
                        onChange={(w) => onChange(i, { to_week: w })}
                        className="[&>label]:sr-only"
                      />
                    )}
                    {last || r.open ? (
                      <span className="mt-1 flex items-center gap-1.5">
                        <Checkbox
                          id={`${id}-open`}
                          checked={r.open}
                          disabled={!last && !r.open}
                          onCheckedChange={(v) => onChange(i, { open: v === true })}
                          aria-describedby={r.open && invalid('to_week') ? errId('to_week') : undefined}
                        />
                        <label htmlFor={`${id}-open`} className="text-2xs text-text-muted">
                          Open-ended
                        </label>
                      </span>
                    ) : null}
                    <RowErrors id={errId('to_week')} errors={errOf('to_week')} />
                  </td>
                  <td className="py-1.5 pr-2">
                    <label htmlFor={`${id}-pct`} className="sr-only">
                      % of time, leader {n}
                    </label>
                    <span className="flex items-center gap-1">
                      <input
                        id={`${id}-pct`}
                        type="number"
                        min={1}
                        max={100}
                        step={1}
                        inputMode="numeric"
                        className={cn(FIELD, 'w-16 text-right tabular-nums')}
                        value={r.time_pct === null || Number.isNaN(r.time_pct) ? '' : String(r.time_pct)}
                        aria-invalid={invalid('time_pct') || undefined}
                        aria-describedby={invalid('time_pct') ? errId('time_pct') : undefined}
                        onChange={(e) => {
                          const raw = e.currentTarget.value.trim();
                          onChange(i, { time_pct: raw === '' ? null : Number(raw) });
                        }}
                      />
                      <span className="text-2xs text-text-muted" aria-hidden="true">
                        %
                      </span>
                    </span>
                    <RowErrors id={errId('time_pct')} errors={errOf('time_pct')} />
                  </td>
                  <td className="py-1.5">
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon"
                      className="size-8"
                      aria-label={`Remove leader ${String(n)}`}
                      onClick={() => onRemove(i)}
                    >
                      <Trash2 aria-hidden="true" />
                    </Button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <Button type="button" variant="soft" size="sm" onClick={onAdd} disabled={rows.length >= MAX_LEADER_ROWS}>
        <Plus />
        {LEADERS_COPY.addRow}
      </Button>
      {rows.length >= MAX_LEADER_ROWS ? (
        <span className="ml-2 text-2xs text-text-muted">At most {MAX_LEADER_ROWS} leaders.</span>
      ) : null}
    </div>
  );
}

function RowErrors({ id, errors }: { id: string; errors: readonly LeaderRowError[] }): React.JSX.Element | null {
  if (errors.length === 0) return null;
  return (
    <span id={id} className="mt-0.5 block text-2xs font-semibold text-danger" data-testid="leader-row-error">
      {errors.map((e) => e.message).join(' ')}
    </span>
  );
}
