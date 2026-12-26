import * as React from 'react';
import { useForm, useWatch } from 'react-hook-form';
import { zodResolver } from '@hookform/resolvers/zod';

import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { MOVE_COPY } from '@/components/shared/priority-move/move-copy';
import { ResolvedWeekHint } from '@/components/shared/week-year-input';
import { PRIORITY_BAND_TITLE, priorityBandName } from '@/components/shared/priority-band-meta';
import { PriorityMoveNotAppliedError } from '@/components/shared/priority-move/form-priority-move';
import { usePriorityMoveHost, type PriorityMoveApi } from '@/components/shared/priority-move/priority-move-context';
import { ProvisionalLeaderBadge } from '@/components/shared/capacity-roster-markers';
import { ScoringTagsField } from '@/components/shared/scoring-tags';
import { canonicalScoringTags } from '@/lib/scoring-tags';
import { ApiError } from '@/lib/api/client';
import { apiErrorMessage } from '@/lib/api/error-messages';
import { LEADER_TEAM_COPY, isLeaderTeamError, sameLeaderIds, servedLeaderIds } from '@/lib/leader-team';
import { useProjectSteps } from '@/lib/api/project-steps';
import {
  STEP_HELPER_COPY,
  draftsFromServed,
  draftsToWrite,
  helperDraftsChanged,
  isStepHelperError,
  servedStepHelpers,
  type StepHelperDraft,
} from '@/lib/step-helpers';
import { useCategoriesForHub, type Hub } from '@/lib/api/reference';
import { useCategoryCatalogSnapshot } from '@/lib/category-catalog';
import { hubPickerLabel } from '@/lib/hub-labels';
import { formatDecimal, formatPlanWeek, formatWeekWithYear } from '@/lib/format';
import { useCurrentWeek, usePlanClock } from '@/lib/plan-clock';
import { isPriorityNotApplicable, NOT_APPLICABLE_LABEL, NOT_APPLICABLE_TOOLTIP } from '@/lib/priority-applicability';
import { cn } from '@/lib/utils';
import { usePermission } from '@/stores/session';
import {
  PROJECT_PRIORITIES,
  PROJECT_TYPES,
  PROJECT_TYPE_LABELS,
  type ProjectCategory,
  type ProjectPriority,
  type ProjectType,
  type ScoringTag,
} from '@/types/enums';

import { useEngineerOptions } from '../hooks/use-registration';
import { useAllActiveEngineers } from '../hooks/use-all-engineers';
import type { ProjectCreateRequest, ProjectRead } from '../api/types';
import { BandRankField } from './band-rank-field';
import { LeadersField } from './leaders-field';
import { StepHelpersField } from './step-helpers-field';
import { FormSubmitError } from './form-submit-error';
import {
  missingRequiredFields,
  requiredFieldErrorsFromApi,
  startWeekErrorFromApi,
  startWeekRequiredFor,
  type RequiredFieldErrors,
  type RequiredFieldKey,
} from './required-fields-hint';
import {
  parseOptionalNumber,
  projectFormSchema,
  type ProjectFormInput,
  type ProjectFormValues,
} from './project-form-schema';
import {
  EFFORT_FIELD_IDS,
  EFFORT_SPLIT_REJECTED_COPY,
  effortSplitField,
  type EffortField,
} from './effort-fields';

/**
 * Create / edit dialog for one project (`POST /projects` / `PATCH
 * /projects/{id}`). `react-hook-form` + `zod` (`frontend-builder` SKILL) for
 * the text/number fields; the hub / leader / category / type / priority
 * selects and the `carry_over` checkbox are local component state merged in
 * at submit — same pattern as the Matrix's `score-edit-dialog.tsx`.
 *
 * P56 (owner 2026-11-19): only Name and Hub are required (asterisks). The
 * former hard-gate fields (leader, category, type, TCOGS, selling price, gross
 * margin, priority) can be left empty; Priority and Category read "Unset — not
 * scheduled until set". `POST /projects` creates the project In Queue. A server
 * 422 naming any of those fields still lands on it (`required-fields-hint.ts`);
 * the server stays the authority. A legacy Draft still leaves Draft through
 * `hard-gate-panel.tsx`.
 */

const NONE = '__none__';

/** Control id per required field, to focus the first one missing. */
const REQUIRED_FIELD_IDS: Record<RequiredFieldKey, string> = {
  leader_engineer_id: 'reg-leader',
  category: 'reg-category',
  type: 'reg-type',
  tcogs_eur: 'reg-tcogs',
  selling_price_eur: 'reg-selling-price',
  gross_margin_pct: 'reg-gross-margin',
  priority: 'reg-priority',
};

/** `number | null | undefined` → the string a text-mode numeric input holds
 *  (RHF form values for numeric fields are strings here — see
 *  `project-form-schema.ts`'s module docstring for why). */
function numToStr(value: number | null | undefined): string | undefined {
  return value === null || value === undefined ? undefined : String(value);
}

export interface ProjectFormDialogProps {
  mode: 'create' | 'edit';
  /** Required (non-null) when `mode === 'edit'`. */
  project: ProjectRead | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  hubs: Hub[];
  onSubmit: (body: ProjectCreateRequest) => Promise<unknown>;
}

export function ProjectFormDialog({
  mode,
  project,
  open,
  onOpenChange,
  hubs,
  onSubmit,
}: ProjectFormDialogProps): React.JSX.Element {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl">
        {mode === 'edit' && project === null ? null : (
          <ProjectForm
            key={project?.id ?? 'new'}
            mode={mode}
            project={project}
            hubs={hubs}
            onOpenChange={onOpenChange}
            onSubmit={onSubmit}
          />
        )}
      </DialogContent>
    </Dialog>
  );
}

/** Empty, null and undefined are the same "unset"; CRLF and LF are the same. */
function normaliseText(value: unknown): string {
  if (value === undefined || value === null) return '';
  return String(value).replace(/\r\n/g, '\n');
}

