import * as React from 'react';

import { usePlanYearLabels } from '@/lib/plan-clock';
import { formatPlanWeek, formatWeekWithYear } from '@/lib/format';
import type { WorkflowStepKind } from '@/types/enums';

import {
  barGeometry,
  delayConnectorGeometry,
  lastScaleWeek,
  weekToX,
  type WeekScale,
} from '../lib/gantt-coordinates';
import { stepHatchId, stepTint, type StepColor } from '../lib/step-colors';

/**
 * Domain component (`frontend-builder` SKILL — never sourced externally): the
 * Gantt bar set for one row.
 *
 * - **Solid bar** = planned (`planned_start_week` / `planned_end_week` from the
 *   active `ScheduleRun` snapshot).
 * - **Hatched bar** (45° SVG `<pattern>`) = actual + delay (`actual_*_week` from
 *   the live `ProjectWorkflowStep`, or the delayed project span).
 * - **Red connector** = delay magnitude, drawn from the planned end edge to the
 *   delayed end edge. The one place red shows a magnitude, not a status.
 *
 * - **Hollow bar** (P9, ADR 0007) = an `elapsed` step: books nobody, occupies
 *   calendar weeks. Outlined in the planned colour with a light, hatch-free
 *   fill so it reads as "time passes here" rather than "someone is booked".
 * - **No bar at all** = a `skipped` step (0-week lead time, or a lab step on
 *   a project without certification testing) — it occupies nothing.
 *
 * P40-T01 (owner ask 2026-11-17): with a `color` (the step's entry in
 * `lib/step-colors.ts`) the same four marks are drawn in the STEP's colour —
 * solid for the plan, a hatch of the step colour for actuals, a light tint
 * with a step-colour outline for an elapsed step, a dashed outline for a
 * frozen project. Without one, the original planned-blue / actual-amber.
 *
 * P62 (ADR 0071): with a `room`, a lab step's planned bar is drawn light (a
 * tint of the step colour, outlined) for the weeks it only occupies on the
 * path, and solid for the served room weeks (`room_start_week ..
 * room_end_week`) — the last weeks, which book a chamber. `room: 'none'` = the
 * run booked no room (light only).
 *
 * Every x / width here is `barGeometry(...)` / `delayConnectorGeometry(...)` of
 * server week numbers mapped through the week→pixel `scale`. No position is ever
 * computed by summing `duration_weeks`.
 */

export const GANTT_HATCH_PATTERN_ID = 'gantt-hatch-pattern';
/** P63 (ADR 0072): the muted neutral hatch of a passed-step marker. */
export const GANTT_PASSED_PATTERN_ID = 'gantt-passed-pattern';
/** Vertical sheen on planned bars (2026-10-01 Gantt polish) — lighter top edge. */
export const GANTT_PLANNED_GRADIENT_ID = 'gantt-planned-gradient';

/**
 * P40-T01: one hatch per step slot — stripes of the step colour over a light
 * tint of it, so an actual bar keeps its step's hue and still reads as
 * "hatched = actual". Only the slots a row draws are rendered.
 */
function StepHatchPattern({ slot }: { slot: number }): React.JSX.Element {
  const color = `var(--step-${String(slot)})`;
  return (
    <pattern
      id={stepHatchId(slot)}
      patternUnits="userSpaceOnUse"
      width={5}
      height={5}
      patternTransform="rotate(45)"
    >
      <rect width={5} height={5} fill={`hsl(${color} / 0.28)`} />
      <line x1={0} y1={0} x2={0} y2={5} stroke={`hsl(${color})`} strokeWidth={2} />
    </pattern>
  );
}

