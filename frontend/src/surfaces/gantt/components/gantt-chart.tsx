import * as React from 'react';
import { Link } from 'react-router-dom';
import { useVirtualizer } from '@tanstack/react-virtual';
import { LayoutGroup, motion } from 'framer-motion';
import { ArrowUpRight, ChevronRight, Info, Snowflake } from 'lucide-react';

import { cn } from '@/lib/utils';
import { formatPlanWeek, formatWeekTitle } from '@/lib/format';
import { useHorizonYears, usePlanYear, usePlanYearLabels } from '@/lib/plan-clock';
import { beyondHorizonText } from '@/lib/left-out-reason';
import { useBaseYear } from '@/lib/week-line';
import { useSessionStore } from '@/stores/session';
import { usePrefersReducedMotion } from '@/lib/use-prefers-reduced-motion';
import { PriorityMoveControl } from '@/components/shared/priority-move/priority-move-control';
import { TrackingStatusChip } from '@/components/shared/tracking-status-chip';
import { VipBadge } from '@/components/shared/vip-badge';
import { MultiResourceBadge } from '@/components/shared/multi-resource-badge';

import {
  clampZoomPx,
  isPastScaleEnd,
  makeWeekScale,
  timelineAxisRange,
  WEEK_WIDTH_PX,
  type WeekScale,
  plannedSpan,
  actualSpan,
  type GanttDensity,
  type GanttZoom,
} from '../lib/gantt-coordinates';
import { forestColumnWidths, ganttColumnWidths, useElementWidth, useNarrowGantt } from '../lib/gantt-layout';
import { actualSlots, stepColor } from '../lib/step-colors';
import { projectStatusLabels } from '../lib/gantt-status-labels';
import { buildVisualRows, visualRowHeight } from '../lib/gantt-rows';
import type { GanttProjectRow, GanttWeeklyActiveCount } from '../api/types';
import { ActivityLoadStrip, COUNT_ROW_HEIGHT, LOAD_STRIP_HEIGHT, WeeklyCountRow } from './activity-load-strip';
import { GanttHatchDefs, GanttSpilloverMarker } from './gantt-bars';
import { GanttProjectLine } from './gantt-project-line';
import { ProjectRowBadges, StepRowBadges } from './gantt-badges';
import { GanttCompletionMarkers } from './gantt-completion-markers';
import { GanttProjectDetailsDialog } from './gantt-project-details';
import { ProjectMetaLine, RowWeeks } from './gantt-row-meta';
import { AXIS_HEIGHT, GanttGridLines, GanttWeekAxis, GanttYearRow, YEAR_ROW_HEIGHT } from './gantt-time-axis';
import { StepBarGraphic, StepLeftCell } from './gantt-step-row';
import { STEP_PIN_CELL_WIDTH, StepPinCell } from './step-pin-cell';
import { useStepPinEdit } from '../hooks/use-step-pin-edit';

/**
 * The hand-built virtualized Gantt renderer (`dataviz-gantt` SKILL + Standing
 * Decisions — NO commercial Gantt library). SVG bars, week-bucket coordinates,
 * TanStack Virtual on the row axis. One `overflow-auto` scroll container with a
 * `position: sticky` header (week axis), left column (names) and right column
 * (badges) — so header and body share one scroll position by construction (no
 * drifting JS scroll-sync).
 *
 * P19-R02 (QA-P19-2): below 768 px the two fixed columns collapse to one slim
 * name column (`gantt-layout.ts`); the status chips move into a compact row
 * icon and the project details dialog, so the timeline keeps most of the width
 * and stays readable on touch. 1280+ layouts are unchanged.
 *
 * Every bar's x / width is a pure render of server week numbers through the
 * week→pixel scale (`gantt-bars.tsx` / `gantt-coordinates.ts`); every badge is a
 * server flag rendered verbatim (`gantt-badges.tsx`). Nothing here recomputes a
 * schedule, a week, or an outcome.
 */

const SPRING = { type: 'spring', stiffness: 300, damping: 30 } as const;
const NO_EXPANDED: ReadonlySet<string> = new Set();