/** ADR 0065 §3: the empty start week reads like Priority's "Unset". */
export const START_WEEK_PLACEHOLDER = 'Unset — scheduled by the scheduler';

/** P56: an empty Priority or Category saves, but the project is not scheduled until set. */
export const UNSET_NOT_SCHEDULED = 'Unset — not scheduled until set';

/**
 * The form body. `variant="dialog"` (default) renders inside `<ProjectFormDialog>`;
 * `variant="inline"` renders the same fields and validation in place — used by
 * the Project Workspace's Details panel (P9-T04b) so both surfaces share one
 * schema and one submit path. Radix Dialog title/description/footer only
 * render in the dialog variant.
 */
/** P29: visible text beside the provisional-leader badge (the badge's sr text says the same). */
const PROVISIONAL_LEADER_NOTE = 'Assigned by the data load, not by a person. Choose a leader to confirm one.';

export function ProjectForm({
  mode,
  project,
  hubs,
  onOpenChange,
  onSubmit,
  variant = 'dialog',
  onDirtyChange,
  prelude,
  registerSection,
  hubIdOverride,
  progressStatus = null,
  rankMoveHost,
}: {
  mode: 'create' | 'edit';
  project: ProjectRead | null;
  hubs: Hub[];
  onOpenChange: (open: boolean) => void;
  onSubmit: ProjectFormDialogProps['onSubmit'];
  /**
   * `sheet` (P22-T01): inside the Projects page's registration drawer — Radix
   * Dialog title/description like `dialog`, but a full-height column with a
   * scrolling body and a pinned footer.
   */
  variant?: 'dialog' | 'inline' | 'sheet';
  /** P22-T01: reports whether any field differs from the loaded values, so the
   *  drawer can guard Escape / Cancel / overlay clicks against losing edits. */
  onDirtyChange?: (dirty: boolean) => void;
  /** P22-T01: rendered at the top of the scrolling body (the drawer puts the
   *  project summary, and for a legacy Draft the leave-Draft hard gate, here). */
  prelude?: React.ReactNode;
  /**
   * Register popup (owner 2026-11-17): the register fields (status, hub,
   * leader, actual dates, design / lab time, lab testing, steps) rendered by
   * the caller after Identity. The form then hides its own Hub, Leader,
   * Actual start week, Certification testing and effort inputs (the caller
   * owns and saves them), and keeps every other field.
   */
  registerSection?: React.ReactNode;
  /** With `registerSection`: the hub picked there (category options follow it). */
  hubIdOverride?: string | undefined;
  /**
   * ADR 0065 §3: the progress status chosen for the project, when the caller
   * has one. The actual start week gets its required mark only for In
   * Progress, Blocked or Done; otherwise it is optional (the scheduler starts
   * the project at max(current week, start week)).
   */
  progressStatus?: string | null | undefined;
  /** P54 (ADR 0064 R3): the page's priority-move host for the rank input,
   *  when the form is rendered outside its context (the Projects drawer). */
  rankMoveHost?: PriorityMoveApi | null | undefined;
}): React.JSX.Element {
  const withRegister = registerSection !== undefined;
  // P53 (R53-1): weeks are absolute; name the served plan year's first week so
  // a typed number can be read ("53 = W1 '27"). No client bound (server 422).
  const clock = usePlanClock();
  const currentWeek = useCurrentWeek();
  const startWeekRequired = startWeekRequiredFor(progressStatus);
  const contextMoveHost = usePriorityMoveHost();
  const moveHost = rankMoveHost ?? contextMoveHost;
  const canMovePriority = usePermission('project_registration').write;
  // P57 (ADR 0067): a Commercialized / Cancelled project takes no priority. The
  // select is replaced by a disabled "Not applicable"; its state keeps the
  // stored value, so a save sends it back unchanged (never null, never moved).
  const priorityNotApplicable =
    project !== null && project !== undefined && isPriorityNotApplicable(project.status, project.priority_applicable);
  const planWeekHint =
    clock?.planYearStartWeek != null
      ? `Plan week, counted from the first plan year (${String(clock.planYearStartWeek)} = ${formatWeekWithYear(clock.planYearStartWeek)}). `
      : '';
  const radix = variant !== 'inline';
  const sheet = variant === 'sheet';
  const Header = radix ? DialogHeader : InlineHeader;
  const Title = radix ? DialogTitle : InlineTitle;
  const Description = radix ? DialogDescription : InlineDescription;
  const Footer = radix ? DialogFooter : InlineFooter;
  const [submitError, setSubmitError] = React.useState<string | null>(null);
  const [hubId, setHubId] = React.useState<string>(project?.hub_id ?? '');
  // P66 (ADR 0075): the leader team, ordered; the first is the main leader.
  const [initialLeaderIds] = React.useState<string[]>(() => (project ? servedLeaderIds(project) : []));
  const [leaderIds, setLeaderIds] = React.useState<string[]>(initialLeaderIds);
  const [category, setCategory] = React.useState<string>(project?.category ?? NONE);
  const [type, setType] = React.useState<string>(project?.type ?? NONE);
  const [priority, setPriority] = React.useState<string>(project?.priority ?? NONE);
  const [carryOver, setCarryOver] = React.useState<boolean>(project?.carry_over ?? false);
  // P9: lab steps are skipped when this is off (ADR 0007 §5). Default ON.
  const [certificationTesting, setCertificationTesting] = React.useState<boolean>(
    project?.certification_testing_required ?? true,
  );
  // P27 (ADR 0038): "project nature" tags, held in canonical order. Sent as the
  // FULL set on every save (PATCH replaces it); the server pre-fills a newly
  // set tag's dimension with 5 — nothing about the score is decided here.
  const initialTags = React.useMemo(() => canonicalScoringTags(project?.scoring_tags ?? []), [project?.scoring_tags]);
  const [scoringTags, setScoringTags] = React.useState<ScoringTag[]>(initialTags);
  // P68 (ADR 0077, R68-3): the step helpers, edited on an existing project only
  // (a new project has no steps yet). Sent as the FULL list when changed.
  const editingProject = mode === 'edit' && project !== null;
  const [initialHelpers] = React.useState(() => servedStepHelpers(project ?? {}));
  const [helperDrafts, setHelperDrafts] = React.useState<StepHelperDraft[]>(() => draftsFromServed(project?.step_helpers));
  const [helpersIncomplete, setHelpersIncomplete] = React.useState(false);
  const helpersChanged = editingProject && helperDraftsChanged(helperDrafts, initialHelpers);
  const stepsQuery = useProjectSteps(project?.id, editingProject);
  const designSteps = React.useMemo(
    () =>
      stepsQuery.data?.steps
        .filter((s) => s.kind === 'design')
        .sort((a, b) => a.sequence_order - b.sequence_order)
        .map((s) => ({ step_id: s.step_id, name: s.name })),
    [stepsQuery.data],
  );
  const allEngineersQuery = useAllActiveEngineers(editingProject);

  // P29: the served `leader_is_provisional` describes the SAVED leader only, so
  // the badge goes as soon as the team changes (the server clears it on save).
  const provisionalLeader =
    project?.leader_is_provisional === true &&
    project.leader_engineer_id !== null &&
    sameLeaderIds(leaderIds, [project.leader_engineer_id]);
  // P9: category options depend on the hub's workflow (contract §6). P33-T14:
  // the hub's served list wins; the served global list narrowed to the hub's
  // workflow is the fallback while it loads. Options show the served label.
  const effectiveHubId = withRegister && hubIdOverride !== undefined ? hubIdOverride : hubId;
  const selectedHub = React.useMemo(() => hubs.find((h) => h.id === effectiveHubId), [hubs, effectiveHubId]);
  const categories = useCategoriesForHub(selectedHub);
  // P66: the Leaders list follows the hub picked (the register section's in the drawer).
  const engineersQuery = useEngineerOptions(effectiveHubId || undefined);
  const categoryOptions = categories.options;
  const categoryCatalog = useCategoryCatalogSnapshot();
  // A category from another workflow cannot survive a hub change (the server
  // 422s CATEGORY_WORKFLOW_MISMATCH) — clear it, synchronously, in render.
  const [prevOptionsKey, setPrevOptionsKey] = React.useState(categoryOptions.join('|'));
  const optionsKey = categoryOptions.join('|');
  if (optionsKey !== prevOptionsKey) {
    setPrevOptionsKey(optionsKey);
    // An empty list (not loaded / failed) clears nothing.
    if (category !== NONE && categoryOptions.length > 0 && !categoryOptions.includes(category)) {
      setCategory(NONE);
    }
  }

  // Kept so the drawer's unsaved-changes check (P22-T01) compares against the
  // values the form opened with.
  const [initialValues] = React.useState<ProjectFormInput>(() => ({
    name: project?.name ?? '',
    external_code: project?.external_code ?? undefined,
    actual_start_week: numToStr(project?.actual_start_week),
    delay_weeks: numToStr(project?.delay_weeks ?? 0),
    reg_year: numToStr(project?.reg_year),
    comments: project?.comments ?? undefined,
    customer_name: project?.customer_name ?? undefined,
    tcogs_eur: numToStr(project?.tcogs_eur),
    selling_price_eur: numToStr(project?.selling_price_eur),
    gross_margin_pct: numToStr(project?.gross_margin_pct),
    capex_keur: numToStr(project?.capex_keur),
    rm_savings_keur: numToStr(project?.rm_savings_keur),
    target_end_week: numToStr(project?.target_end_week),
    design_effort_weeks: numToStr(project?.design_effort_weeks),
    lab_effort_weeks: numToStr(project?.lab_effort_weeks),
  }));

  const {
    register,
    handleSubmit,
    control,
    formState: { errors, isSubmitting },
  } = useForm<ProjectFormInput, unknown, ProjectFormValues>({
    resolver: zodResolver(projectFormSchema),
    defaultValues: initialValues,
    mode: 'onChange',
  });

  // P22-T01: is anything different from what the form opened with? Text fields
  // compare as strings with empty / unset treated alike (RHF's own `isDirty`
  // reports a fresh form as dirty in a real browser, because a field with no
  // default reads back as ''), and line endings normalised (a textarea turns
  // CRLF into LF). The selects and checkboxes live outside RHF.
  const watched = useWatch({ control });
  const textDirty = (Object.keys(initialValues) as (keyof ProjectFormInput)[]).some(
    (key) => normaliseText(watched[key]) !== normaliseText(initialValues[key]),
  );
  const dirty =
    textDirty ||
    hubId !== (project?.hub_id ?? '') ||
    !sameLeaderIds(leaderIds, initialLeaderIds) ||
    category !== (project?.category ?? NONE) ||
    type !== (project?.type ?? NONE) ||
    priority !== (project?.priority ?? NONE) ||
    carryOver !== (project?.carry_over ?? false) ||
    certificationTesting !== (project?.certification_testing_required ?? true) ||
    scoringTags.join('|') !== initialTags.join('|') ||
    helpersChanged;
  React.useEffect(() => {
    onDirtyChange?.(dirty);
  }, [dirty, onDirtyChange]);

  // P23: the required (hard-gate) fields as they stand now, normalised to the
  // string the error snapshot compares against. An inline required error shows
  // only while its field still holds the value it had when the error was set,
  // so it clears as soon as the user changes that field.
  const requiredNow: Record<RequiredFieldKey, string> = {
    leader_engineer_id: leaderIds.join('|'),
    category: category === NONE ? '' : category,
    type: type === NONE ? '' : type,
    tcogs_eur: normaliseText(watched.tcogs_eur).trim(),
    selling_price_eur: normaliseText(watched.selling_price_eur).trim(),
    gross_margin_pct: normaliseText(watched.gross_margin_pct).trim(),
    priority: priority === NONE ? '' : priority,
  };
  const [requiredErrors, setRequiredErrors] = React.useState<{
    errors: RequiredFieldErrors;
    at: Record<RequiredFieldKey, string>;
  } | null>(null);
  const requiredError = (key: RequiredFieldKey): string | undefined => {
    if (!requiredErrors) return undefined;
    const msg = requiredErrors.errors[key];
    return msg !== undefined && requiredErrors.at[key] === requiredNow[key] ? msg : undefined;
  };
  const showRequiredErrors = (next: RequiredFieldErrors): void => {
    setRequiredErrors({ errors: next, at: requiredNow });
    const first = (Object.keys(REQUIRED_FIELD_IDS) as RequiredFieldKey[]).find((k) => next[k] !== undefined);
    if (first) {
      // After React paints the messages; never scrolls past a visible error.
      requestAnimationFrame(() => document.getElementById(REQUIRED_FIELD_IDS[first])?.focus());
    }
  };

  // P30 (ADR 0041 R7): a 422 `EFFORT_SPLIT_REJECTED` lands on its figure and
  // shows only while that field still holds the value the server rejected.
  const [effortRejected, setEffortRejected] = React.useState<{
    field: EffortField;
    message: string;
    at: string;
  } | null>(null);
  // ADR 0065 §3: the server's message for the start week (a started status
  // without one), shown while the field still holds the rejected value.
  const startWeekNow = normaliseText(watched.actual_start_week).trim();
  const [startWeekRejected, setStartWeekRejected] = React.useState<{ message: string; at: string } | null>(null);
  const startWeekServerError =
    startWeekRejected !== null && startWeekRejected.at === startWeekNow ? startWeekRejected.message : undefined;
  // ADR 0065 §3: a typed week later than the served current week only delays
  // the start; at or before it, no hint (the scheduler starts at the current week).
  const typedStartWeek = parseOptionalNumber(watched.actual_start_week);
  const startWeekHint =
    typedStartWeek !== undefined && Number.isInteger(typedStartWeek) && currentWeek !== null && typedStartWeek > currentWeek
      ? `Won't start before ${formatPlanWeek(typedStartWeek)}`
      : undefined;

  // P66 (ADR 0075, R66-2): a 422 `LEADER_*` lands on the Leaders field while
  // the team is still the one the server refused.
  const [leaderRejected, setLeaderRejected] = React.useState<{ message: string; at: string } | null>(null);
  const leaderServerError =
    leaderRejected !== null && leaderRejected.at === leaderIds.join('|') ? leaderRejected.message : undefined;

  // P68 (R68-2): a 422 `HELPER_*` lands on the Step helpers field while the
  // rows are still the ones the server refused.
  const helpersKey = JSON.stringify(helperDrafts.map((d) => [d.stepId, d.engineerId, d.amount, d.unit]));
  const [helperRejected, setHelperRejected] = React.useState<{ message: string; at: string } | null>(null);
  const helperServerError =
    helperRejected !== null && helperRejected.at === helpersKey ? helperRejected.message : undefined;
  const focusHelpers = (): void => {
    requestAnimationFrame(() =>
      document.querySelector<HTMLElement>('[data-testid="step-helpers-field"] select, [data-testid="step-helpers-field"] input')?.focus(),
    );
  };

  const effortError = (field: EffortField): string | undefined =>
    effortRejected?.field === field && effortRejected.at === normaliseText(watched[field]).trim()
      ? effortRejected.message
      : undefined;

  const submit = handleSubmit(async (values) => {
    setSubmitError(null);
    setEffortRejected(null);
    setStartWeekRejected(null);
    setLeaderRejected(null);
    setHelperRejected(null);
    setHelpersIncomplete(false);
    if (!effectiveHubId) {
      setSubmitError('Hub is required.');
      return;
    }
    const body: ProjectCreateRequest = {
      name: values.name,
      // Blank code -> null: `projects.external_code` is UNIQUE, '' would collide.
      external_code: values.external_code?.trim() || null,
      hub_id: effectiveHubId,
      // P66 (ADR 0075, R66-3): the whole team, in order ([] = no leader).
      leader_engineer_ids: [...leaderIds],
      category: category === NONE ? null : (category as ProjectCategory),
      type: type === NONE ? null : (type as ProjectType),
      priority: priority === NONE ? null : (priority as ProjectPriority),
      actual_start_week: parseOptionalNumber(values.actual_start_week) ?? null,
      delay_weeks: parseOptionalNumber(values.delay_weeks) ?? 0,
      reg_year: parseOptionalNumber(values.reg_year) ?? null,
      carry_over: carryOver,
      comments: values.comments ?? null,
      customer_name: values.customer_name ?? null,
      tcogs_eur: parseOptionalNumber(values.tcogs_eur) ?? null,
      selling_price_eur: parseOptionalNumber(values.selling_price_eur) ?? null,
      gross_margin_pct: parseOptionalNumber(values.gross_margin_pct) ?? null,
      capex_keur: parseOptionalNumber(values.capex_keur) ?? null,
      rm_savings_keur: parseOptionalNumber(values.rm_savings_keur) ?? null,
      target_end_week: parseOptionalNumber(values.target_end_week) ?? null,
      certification_testing_required: certificationTesting,
      // P30: the client's effort figures (null clears: the lead-time table applies).
      design_effort_weeks: parseOptionalNumber(values.design_effort_weeks) ?? null,
      lab_effort_weeks: parseOptionalNumber(values.lab_effort_weeks) ?? null,
      scoring_tags: [...scoringTags],
    };
    if (helpersChanged) {
      // P68 (R68-3): the whole list; every rule is the server's (422 HELPER_*).
      const helperList = draftsToWrite(helperDrafts);
      if (helperList === null) {
        setHelpersIncomplete(true);
        setSubmitError('Nothing was saved. Check the step helpers marked below.');
        focusHelpers();
        return;
      }
      body.step_helpers = helperList;
    }
    if (mode === 'create') {
      // P23 / P56: the client mirror of the gate fields — empty since P56, so
      // only Name (schema) and Hub (above) block a submit.
      const missing = missingRequiredFields(body);
      if (Object.keys(missing).length > 0) {
        showRequiredErrors(missing);
        setSubmitError('Fill in the required fields marked * to register the project.');
        return;
      }
    }
    setRequiredErrors(null);
    try {
      await onSubmit(body);
      onOpenChange(false);
    } catch (err) {
      // Never include `body` (customer_name / tcogs_eur / selling_price_eur /
      // gross_margin_pct) in an error message or log — CLAUDE.md.
      if (err instanceof PriorityMoveNotAppliedError || err instanceof FormSubmitError) {
        // P14: the priority preview was declined or refused; nothing was saved.
        setSubmitError(err.message);
      } else if (err instanceof ApiError && err.isForbidden) {
        setSubmitError('Your role cannot create or edit projects.');
      } else if (err instanceof ApiError && err.code === 'EFFORT_SPLIT_REJECTED') {
        // P30 (ADR 0041 R7): the split would put one step above 104 weeks.
        const field = effortSplitField(err);
        setEffortRejected({ field, message: EFFORT_SPLIT_REJECTED_COPY, at: normaliseText(values[field]).trim() });
        setSubmitError('Nothing was saved. Lower the effort figure marked below.');
        requestAnimationFrame(() => document.getElementById(EFFORT_FIELD_IDS[field])?.focus());
      } else if (err instanceof ApiError && isLeaderTeamError(err.code)) {
        // P66 (R66-2): duplicate / too many / inactive leader.
        setLeaderRejected({ message: apiErrorMessage(err, LEADER_TEAM_COPY.help), at: leaderIds.join('|') });
        setSubmitError('Nothing was saved. Check the leaders marked below.');
        requestAnimationFrame(() => document.getElementById('reg-leader')?.focus());
      } else if (err instanceof ApiError && isStepHelperError(err.code)) {
        // P68 (R68-1 / R68-2): range, duplicate, limit, design step, unknown / inactive / leader.
        setHelperRejected({ message: apiErrorMessage(err, STEP_HELPER_COPY.hint), at: helpersKey });
        setSubmitError('Nothing was saved. Check the step helpers marked below.');
        focusHelpers();
      } else if (startWeekErrorFromApi(err) !== null && requiredFieldErrorsFromApi(err) === null) {
        // ADR 0065 §3: a started status needs its start week (server's message).
        setStartWeekRejected({ message: startWeekErrorFromApi(err) ?? '', at: normaliseText(values.actual_start_week).trim() });
        setSubmitError('Nothing was saved. Check the field marked below.');
        requestAnimationFrame(() => document.getElementById('reg-start-week')?.focus());
      } else if (requiredFieldErrorsFromApi(err)) {
        // P23-T02: the server's per-field 422 lands on the same fields.
        showRequiredErrors(requiredFieldErrorsFromApi(err) ?? {});
        setSubmitError('The server needs the required fields marked below.');
      } else if (err instanceof ApiError) {
        // CATEGORY_WORKFLOW_MISMATCH and other coded 422s get readable copy.
        setSubmitError(apiErrorMessage(err, 'The project could not be saved. Please try again.'));
      } else {
        setSubmitError('The project could not be saved. Please try again.');
      }
    }
  });

  return (
    <form
      onSubmit={submit}
      noValidate
      aria-label={mode === 'create' ? 'Register a project' : `Edit ${project?.name ?? 'project'}`}
      className={sheet ? 'flex h-full min-h-0 flex-col' : undefined}
    >
      <Header className={sheet ? 'border-b border-border px-5 pb-4 pr-12 pt-5' : undefined}>
        <Title>{mode === 'create' ? 'Register a project' : `Edit ${project?.name}`}</Title>
        <Description>
          {mode === 'create' ? (
            <>
              Only the fields marked <span className="text-danger">*</span> (Name and Hub) are
              required. A registered project joins the queue (status In Queue) and is planned on the
              next schedule run once it has a priority and a category.
            </>
          ) : (
            <>
              Fields marked <span className="text-danger">*</span> are required. A project with
              no priority or category is not scheduled until they are set.
            </>
          )}
        </Description>
      </Header>

      <div
        className={
          sheet
            ? cn('min-h-0 flex-1 space-y-5 overflow-y-auto px-5 py-4 scrollbar-thin', withRegister && 'editable-fields')
            : variant === 'dialog'
              ? 'my-4 max-h-[60vh] space-y-5 overflow-y-auto pr-1'
              : 'my-4 space-y-5'
        }
        data-testid={sheet ? 'registration-form-body' : undefined}
      >
        {prelude}
        <fieldset className="space-y-3">
          <legend className="text-2xs font-semibold uppercase tracking-wide text-text-muted">
            Identity
          </legend>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Name" htmlFor="reg-name" error={errors.name?.message} required>
              <Input id="reg-name" aria-invalid={errors.name ? true : undefined} {...register('name')} />
            </Field>
            <Field label="External code" htmlFor="reg-external-code" error={errors.external_code?.message}>
              <Input id="reg-external-code" {...register('external_code')} />
            </Field>
            {withRegister ? null : (
            <Field label="Hub" htmlFor="reg-hub" required>
              <Select value={hubId} onValueChange={setHubId}>
                <SelectTrigger id="reg-hub" className="h-8">
                  <SelectValue placeholder="Select a hub" />
                </SelectTrigger>
                <SelectContent>
                  {hubs.map((h) => (
                    <SelectItem key={h.id} value={h.id}>
                      {hubPickerLabel(h, hubs)}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>
            )}
            {/* P66 (ADR 0075): the leader team, also in the drawer (its register
                section no longer has a Leader field). Full width: a list. */}
            <Field
              label={LEADER_TEAM_COPY.label}
              htmlFor="reg-leader"
              className="sm:col-span-2"
              error={requiredError('leader_engineer_id') ?? leaderServerError}
              // P29 (ADR 0042 §7): the served flag, while the saved leader alone is still the team.
              hint={
                provisionalLeader ? (
                  <span className="inline-flex flex-wrap items-center gap-1.5" data-testid="reg-leader-provisional">
                    <ProvisionalLeaderBadge />
                    <span aria-hidden="true">{PROVISIONAL_LEADER_NOTE}</span>
                  </span>
                ) : undefined
              }
            >
              <LeadersField
                id="reg-leader"
                value={leaderIds}
                onChange={setLeaderIds}
                options={engineersQuery.data}
                loading={engineersQuery.isPending}
                served={project?.leaders ?? []}
                hubSelected={!!effectiveHubId}
                invalid={!!(requiredError('leader_engineer_id') ?? leaderServerError)}
              />
            </Field>
            <Field
              label="Category"
              htmlFor="reg-category"
              error={requiredError('category')}
              hint={
                selectedHub
                  ? selectedHub.is_oem
                    ? 'OEM hub — OEM workflow categories'
                    : 'PDD workflow categories'
                  : 'Select a hub to narrow the list'
              }
            >
              <Select value={category} onValueChange={setCategory}>
                <SelectTrigger
                  id="reg-category"
                  className="h-8"
                  aria-invalid={requiredError('category') ? true : undefined}
                >
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value={NONE}>{UNSET_NOT_SCHEDULED}</SelectItem>
                  {categoryOptions.map((c) => (
                    <SelectItem key={c} value={c}>
                      {categoryCatalog.labelOf(c)}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>
            <Field label="Type" htmlFor="reg-type" error={requiredError('type')}>
              <Select value={type} onValueChange={setType}>
                <SelectTrigger id="reg-type" className="h-8" aria-invalid={requiredError('type') ? true : undefined}>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value={NONE}>Unset</SelectItem>
                  {PROJECT_TYPES.map((t) => (
                    <SelectItem key={t} value={t}>
                      {PROJECT_TYPE_LABELS[t]}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>
            <Field
              label="Priority"
              htmlFor="reg-priority"
              error={requiredError('priority')}
              // P11 (ADR 0015): on an existing project a priority change
              // recalculates the timeline by itself. A new project waits for
              // the next schedule run, so the note is edit-only.
              hint={priorityNotApplicable ? NOT_APPLICABLE_TOOLTIP : mode === 'edit' ? MOVE_COPY.formHint : undefined}
            >
              {priorityNotApplicable ? (
                <span title={NOT_APPLICABLE_TOOLTIP} className="block">
                  <button
                    type="button"
                    id="reg-priority"
                    disabled
                    className="flex h-8 w-full cursor-not-allowed items-center rounded-md border border-input bg-surface-sunken px-3 text-left text-sm text-text-muted"
                    data-testid="reg-priority-not-applicable"
                  >
                    {NOT_APPLICABLE_LABEL}
                  </button>
                </span>
              ) : (
              <>
              <Select value={priority} onValueChange={setPriority}>
                <SelectTrigger
                  id="reg-priority"
                  className="h-8"
                  aria-invalid={requiredError('priority') ? true : undefined}
                >
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value={NONE}>{UNSET_NOT_SCHEDULED}</SelectItem>
                  {PROJECT_PRIORITIES.map((p) => (
                    <SelectItem key={p} value={p} title={PRIORITY_BAND_TITLE[p]}>
                      {priorityBandName(p)}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              {/* P54 (ADR 0064 R3) / P67 (ADR 0076): the served continuous rank, editable like the board. */}
              <BandRankField
                mode={mode}
                savedPriority={project?.priority ?? null}
                chosenPriority={priority === NONE ? null : (priority as ProjectPriority)}
                projectId={project?.id ?? null}
                projectName={project?.name ?? ''}
                status={project?.status ?? null}
                ranks={project ?? null}
                hub={hubs.find((h) => h.id === project?.hub_id)?.name ?? null}
                host={moveHost}
                canMove={canMovePriority}
              />
              </>
              )}
            </Field>
            {withRegister ? null : (
            <Field
              label="Actual start week"
              htmlFor="reg-start-week"
              // ADR 0065 §3: required (mark + server message) only for a started status.
              required={startWeekRequired}
              requiredTitle="Required once work has started (In Progress, On Hold or Done)"
              error={errors.actual_start_week?.message ?? startWeekServerError}
              hint={startWeekHint ? <span data-testid="reg-start-week-hint">{startWeekHint}</span> : undefined}
            >
              <Input
                id="reg-start-week"
                type="number"
                min={1}
                inputMode="numeric"
                className="tnum"
                placeholder={START_WEEK_PLACEHOLDER}
                aria-invalid={errors.actual_start_week || startWeekServerError ? true : undefined}
                {...register('actual_start_week')}
              />
            </Field>
            )}
            <Field label="Delay (weeks)" htmlFor="reg-delay" error={errors.delay_weeks?.message}>
              <Input
                id="reg-delay"
                type="number"
                min={0}
                inputMode="numeric"
                className="tnum"
                aria-invalid={errors.delay_weeks ? true : undefined}
                {...register('delay_weeks')}
              />
            </Field>
            <Field label="Registration year" htmlFor="reg-year" error={errors.reg_year?.message}>
              <Input
                id="reg-year"
                type="number"
                inputMode="numeric"
                className="tnum"
                aria-invalid={errors.reg_year ? true : undefined}
                {...register('reg_year')}
              />
            </Field>
          </div>
          <label className="flex items-center gap-2 text-xs text-text">
            <Checkbox checked={carryOver} onCheckedChange={(next) => setCarryOver(next === true)} />
            Carried over from a prior year
          </label>
        </fieldset>

        {registerSection}

        {/* P68 (ADR 0077): extra engineers on a design step; edit mode only. */}
        {editingProject ? (
          <StepHelpersField
            id="reg-step-helpers"
            value={helperDrafts}
            onChange={setHelperDrafts}
            steps={designSteps}
            stepsError={stepsQuery.isError}
            engineers={allEngineersQuery.data}
            leaderIds={leaderIds}
            served={project?.step_helpers ?? []}
            error={helperServerError}
            incomplete={helpersIncomplete && draftsToWrite(helperDrafts) === null}
          />
        ) : null}

        {/* P27 (ADR 0038): own section, same separation as Planning / Financial. */}
        <div className="border-t border-border pt-5">
          <ScoringTagsField
            value={scoringTags}
            onChange={setScoringTags}
            legendClassName="text-2xs font-semibold uppercase tracking-wide text-text-muted"
          />
        </div>

        {/* A top border + top padding marks this as its own section rather than
            a continuation of Identity — matching the existing separation between
            the Financial section below and everything above it. The P9 planning
            fields (target end week, certification, effort figures) get the same
            first-class treatment as every other field group, not an appended one. */}
        <fieldset className="space-y-3 border-t border-border pt-5">
          <legend className="text-2xs font-semibold uppercase tracking-wide text-text-muted">
            Planning
          </legend>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field
              label="Expected completion (week)"
              htmlFor="reg-target-end-week"
              error={errors.target_end_week?.message}
              hint={`${planWeekHint}Drawn as the "Expected completion" line on the timeline; leave empty to use the process-derived finish.`}
            >
              <Input
                id="reg-target-end-week"
                type="number"
                min={1}
                inputMode="numeric"
                className="tnum"
                aria-invalid={errors.target_end_week ? true : undefined}
                {...register('target_end_week')}
              />
              <ResolvedWeekHint raw={watched.target_end_week} />
            </Field>
            {withRegister ? null : (
            <div className="flex flex-col gap-1">
              {/* An empty label-height spacer, not text, keeps this control's
                  checkbox row aligned with the <Input> baseline of its siblings
                  in the grid without duplicating/renaming the accessible name
                  tested at "Certification testing required". */}
              <span className="block h-4" aria-hidden="true" />
              <label className="flex h-8 items-center gap-2 text-xs text-text">
                <Checkbox
                  checked={certificationTesting}
                  onCheckedChange={(next) => setCertificationTesting(next === true)}
                  aria-describedby="reg-cert-hint"
                />
                Certification testing required
              </label>
              <span id="reg-cert-hint" className="pl-6 text-2xs text-text-subtle">
                Lab steps are skipped when off.
              </span>
            </div>
            )}
            {withRegister ? null : (
            <>
            <Field
              label="Design effort (client, weeks)"
              htmlFor={EFFORT_FIELD_IDS.design_effort_weeks}
              error={errors.design_effort_weeks?.message ?? effortError('design_effort_weeks')}
              hint="Process Design Man Week. Split over the design steps; empty uses the lead-time table."
            >
              <Input
                id={EFFORT_FIELD_IDS.design_effort_weeks}
                type="number"
                min={0}
                max={9999.99}
                step="0.01"
                inputMode="decimal"
                className="tnum"
                aria-invalid={errors.design_effort_weeks || effortError('design_effort_weeks') ? true : undefined}
                {...register('design_effort_weeks')}
              />
            </Field>
            <Field
              label="Lab effort (client, weeks)"
              htmlFor={EFFORT_FIELD_IDS.lab_effort_weeks}
              error={errors.lab_effort_weeks?.message ?? effortError('lab_effort_weeks')}
              hint="Lab Weeks (process derived). Split over the lab steps when certification testing is on."
            >
              <Input
                id={EFFORT_FIELD_IDS.lab_effort_weeks}
                type="number"
                min={0}
                max={9999.99}
                step="0.01"
                inputMode="decimal"
                className="tnum"
                aria-invalid={errors.lab_effort_weeks || effortError('lab_effort_weeks') ? true : undefined}
                {...register('lab_effort_weeks')}
              />
            </Field>
            </>
            )}
          </div>
          {project ? <ClientWorkbookFigures project={project} /> : null}
        </fieldset>

        <fieldset className="space-y-3 border-t border-border pt-5">
          <legend className="text-2xs font-semibold uppercase tracking-wide text-text-muted">
            Financial — commercially sensitive
          </legend>
          <p className="text-2xs text-text-muted">
            Encrypted at rest and excluded from application logs and audit-log entries. Visible
            here only because your role has write access to Project Registration.
          </p>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Customer name" htmlFor="reg-customer" error={errors.customer_name?.message}>
              <Input id="reg-customer" {...register('customer_name')} />
            </Field>
            <Field
              label="TCOGS (EUR)"
              htmlFor="reg-tcogs"
              error={errors.tcogs_eur?.message ?? requiredError('tcogs_eur')}
            >
              <Input
                id="reg-tcogs"
                type="number"
                min={0}
                step="0.01"
                inputMode="decimal"
                className="tnum"
                aria-invalid={errors.tcogs_eur || requiredError('tcogs_eur') ? true : undefined}
                {...register('tcogs_eur')}
              />
            </Field>
            <Field
              label="Selling price (EUR)"
              htmlFor="reg-selling-price"
              error={errors.selling_price_eur?.message ?? requiredError('selling_price_eur')}
            >
              <Input
                id="reg-selling-price"
                type="number"
                min={0}
                step="0.01"
                inputMode="decimal"
                className="tnum"
                aria-invalid={errors.selling_price_eur || requiredError('selling_price_eur') ? true : undefined}
                {...register('selling_price_eur')}
              />
            </Field>
            <Field
              label="Gross margin (%)"
              htmlFor="reg-gross-margin"
              error={errors.gross_margin_pct?.message ?? requiredError('gross_margin_pct')}
            >
              <Input
                id="reg-gross-margin"
                type="number"
                step="0.01"
                inputMode="decimal"
                className="tnum"
                aria-invalid={errors.gross_margin_pct || requiredError('gross_margin_pct') ? true : undefined}
                {...register('gross_margin_pct')}
              />
            </Field>
            <Field label="CAPEX (kEUR)" htmlFor="reg-capex" error={errors.capex_keur?.message}>
              <Input
                id="reg-capex"
                type="number"
                min={0}
                step="0.01"
                inputMode="decimal"
                className="tnum"
                aria-invalid={errors.capex_keur ? true : undefined}
                {...register('capex_keur')}
              />
            </Field>
            <Field
              label="RM savings (kEUR)"
              htmlFor="reg-rm-savings"
              error={errors.rm_savings_keur?.message}
            >
              <Input
                id="reg-rm-savings"
                type="number"
                min={0}
                step="0.01"
                inputMode="decimal"
                className="tnum"
                aria-invalid={errors.rm_savings_keur ? true : undefined}
                {...register('rm_savings_keur')}
              />
            </Field>
          </div>
        </fieldset>

        {/* P9-R03 (qa Q-F3, axe `label`, critical): a single control needs a real
            <label htmlFor>. A <fieldset><legend> names a GROUP, not the textarea,
            so the textarea had no accessible name. Styled like the section legends. */}
        <div className="space-y-2">
          <Label
            htmlFor="reg-comments"
            className="block text-2xs font-semibold uppercase tracking-wide text-text-muted"
          >
            Comments
          </Label>
          <textarea
            id="reg-comments"
            rows={3}
            className="flex w-full rounded border border-border-strong bg-surface px-2.5 py-1.5 text-sm text-text placeholder:text-text-subtle focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-canvas"
            {...register('comments')}
          />
        </div>
      </div>

      {submitError ? (
        <p role="alert" className={sheet ? 'px-5 pb-2 text-2xs text-danger' : 'mb-2 text-2xs text-danger'}>
          {submitError}
        </p>
      ) : null}

      <Footer className={sheet ? 'border-t border-border bg-surface px-5 py-3' : undefined}>
        <Button type="button" variant="secondary" size="sm" onClick={() => onOpenChange(false)}>
          Cancel
        </Button>
        <Button type="submit" size="sm" disabled={isSubmitting}>
          {isSubmitting ? 'Saving…' : mode === 'create' ? 'Register project' : 'Save changes'}
        </Button>
      </Footer>
    </form>
  );
}

/** A served figure as written (2 dp at most on the wire); null → an en dash. */
function servedWeeks(value: number | null): string {
  return value === null ? '–' : `${formatDecimal(value)} wk`;
}

/**
 * P30 (ADR 0041, API_CONTRACT_P30 §2): the client workbook's display-only
 * figures, read-only and compact. Served verbatim; nothing is derived here.
 */
function ClientWorkbookFigures({ project }: { project: ProjectRead }): React.JSX.Element {
  const items: { label: string; value: string }[] = [
    { label: 'Safety lab', value: servedWeeks(project.safety_lab_weeks) },
    { label: 'Actual design', value: servedWeeks(project.actual_design_weeks) },
    { label: 'Actual testing', value: servedWeeks(project.actual_testing_weeks) },
    { label: 'Safety cert. required', value: project.safety_certification_required ? 'Yes' : 'No' },
    { label: 'Capacity flag', value: project.capacity_flag ? 'Yes' : 'No' },
  ];
  return (
    <div className="rounded border border-border bg-surface-sunken/40 px-3 py-2" data-testid="client-workbook-figures">
      <p className="text-2xs font-medium text-text-muted">From the client workbook (read-only)</p>
      <dl className="mt-1 grid grid-cols-2 gap-x-4 gap-y-1 sm:grid-cols-3">
        {items.map((item) => (
          <div key={item.label} className="flex min-w-0 flex-wrap items-baseline justify-between gap-x-2">
            <dt className="text-2xs text-text-muted">{item.label}</dt>
            <dd className="tnum text-xs text-text">{item.value}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

function InlineHeader({ children }: { children: React.ReactNode; className?: string | undefined }): React.JSX.Element {
  return <div className="flex flex-col gap-1">{children}</div>;
}
function InlineTitle({ children }: { children: React.ReactNode }): React.JSX.Element {
  return <h3 className="text-h2 text-text">{children}</h3>;
}
function InlineDescription({ children }: { children: React.ReactNode }): React.JSX.Element {
  return <p className="text-2xs text-text-muted">{children}</p>;
}
function InlineFooter({ children }: { children: React.ReactNode; className?: string | undefined }): React.JSX.Element {
  return <div className="flex justify-end gap-2">{children}</div>;
}

function Field({
  label,
  htmlFor,
  error,
  required,
  requiredTitle,
  hint,
  className,
  children,
}: {
  label: React.ReactNode;
  htmlFor: string;
  error?: string | undefined;
  required?: boolean | undefined;
  /** Tooltip on the required mark (ADR 0065: why the start week is required). */
  requiredTitle?: string | undefined;
  /** Helper text under the control (P9 planning fields; P29 provisional-leader badge). */
  hint?: React.ReactNode;
  className?: string | undefined;
  children: React.ReactNode;
}): React.JSX.Element {
  return (
    <div className={cn('flex flex-col gap-1', className)}>
      <Label htmlFor={htmlFor} className="text-xs">
        {label}
        {required ? (
          <span className="text-danger" title={requiredTitle}>
            {' '}*
          </span>
        ) : null}
      </Label>
      {children}
      {error ? (
        <span role="alert" className="text-2xs text-danger">
          {error}
        </span>
      ) : hint ? (
        <span className="text-2xs text-text-subtle">{hint}</span>
      ) : null}
    </div>
  );
}