export function GanttHatchDefs({ slots = [] }: { slots?: readonly number[] } = {}): React.JSX.Element {
  return (
    <defs>
      {[...new Set(slots)].map((slot) => (
        <StepHatchPattern key={slot} slot={slot} />
      ))}
      <pattern
        id={GANTT_HATCH_PATTERN_ID}
        patternUnits="userSpaceOnUse"
        width={5}
        height={5}
        patternTransform="rotate(45)"
      >
        <rect width={5} height={5} fill="hsl(var(--color-gantt-actual) / 0.35)" />
        <line
          x1={0}
          y1={0}
          x2={0}
          y2={5}
          stroke="hsl(var(--color-gantt-actual-hatch))"
          strokeWidth={1.4}
        />
      </pattern>
      <pattern
        id={GANTT_PASSED_PATTERN_ID}
        patternUnits="userSpaceOnUse"
        width={3}
        height={3}
        patternTransform="rotate(45)"
      >
        {/* A path, not a rect: the bar tests count only bar rects. */}
        <path d="M0 0H3V3H0Z" fill="hsl(var(--color-surface-sunken))" />
        <line x1={0} y1={0} x2={0} y2={3} stroke="hsl(var(--color-text-subtle))" strokeWidth={1} />
      </pattern>
      <linearGradient id={GANTT_PLANNED_GRADIENT_ID} x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stopColor="hsl(var(--color-gantt-planned) / 0.78)" />
        <stop offset="100%" stopColor="hsl(var(--color-gantt-planned))" />
      </linearGradient>
    </defs>
  );
}

export interface GanttBarGroupProps {
  scale: WeekScale;
  /** Row top in px (within the timeline content coordinate space). */
  y: number;
  /** Row height in px. */
  rowHeight: number;
  planned: { startWeek: number; endWeek: number } | null;
  actual: { startWeek: number; endWeek: number } | null;
  /** Delayed end week (planned end + delay, or actual end). Drives the connector. */
  plannedEndWeek: number | null;
  delayedEndWeek: number | null;
  frozen: boolean;
  /** Accessible description shown as an SVG `<title>` on hover / to AT. */
  title: string;
  /** Slightly thinner bars for the compact step rows. */
  compact?: boolean;
  /** Step kind (ADR 0007) — `elapsed` renders hollow. Project rows omit it. */
  kind?: WorkflowStepKind | undefined;
  /** A skipped step renders no bar at all. */
  skipped?: boolean | undefined;
  /** P40-T01: the step's colour (`stepColor(step_id)`); omitted = the
   *  original planned / actual palette. */
  color?: StepColor | undefined;
  /** P62: a lab step's served room weeks (inclusive), or 'none' (h = 0). Omitted = not a lab split. */
  room?: { startWeek: number; endWeek: number } | 'none' | undefined;
}