export interface GanttChartProps {
  rows: GanttProjectRow[];
  /** A named level or (P13-T13) px per week, 16–48. */
  zoom: GanttZoom | number;
  /** P13-T13: `forest` is the compact view (one line per project, no meta);
   *  `comfortable` (default) has room for the row meta. */
  density?: GanttDensity;
  /** P13-T13: served `weekly_active_counts` — the PDD / OEM count rows and the
   *  activity strip. Omitted or `showStats=false` hides them. */
  weeklyCounts?: readonly GanttWeeklyActiveCount[];
  showStats?: boolean;
  expandedIds: ReadonlySet<string>;
  onToggleExpand: (projectId: string) => void;
  onFreezeClick: (project: GanttProjectRow) => void;
  canWrite: boolean;
  /** P40-T03c (R40-10): unfreezing needs the Admin or Super Admin role, so the
   *  snowflake on a FROZEN project shows only with this (default: canWrite). */
  canUnfreeze?: boolean;
  maxHeight?: number;
  /**
   * P32-R04 (Workflow page "Project step timing"): an axis other than the
   * Timeline's W1 .. W78 (P51, ADR 0062). `scaleFor(px)` builds it for a week width; with `fill`
   * the weeks grow (from the zoom width) to fill the visible width.
   * `weekLabel` formats ticks and bar hover text (e.g. "W5 '27"). Omitted =
   * the Timeline, unchanged.
   */
  axis?: {
    scaleFor: (weekWidthPx: number) => WeekScale;
    fill?: boolean;
    weekLabel?: (week: number) => string;
  };
  /** P32-R04: extra chips on a project row's meta line (comfortable density). */
  rowExtra?: (project: GanttProjectRow) => React.ReactNode;
  /** P32-R04: a step with no served weeks shows "Not placed in the active run". */
  markUnplaced?: boolean;
  /** P32-R04: scroll this project's row to the top once it is in `rows`. */
  scrollToProjectId?: string | null;
  /** P32-R04: the project ids whose rows are currently rendered (virtualized). */
  onVisibleProjectsChange?: (projectIds: readonly string[]) => void;
  /**
   * P53 (R53-6): the Timeline axis — the run's served plan-year window and
   * `last_finish_week`. The axis runs from the plan year's W1 to the last
   * finish rounded up to a year end (never to the search limit). Omitted =
   * the served `/me` plan year alone.
   */
  timeline?: {
    planYearStartWeek: number | null | undefined;
    planYearEndWeek: number | null | undefined;
    lastFinishWeek: number | null | undefined;
  };
}

export function GanttChart({
  rows,
  zoom,
  density = 'comfortable',
  weeklyCounts,
  showStats = true,
  expandedIds,
  onToggleExpand,
  onFreezeClick,
  canWrite,
  canUnfreeze = canWrite,
  maxHeight = 560,
  axis,
  rowExtra,
  markUnplaced = false,
  scrollToProjectId = null,
  onVisibleProjectsChange,
  timeline,
}: GanttChartProps): React.JSX.Element {
  const compact = density === 'forest';
  const stats = showStats && weeklyCounts !== undefined;
  const animate = !usePrefersReducedMotion();

  const scrollRef = React.useRef<HTMLDivElement>(null);
  const boxRef = React.useRef<HTMLDivElement>(null);
  const narrow = useNarrowGantt();
  const boxWidth = useElementWidth(boxRef);
  // P40-T01: Forest view is the name + one line, so it drops the status
  // column and narrows the name column (`forestColumnWidths`).
  const baseColumns = compact ? forestColumnWidths(narrow, boxWidth) : ganttColumnWidths(narrow, boxWidth);
  // P40-T03c: on the Timeline (a pin-edit provider), expanded step rows carry
  // the Start / End inputs, so the wide name column grows by their width.
  // Not in Forest view (no step rows) nor on the narrow layout.
  const pinEdit = useStepPinEdit();
  const showPinInputs = pinEdit !== null && !compact && !narrow;
  const LEFT_COL_WIDTH = baseColumns.left + (showPinInputs ? STEP_PIN_CELL_WIDTH : 0);
  const BADGE_COL_WIDTH = baseColumns.status;
  const hasStatusCol = BADGE_COL_WIDTH > 0;
  const [detailsId, setDetailsId] = React.useState<string | null>(null);
  // QA-P19-3 (WCAG 2.4.3): the Details button that opened the dialog, so focus
  // returns to it on close. The row is virtualized: if it was unmounted, the
  // project's (re-rendered) Details button is looked up instead.
  const detailsTriggerRef = React.useRef<HTMLElement | null>(null);
  const lastDetailsIdRef = React.useRef<string | null>(null);
  const openDetails = React.useCallback((projectId: string, trigger: HTMLElement | null) => {
    detailsTriggerRef.current = trigger;
    lastDetailsIdRef.current = projectId;
    setDetailsId(projectId);
  }, []);
  const restoreDetailsFocus = React.useCallback((event: Event) => {
    let el = detailsTriggerRef.current;
    if (!el || !el.isConnected) {
      const id = lastDetailsIdRef.current;
      el =
        id === null
          ? null
          : (scrollRef.current?.querySelector<HTMLElement>(
              `[data-testid="gantt-row-details"][data-project-id="${CSS.escape(id)}"]`,
            ) ?? null);
    }
    if (el) {
      event.preventDefault();
      el.focus();
    }
  }, []);
  const detailsProject = detailsId === null ? null : (rows.find((r) => r.project_id === detailsId) ?? null);

  const servedStart = useSessionStore((s) => s.me?.plan_year_start_week ?? null);
  const servedEnd = useSessionStore((s) => s.me?.plan_year_end_week ?? null);
  const axisStart = timeline?.planYearStartWeek ?? servedStart ?? 1;
  const axisYearEnd = timeline?.planYearEndWeek ?? servedEnd ?? axisStart + 51;
  const lastFinish = timeline?.lastFinishWeek ?? null;
  const scale = React.useMemo(() => {
    // P53 (R53-6, amends ADR 0062): the Timeline runs from the plan year's W1
    // to the run's last finish, rounded up to a year end.
    if (!axis) {
      const r = timelineAxisRange(axisStart, axisYearEnd, lastFinish);
      return makeWeekScale(zoom, r.horizonWeeks, r.originWeek);
    }
    const minPx = typeof zoom === 'number' ? clampZoomPx(zoom) : WEEK_WIDTH_PX[zoom];
    const min = axis.scaleFor(minPx);
    // The visible width minus both sticky columns and the 1.5 px borders.
    const available = boxWidth - LEFT_COL_WIDTH - BADGE_COL_WIDTH - 3;
    return axis.fill && available > min.totalWidthPx ? axis.scaleFor(available / min.horizonWeeks) : min;
  }, [axis, zoom, boxWidth, LEFT_COL_WIDTH, BADGE_COL_WIDTH, axisStart, axisYearEnd, lastFinish]);
  const weekText = axis?.weekLabel;
  const planYear = usePlanYear();
  const baseYear = useBaseYear();
  const planYearOffset = planYear !== null && baseYear !== null ? planYear - baseYear : 0;
  const yearEndWeek = axis ? undefined : axisYearEnd;
  // P40-T01: Forest view never shows step rows (one line per project).
  const visualRows = React.useMemo(
    () => buildVisualRows(rows, compact ? NO_EXPANDED : expandedIds),
    [rows, expandedIds, compact],
  );

  // Cumulative pixel offsets — deterministic from fixed row heights.
  const offsets = React.useMemo(() => {
    const acc: number[] = [];
    let sum = 0;
    for (const vr of visualRows) {
      acc.push(sum);
      sum += visualRowHeight(vr, density);
    }
    return { acc, total: sum };
  }, [visualRows, density]);

  const virtualizer = useVirtualizer({
    count: visualRows.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: (index) => visualRowHeight(visualRows[index], density),
    overscan: 10,
  });

  // Focus accent: the most-recently-expanded project. A single element with a
  // shared `layoutId` slides to it — the one place a shared-element transition
  // earns its cost (`frontend-builder` SKILL). Gated behind reduced-motion.
  const prevExpanded = React.useRef<ReadonlySet<string>>(expandedIds);
  const [focusedId, setFocusedId] = React.useState<string | null>(null);
  React.useEffect(() => {
    let next: string | null = null;
    for (const id of expandedIds) if (!prevExpanded.current.has(id)) next = id;
    setFocusedId((cur) => {
      if (next) return next;
      if (cur && !expandedIds.has(cur)) return null;
      return cur;
    });
    prevExpanded.current = expandedIds;
  }, [expandedIds]);

  // Row heights are fixed per row kind and density, but the virtualizer caches
  // each index's size: re-measure when the rows or the density change (P40-T01:
  // Forest view's 22 px rows would otherwise keep the old 58 px slots).
  React.useLayoutEffect(() => {
    virtualizer.measure();
  }, [virtualizer, visualRows, density]);

  const items = virtualizer.getVirtualItems();

  // P32-R04: report which projects are on screen (only for hosts that ask).
  const visibleKey = onVisibleProjectsChange
    ? [...new Set(items.map((it) => visualRows[it.index]?.project.project_id).filter(Boolean))].join(',')
    : '';
  React.useEffect(() => {
    if (onVisibleProjectsChange) onVisibleProjectsChange(visibleKey === '' ? [] : visibleKey.split(','));
  }, [visibleKey, onVisibleProjectsChange]);

  // P32-R04: bring a deep-linked project (`?project=`) to the top, once.
  const scrolledTo = React.useRef<string | null>(null);
  React.useEffect(() => {
    if (!scrollToProjectId || scrolledTo.current === scrollToProjectId) return;
    const index = visualRows.findIndex((vr) => vr.kind === 'project' && vr.project.project_id === scrollToProjectId);
    if (index < 0) return;
    scrolledTo.current = scrollToProjectId;
    virtualizer.scrollToIndex(index, { align: 'start' });
  }, [scrollToProjectId, visualRows, virtualizer]);
  const contentWidth = LEFT_COL_WIDTH + scale.totalWidthPx + BADGE_COL_WIDTH;

  return (
    <div ref={boxRef} className="overflow-hidden rounded-dash border-[1.5px] border-border bg-surface">
      <div
        ref={scrollRef}
        className="overflow-auto scrollbar-thin focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
        style={{ maxHeight }}
        role="region"
        aria-label="Project timeline (scrolls horizontally through the weeks)"
        tabIndex={0}
        data-testid="gantt-scroll"
        data-layout={narrow ? 'narrow' : 'wide'}
      >
        <div style={{ width: contentWidth, position: 'relative' }}>
          {/* sticky header: corner + week axis + status label, then (P13-T13)
              the served weekly PDD / OEM counts and the activity strip */}
          <div className="sticky top-0 z-30 border-b border-border bg-surface-sunken">
            {/* P51 (ADR 0062): the year header row — "2026", "2027", … over their weeks */}
            <div className="flex border-b border-border/70" style={{ height: YEAR_ROW_HEIGHT }}>
              <div
                className="sticky left-0 z-10 shrink-0 border-r border-border bg-surface-sunken"
                style={{ width: LEFT_COL_WIDTH }}
                aria-hidden="true"
              />
              <div style={{ width: scale.totalWidthPx }} className="shrink-0">
                <GanttYearRow
                  scale={scale}
                  baseYear={baseYear ?? planYear}
                  planYearOffset={baseYear === null ? 0 : planYearOffset}
                  stickyLeft={LEFT_COL_WIDTH}
                />
              </div>
              {hasStatusCol ? (
                <div
                  className="sticky right-0 z-10 shrink-0 border-l border-border bg-surface-sunken"
                  style={{ width: BADGE_COL_WIDTH }}
                  aria-hidden="true"
                />
              ) : null}
            </div>
            <div className="flex" style={{ height: AXIS_HEIGHT }}>
              <div
                className={cn(
                  'sticky left-0 z-10 flex shrink-0 items-center border-r border-border bg-surface-sunken text-2xs font-bold uppercase tracking-wider text-text-subtle',
                  narrow ? 'px-2' : 'px-4',
                )}
                style={{ width: LEFT_COL_WIDTH }}
                data-testid="gantt-left-header"
              >
                {narrow || compact ? 'Project' : 'Project / step'}
              </div>
              <div style={{ width: scale.totalWidthPx }} className="shrink-0">
                <GanttWeekAxis scale={scale} weekLabel={weekText} yearEndWeek={yearEndWeek} />
              </div>
              {hasStatusCol ? (
                <div
                  className="sticky right-0 z-10 flex shrink-0 items-center justify-end border-l border-border bg-surface-sunken px-4 text-2xs font-bold uppercase tracking-wider text-text-subtle"
                  style={{ width: BADGE_COL_WIDTH }}
                  data-testid="gantt-status-header"
                >
                  Status
                </div>
              ) : null}
            </div>
            {stats ? (
              <div className="flex border-t border-border/70" data-testid="gantt-weekly-stats">
                <div
                  className={cn(
                    'sticky left-0 z-10 flex shrink-0 flex-col justify-center border-r border-border bg-surface-sunken text-2xs text-text-muted',
                    narrow ? 'px-2' : 'px-4',
                  )}
                  style={{ width: LEFT_COL_WIDTH }}
                >
                  <span className="flex items-center gap-1.5 whitespace-nowrap" style={{ height: COUNT_ROW_HEIGHT }}>
                    <span aria-hidden="true" className="size-1.5 rounded-full bg-gantt-planned" />
                    <span className="font-semibold text-text">PDD</span> {narrow ? 'steps / wk' : 'active steps / week'}
                  </span>
                  <span className="flex items-center gap-1.5 whitespace-nowrap" style={{ height: COUNT_ROW_HEIGHT }}>
                    <span aria-hidden="true" className="size-1.5 rounded-full bg-warning" />
                    <span className="font-semibold text-text">OEM</span> {narrow ? 'steps / wk' : 'active steps / week'}
                  </span>
                  <span className="flex items-center whitespace-nowrap" style={{ height: LOAD_STRIP_HEIGHT }}>
                    {narrow ? 'Activity load' : 'Activity load (served)'}
                  </span>
                </div>
                <div style={{ width: scale.totalWidthPx }} className="shrink-0">
                  <WeeklyCountRow scale={scale} counts={weeklyCounts} workflow="pdd" />
                  <WeeklyCountRow scale={scale} counts={weeklyCounts} workflow="oem" />
                  <ActivityLoadStrip scale={scale} counts={weeklyCounts} />
                </div>
                {hasStatusCol ? (
                  <div
                    className="sticky right-0 z-10 shrink-0 border-l border-border bg-surface-sunken"
                    style={{ width: BADGE_COL_WIDTH }}
                  />
                ) : null}
              </div>
            ) : null}
          </div>

          {/* body */}
          <div style={{ height: offsets.total, position: 'relative' }}>
            {/* grid + markers behind the rows, timeline region only */}
            <div
              className="pointer-events-none absolute top-0"
              style={{ left: LEFT_COL_WIDTH, width: scale.totalWidthPx, height: offsets.total }}
            >
              <GanttGridLines scale={scale} height={offsets.total} yearEndWeek={yearEndWeek} />
            </div>

            <LayoutGroup>
              {items.map((item) => {
                const vr = visualRows[item.index];
                if (!vr) return null;
                const top = item.start;
                const height = item.size;

                return (
                  <div
                    key={vr.key}
                    className="group/row absolute left-0 flex"
                    style={{ top, height, width: contentWidth }}
                    data-testid={vr.kind === 'project' ? 'gantt-project-row' : 'gantt-step-row'}
                    data-project-id={vr.project.project_id}
                  >
                    {/* left column (sticky) */}
                    <div
                      className={cn(
                        'sticky left-0 z-10 flex shrink-0 items-center gap-1 border-r border-b border-border bg-surface',
                        narrow ? 'px-1' : 'px-2',
                        vr.kind === 'step' && 'bg-surface-raised',
                      )}
                      style={{ width: LEFT_COL_WIDTH }}
                      data-testid="gantt-left-cell"
                    >
                      {vr.kind === 'project' && compact ? (
                        <ForestNameCell project={vr.project} />
                      ) : vr.kind === 'project' ? (
                        <ProjectLeftCell
                          project={vr.project}
                          compact={compact}
                          expanded={expandedIds.has(vr.project.project_id)}
                          focused={focusedId === vr.project.project_id}
                          animate={animate}
                          canWrite={canWrite}
                          canUnfreeze={canUnfreeze}
                          onToggleExpand={onToggleExpand}
                          onFreezeClick={onFreezeClick}
                          narrow={narrow}
                          onOpenDetails={openDetails}
                          extra={rowExtra}
                        />
                      ) : (
                        <>
                          <StepLeftCell step={vr.step} compact={compact} narrow={narrow} />
                          {showPinInputs ? <StepPinCell project={vr.project} step={vr.step} /> : null}
                        </>
                      )}
                    </div>

                    {/* timeline column */}
                    <div
                      className="relative shrink-0 border-b border-border/70 transition-colors group-hover/row:bg-primary-subtle/30"
                      style={{ width: scale.totalWidthPx }}
                    >
                      <BarLayer row={vr} scale={scale} height={height} animate={animate} fmt={weekText} compact={compact} />
                      {markUnplaced &&
                      vr.kind === 'step' &&
                      !vr.step.skipped &&
                      vr.step.planned_start_week == null &&
                      vr.step.actual_start_week == null ? (
                        <span
                          className="absolute left-2 top-1/2 -translate-y-1/2 whitespace-nowrap rounded-sm border border-dashed border-warning/60 bg-surface px-1.5 text-[0.625rem] font-semibold leading-4 text-warning-subtle-fg"
                          data-testid="gantt-step-unplaced"
                        >
                          Not placed in the active run
                        </span>
                      ) : null}
                    </div>

                    {/* badge column (sticky) — wide layout only; on the narrow
                        layout the flags are a row icon + the details dialog */}
                    {hasStatusCol ? (
                      <div
                        className="sticky right-0 z-10 flex shrink-0 items-center justify-end border-l border-b border-border bg-surface px-2"
                        style={{ width: BADGE_COL_WIDTH }}
                        data-testid="gantt-status-cell"
                      >
                        {vr.kind === 'project' ? (
                          <ProjectRowBadges project={vr.project} />
                        ) : (
                          <StepRowBadges step={vr.step} />
                        )}
                      </div>
                    ) : null}
                  </div>
                );
              })}
            </LayoutGroup>
          </div>

        </div>
      </div>
      <GanttProjectDetailsDialog
        project={detailsProject}
        open={detailsProject !== null}
        onOpenChange={(open) => {
          if (!open) setDetailsId(null);
        }}
        canWrite={canWrite && (detailsProject?.frozen !== true || canUnfreeze)}
        onFreezeClick={onFreezeClick}
        onCloseAutoFocus={restoreDetailsFocus}
      />
    </div>
  );
}