export function GanttBarGroup({
  scale,
  y,
  rowHeight,
  planned,
  actual,
  plannedEndWeek,
  delayedEndWeek,
  frozen,
  title,
  compact = false,
  kind,
  skipped = false,
  color,
  room,
}: GanttBarGroupProps): React.JSX.Element | null {
  if (skipped) return null;
  const elapsed = kind === 'elapsed';
  const plannedGeom = planned ? barGeometry(planned.startWeek, planned.endWeek, scale) : null;
  const actualGeom = actual ? barGeometry(actual.startWeek, actual.endWeek, scale) : null;
  const connector = delayConnectorGeometry(plannedEndWeek, delayedEndWeek, scale);
  // P62: a lab bar split into "in the lab" (light) and "room booked" (solid).
  const roomSplit = room !== undefined && !elapsed;
  const roomGeom = room !== undefined && room !== 'none' ? barGeometry(room.startWeek, room.endWeek, scale) : null;

  if (!plannedGeom && !actualGeom) return null;

  const barH = compact ? 10 : 18;
  const radius = barH / 2;
  // Week-range label inside wide planned bars (project rows only).
  // A clipped bar also carries the spillover pill at its right end, so it needs
  // room for both before the label is drawn.
  const labelRoom = 96 + (plannedGeom?.continuesPastEnd ? SPILLOVER_PILL_WIDTH + 8 : 0);
  const showLabel = !compact && !elapsed && plannedGeom !== null && plannedGeom.width >= labelRoom && planned !== null;
  const plannedY = y + (rowHeight - barH) / 2 - (actualGeom ? 3 : 0);
  const actualY = y + (rowHeight - barH) / 2 + (plannedGeom ? 4 : 0);
  const connectorY = y + rowHeight / 2;

  return (
    <g>
      <title>{title}</title>
      {plannedGeom ? (
        <rect
          x={plannedGeom.x}
          y={plannedY}
          width={plannedGeom.width}
          height={barH}
          rx={radius}
          data-bar={elapsed ? 'elapsed' : 'planned'}
          data-step-slot={color?.slot}
          className="gantt-bar-grow"
          data-room-split={roomSplit ? (room === 'none' ? 'none' : 'held') : undefined}
          fill={
            color
              ? elapsed
                ? stepTint(color, 0.16)
                : roomSplit
                  ? stepTint(color, 0.22)
                  : color.fill
              : elapsed
                ? 'hsl(var(--color-gantt-planned) / 0.12)'
                : frozen
                  ? 'hsl(var(--color-gantt-planned-frozen))'
                  : `url(#${GANTT_PLANNED_GRADIENT_ID})`
          }
          stroke={
            color
              ? elapsed || roomSplit
                ? frozen
                  ? 'hsl(var(--color-text))'
                  : color.fill
                : frozen
                  ? 'hsl(var(--color-text))'
                  : 'none'
              : elapsed
                ? 'hsl(var(--color-gantt-planned))'
                : frozen
                  ? 'hsl(var(--color-gantt-planned))'
                  : 'none'
          }
          strokeWidth={elapsed || frozen ? 1.5 : roomSplit ? 1 : 0}
          strokeDasharray={frozen ? '3 2' : undefined}
        />
      ) : null}
      {plannedGeom && roomGeom ? (
        <rect
          x={roomGeom.x}
          y={plannedY}
          width={roomGeom.width}
          height={barH}
          rx={radius}
          data-bar="room"
          className="gantt-bar-grow"
          fill={color ? color.fill : `url(#${GANTT_PLANNED_GRADIENT_ID})`}
          pointerEvents="none"
        />
      ) : null}
      {actualGeom ? (
        <rect
          x={actualGeom.x}
          y={actualY}
          width={actualGeom.width}
          height={barH}
          rx={radius}
          data-bar="actual"
          className="gantt-bar-grow"
          fill={`url(#${color ? stepHatchId(color.slot) : GANTT_HATCH_PATTERN_ID})`}
          stroke={color ? color.fill : 'hsl(var(--color-gantt-actual-hatch))'}
          strokeWidth={1}
        />
      ) : null}
      {showLabel && plannedGeom && planned ? (
        <text
          x={plannedGeom.x + 10}
          y={plannedY + barH / 2}
          dominantBaseline="central"
          fontSize={10}
          fontWeight={700}
          fill={color ? color.ink : 'white'}
          pointerEvents="none"
          className="gantt-bar-label tabular-nums"
        >
          {`${formatPlanWeek(planned.startWeek)} – ${formatPlanWeek(planned.endWeek)}`}
        </text>
      ) : null}
      {!compact && plannedGeom?.startsBeforeOrigin && planned ? (
        <text
          x={plannedGeom.x + 4}
          y={plannedY - 2}
          fontSize={9}
          fontWeight={600}
          fill="hsl(var(--color-text-muted))"
          pointerEvents="none"
          data-testid="gantt-started-before"
          className="tabular-nums"
        >
          {`started ${formatWeekWithYear(planned.startWeek)}`}
        </text>
      ) : null}
      {connector ? (
        <g>
          <line
            x1={connector.x}
            y1={connectorY}
            x2={connector.x + connector.width}
            y2={connectorY}
            stroke="hsl(var(--color-gantt-delay))"
            strokeWidth={2}
          />
          <path
            d={`M ${String(connector.x + connector.width - 5)} ${String(connectorY - 3)} L ${String(
              connector.x + connector.width,
            )} ${String(connectorY)} L ${String(connector.x + connector.width - 5)} ${String(
              connectorY + 3,
            )} Z`}
            fill="hsl(var(--color-gantt-delay))"
          />
        </g>
      ) : null}
    </g>
  );
}