function BarLayer({
  row,
  scale,
  height,
  animate,
  fmt = formatPlanWeek,
  compact = false,
}: {
  fmt?: ((week: number) => string) | undefined;
  /** P40-T01 Forest view: the line only — no completion markers, and the
   *  spillover cue is the small chevron instead of the pill. */
  compact?: boolean;
  row: ReturnType<typeof buildVisualRows>[number];
  scale: WeekScale;
  height: number;
  animate: boolean;
}): React.JSX.Element {
  const years = usePlanYearLabels();
  const horizonYears = useHorizonYears();
  let group: React.ReactNode;
  // P51 (ADR 0062): the axis runs past W52, so bars after the year-end are
  // drawn in full and the server's spillover / left-out verdict is the badge in
  // the Status column. The right-edge marker remains only for work that still
  // runs past the axis' last week (clipped geometry).
  let spilloverMarker: React.ReactNode = null;
  if (row.kind === 'project') {
    const planned = plannedSpan(row.project.steps);
    const actual = actualSpan(row.project.steps);
    const plannedEndWeek = planned ? planned.endWeek : null;
    const delayedEndWeek =
      plannedEndWeek != null && row.project.delay_weeks > 0
        ? plannedEndWeek + row.project.delay_weeks
        : actual
          ? actual.endWeek
          : null;
    // P40-T01: one execution line, coloured per step segment.
    group = (
      <GanttProjectLine
        project={row.project}
        scale={scale}
        rowHeight={height}
        compact={compact}
        planned={planned}
        plannedEndWeek={plannedEndWeek}
        delayedEndWeek={delayedEndWeek}
        title={barTitle(row.project.project_name, planned, actual, fmt)}
        fmt={fmt}
      />
    );
    const p = row.project;
    const runsPastAxis =
      isPastScaleEnd(planned?.endWeek, scale) ||
      isPastScaleEnd(actual?.endWeek, scale) ||
      isPastScaleEnd(delayedEndWeek, scale) ||
      isPastScaleEnd(p.projected_end_week, scale);
    // P42 (ADR 0056): a project that does not count toward the year (queued P3,
    // P4 / Q) never "spills over" — it was never in this year's plan.
    if (p.counts_toward_year !== false && runsPastAxis) {
      spilloverMarker = (
        <GanttSpilloverMarker
          scale={scale}
          rowHeight={height}
          variant={compact ? 'chevron' : 'label'}
          title={
            p.left_out
              ? `${p.project_name}: not placed — ${beyondHorizonText(horizonYears)}`
              : p.projected_end_week != null
                ? `${p.project_name}: finishes ${fmt(p.projected_end_week)} (${formatWeekTitle(p.projected_end_week)}), spillover to ${years.spilloverYear}`
                : `${p.project_name}: spillover to ${years.spilloverYear}`
          }
        />
      );
    }
  } else {
    // P32-R04: shared with the Workflow page's per-project waterfall.
    group = <StepBarGraphic project={row.project} step={row.step} scale={scale} height={height} fmt={fmt} />;
  }

  // The two completion lines are per PROJECT row (DOMAIN_RULES "Expected vs
  // projected completion"); drawn after the bars so they sit on top.
  const markers =
    row.kind === 'project' && !compact ? (
      <GanttCompletionMarkers
        scale={scale}
        rowHeight={height}
        projectName={row.project.project_name}
        targetEndWeek={row.project.target_end_week}
        expectedEndWeek={row.project.expected_end_week}
        projectedEndWeek={row.project.projected_end_week}
        slipWeeks={row.project.slip_weeks}
      />
    ) : null;

  const svg = (
    <svg width={scale.totalWidthPx} height={height} className="block">
      <GanttHatchDefs
        slots={
          row.kind === 'project'
            ? actualSlots(row.project.steps)
            : [stepColor(row.step.step_id, row.step.sequence_order).slot]
        }
      />
      {group}
      {markers}
      {spilloverMarker}
    </svg>
  );

  if (row.kind === 'step' && animate) {
    return (
      <motion.div
        initial={{ opacity: 0, x: -6 }}
        animate={{ opacity: 1, x: 0 }}
        transition={SPRING}
        data-motion="true"
      >
        {svg}
      </motion.div>
    );
  }
  return <div data-motion="false">{svg}</div>;
}