/** Width of a passed-step marker, in px (a fixed tick — never a week span). */
export const PASSED_MARKER_WIDTH = 6;

/**
 * P63 (ADR 0072, API_CONTRACT_P63 §2): a PASSED step — a Not Started step the
 * project has already moved beyond. Its run row is zero-length (planned start
 * = end = the marker week), so it is drawn as a small muted hatched tick at
 * the LEFT edge of the marker week, never as a 1-week bar. Nothing is drawn
 * when the marker week is off the axis. `label` names it for AT and on hover.
 */
export function PassedStepMarker({
  markerWeek,
  scale,
  rowHeight,
  label,
}: {
  markerWeek: number | null;
  scale: WeekScale;
  rowHeight: number;
  label: string;
}): React.JSX.Element | null {
  if (markerWeek == null || markerWeek < scale.originWeek || markerWeek > lastScaleWeek(scale)) return null;
  const h = Math.min(12, rowHeight - 4);
  const w = Math.min(PASSED_MARKER_WIDTH, scale.weekWidthPx);
  const x = weekToX(markerWeek, scale);
  const y = (rowHeight - h) / 2;
  return (
    <g role="img" aria-label={label} data-testid="gantt-passed-marker" data-week={markerWeek}>
      <title>{label}</title>
      <rect
        x={x}
        y={y}
        width={w}
        height={h}
        rx={1.5}
        data-bar="passed"
        fill={`url(#${GANTT_PASSED_PATTERN_ID})`}
        stroke="hsl(var(--color-text-subtle))"
        strokeWidth={1}
        strokeDasharray="2 1.5"
      />
    </g>
  );
}

/** Width of the project-row "Spillover → 2027" pill, in px. */
export const SPILLOVER_PILL_WIDTH = 92;

export interface GanttSpilloverMarkerProps {
  scale: WeekScale;
  rowHeight: number;
  /** `label` = project row pill ("Spillover → 2027"); `chevron` = compact step-row cue. */
  variant: 'label' | 'chevron';
  /** Accessible description (SVG `<title>`). */
  title: string;
}

/**
 * The spillover indicator at the axis' right edge (ADR 0024, client ask
 * 2026-10-13): the timeline ends at W52, and a row whose work continues past it
 * — or which the server flags `spillover` / `left_out` — carries this marker
 * instead of W53+ columns. Warning-subtle token pair (contrast-checked), amber
 * year-end stroke, text + shape so colour is never the only signal.
 */
export function GanttSpilloverMarker({
  scale,
  rowHeight,
  variant,
  title,
}: GanttSpilloverMarkerProps): React.JSX.Element {
  const years = usePlanYearLabels();
  const edge = scale.totalWidthPx;
  if (variant === 'chevron') {
    const cy = rowHeight / 2;
    return (
      <g data-testid="gantt-step-spillover" role="img" aria-label={title}>
        <title>{title}</title>
        <path
          d={`M ${String(edge - 9)} ${String(cy - 5)} L ${String(edge - 2)} ${String(cy)} L ${String(edge - 9)} ${String(cy + 5)} Z`}
          fill="hsl(var(--color-gantt-marker-year))"
        />
      </g>
    );
  }
  const h = 16;
  const x = edge - SPILLOVER_PILL_WIDTH - 2;
  const y = (rowHeight - h) / 2;
  return (
    <g data-testid="gantt-spillover-marker" role="img" aria-label={title}>
      <title>{title}</title>
      <rect
        x={x}
        y={y}
        width={SPILLOVER_PILL_WIDTH}
        height={h}
        rx={h / 2}
        fill="hsl(var(--color-warning-subtle))"
        stroke="hsl(var(--color-gantt-marker-year))"
        strokeWidth={1}
      />
      <text
        x={x + SPILLOVER_PILL_WIDTH / 2}
        y={y + h / 2}
        textAnchor="middle"
        dominantBaseline="central"
        fontSize={9}
        fontWeight={700}
        fill="hsl(var(--color-warning-subtle-fg))"
        pointerEvents="none"
      >
        {`Spillover → ${years.spilloverYear}`}
      </text>
    </g>
  );
}