function barTitle(
  label: string,
  planned: { startWeek: number; endWeek: number } | null,
  actual: { startWeek: number; endWeek: number } | null,
  fmt: (week: number) => string = formatPlanWeek,
): string {
  const parts = [label];
  if (planned) parts.push(`planned ${fmt(planned.startWeek)}–${fmt(planned.endWeek)}`);
  if (actual) parts.push(`actual ${fmt(actual.startWeek)}–${fmt(actual.endWeek)}`);
  return parts.join(' · ');
}

/**
 * P40-T01 Forest view: the project name and nothing else (owner ask), so many
 * projects fit. The full name is the tooltip; the row's line carries the rest.
 */
function ForestNameCell({ project }: { project: GanttProjectRow }): React.JSX.Element {
  return (
    <span
      className="block min-w-0 flex-1 truncate text-2xs font-semibold leading-none text-text"
      title={project.project_name}
      data-testid="gantt-forest-name"
    >
      {project.project_name}
    </span>
  );
}

function ProjectLeftCell({
  project,
  compact,
  expanded,
  focused,
  animate,
  canWrite,
  canUnfreeze,
  onToggleExpand,
  onFreezeClick,
  narrow = false,
  onOpenDetails,
  extra,
}: {
  extra?: ((project: GanttProjectRow) => React.ReactNode) | undefined;
  project: GanttProjectRow;
  compact: boolean;
  expanded: boolean;
  focused: boolean;
  animate: boolean;
  canWrite: boolean;
  canUnfreeze: boolean;
  onToggleExpand: (id: string) => void;
  onFreezeClick: (project: GanttProjectRow) => void;
  /** P19-R02: phone layout — name only; everything else is in the details dialog. */
  narrow?: boolean;
  onOpenDetails?: (projectId: string, trigger: HTMLElement | null) => void;
}): React.JSX.Element {
  const statuses = narrow ? projectStatusLabels(project) : [];
  return (
    <>
      {focused ? (
        animate ? (
          <motion.span
            layoutId="gantt-focus-accent"
            transition={SPRING}
            className="absolute left-0 top-0 h-full w-[3px] bg-primary"
            data-testid="gantt-focus-accent"
            data-motion="true"
            aria-hidden="true"
          />
        ) : (
          <span
            className="absolute left-0 top-0 h-full w-[3px] bg-primary"
            data-testid="gantt-focus-accent"
            data-motion="false"
            aria-hidden="true"
          />
        )
      ) : null}
      <button
        type="button"
        className="flex min-w-0 flex-1 items-center gap-1 rounded-sm py-1 text-left hover:bg-surface-raised"
        aria-expanded={expanded}
        aria-label={`${expanded ? 'Collapse' : 'Expand'} steps for ${project.project_name}`}
        onClick={() => onToggleExpand(project.project_id)}
      >
        {animate ? (
          <motion.span
            animate={{ rotate: expanded ? 90 : 0 }}
            transition={SPRING}
            className="shrink-0 text-text-muted"
          >
            <ChevronRight className="size-3.5" aria-hidden="true" />
          </motion.span>
        ) : (
          <span
            className="shrink-0 text-text-muted"
            style={{ transform: expanded ? 'rotate(90deg)' : undefined }}
          >
            <ChevronRight className="size-3.5" aria-hidden="true" />
          </span>
        )}
        <span className="min-w-0 flex-1">
          <span
            className={cn(
              'font-bold text-text',
              narrow ? 'line-clamp-2 break-words text-2xs leading-tight' : 'block truncate',
              !narrow && (compact ? 'text-2xs' : 'text-xs'),
            )}
            title={project.project_name}
          >
            {project.project_name}
          </span>
          {compact || narrow ? null : (
            <>
              {/* P13-T13: row meta — leader, external code, type, hub. */}
              <ProjectMetaLine project={project} />
              {/* P13-T13: served weeks, then the P12 VIP pin (ADR 0022) and the
                  served tracking status (ADR 0021). */}
              <span className="flex min-w-0 items-center gap-1 text-2xs text-text-muted">
                <RowWeeks project={project} />
                {project.is_vip ? <VipBadge className="px-1 py-px" /> : null}
                {project.multi_resource === true ? (
                  <MultiResourceBadge className="px-1 py-px" countsTowardYear={project.counts_toward_year} />
                ) : null}
                <TrackingStatusChip status={project.tracking_status} className="px-1 py-px" />
                {extra ? extra(project) : null}
              </span>
            </>
          )}
        </span>
      </button>
      {narrow ? (
        <button
          type="button"
          className="relative shrink-0 rounded-sm p-0.5 text-text-muted hover:bg-surface-raised hover:text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          aria-label={`Details for ${project.project_name}${statuses.length > 0 ? ` (status: ${statuses.join(', ')})` : ''}`}
          title={statuses.length > 0 ? `Details · ${statuses.join(', ')}` : 'Details'}
          onClick={(e) => onOpenDetails?.(project.project_id, e.currentTarget)}
          data-testid="gantt-row-details"
          data-project-id={project.project_id}
          data-flags={statuses.length}
        >
          <Info className="size-3.5" aria-hidden="true" />
          {statuses.length > 0 ? (
            <span
              aria-hidden="true"
              className="absolute right-0 top-0 size-1.5 rounded-full bg-warning ring-1 ring-surface"
              data-testid="gantt-row-flag-dot"
            />
          ) : null}
        </button>
      ) : (
        <>
      {/* P11 (ADR 0015): with Registration write this is a dropdown that moves the
          priority and recalculates; otherwise the read-only pill. It sits outside
          the expand button because a menu trigger cannot nest in a button. The
          flow itself is hosted by GanttPage's <PriorityMoveProvider>, so scrolling
          this virtualized row away never cancels a run being followed. */}
      {/* P57 (ADR 0067): Commercialized / Cancelled show "Not applicable", disabled. */}
      <PriorityMoveControl
        projectId={project.project_id}
        projectName={project.project_name}
        priority={project.priority}
        status={project.status}
        priorityApplicable={project.priority_applicable}
      />
      {/* Click-through to the Project Workspace (Surface #7) — a real link, so
          it works with middle-click / bookmarks. */}
      <Link
        to={`/projects/${project.project_id}`}
        className="shrink-0 rounded-sm p-1 text-text-muted hover:bg-surface-raised hover:text-primary"
        aria-label={`Open ${project.project_name} in the Project Workspace`}
        title="Open in Project Workspace"
      >
        <ArrowUpRight className="size-3.5" aria-hidden="true" />
      </Link>
      {canWrite && (!project.frozen || canUnfreeze) ? (
        <button
          type="button"
          className="shrink-0 rounded-sm p-1 text-text-muted hover:bg-surface-raised hover:text-text"
          aria-label={project.frozen ? `Unfreeze ${project.project_name}` : `Freeze ${project.project_name}`}
          title={project.frozen ? 'Unfreeze project' : 'Freeze project'}
          onClick={() => onFreezeClick(project)}
        >
          <Snowflake className="size-3.5" aria-hidden="true" />
        </button>
      ) : null}
        </>
      )}
    </>
  );
}
