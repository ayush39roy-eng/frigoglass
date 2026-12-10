/**
 * Plain text for a Timeline step row (moved out of `gantt-chart.tsx` in
 * P32-R02 so the step-row components can share it). Served fields only.
 */

import { formatPlanWeek, formatWeek } from '@/lib/format';

import type { GanttStepRow } from '../api/types';
import { PASSED_STEP_TEXT } from './passed-step';
import { durationSourceSuffix } from './step-duration-source';
import { gapChipText } from './step-gap';
import { calendarRangePhrase, workWeeksPhrase } from './step-weeks-copy';

/**
 * P20 (ADR 0032): the step bar's hover text names both figures — the bar is
 * CALENDAR weeks (served planned weeks, verbatim) and `duration_weeks` is WORK
 * weeks — e.g. "Prototype build · planned W10–W17 on the calendar · 4 wks of
 * work at 0.5 FTE". The suffix needs the served `span_fte`, which is null
 * for unstretched steps and for callers without GANTT write on the hub (OQ #8).
 */
export function stepBarTitle(
  s: GanttStepRow,
  planned: { startWeek: number; endWeek: number } | null,
  actual: { startWeek: number; endWeek: number } | null,
  /** P32-R04: week text (default `formatPlanWeek`; the Workflow waterfall names next year's weeks). */
  fmt: (week: number) => string = formatPlanWeek,
): string {
  // P63 (ADR 0072): a passed step is a 0-length marker — no weeks of work,
  // no planned range, no room; only the marker week the project moved past it.
  if (s.passed) return passedStepTitle(s);
  const parts = [s.step_name];
  if (planned) parts.push(`planned ${calendarRangePhrase(planned.startWeek, planned.endWeek, fmt)}`);
  // P33 (ADR 0048): the template gap copied to the project, served signed.
  const gap = gapChipText(s.gap_weeks);
  if (gap !== null && !s.skipped) parts.push(`template gap: ${gap}`);
  // P30 (ADR 0041) / P33: name where the served duration comes from (own client effort figure).
  if (s.duration_weeks !== null && !s.skipped) {
    parts.push(`${workWeeksPhrase(s.kind, s.duration_weeks, s.span_fte ?? null)}${durationSourceSuffix(s)}`);
  }
  if (actual) parts.push(`actual ${fmt(actual.startWeek)}–${fmt(actual.endWeek)}`);
  const room = roomPhrase(s);
  if (room !== null) parts.push(room);
  const leaders = leaderSegmentsPhrase(s, fmt);
  if (leaders !== null) parts.push(leaders);
  // P65 (R65-9): a frozen / fixed row covering a week no leader covers.
  if (s.no_leader) parts.push(NO_LEADER_WEEKS_TEXT);
  return parts.join(' · ');
}

/** P65 (ADR 0074, R65-9): hover text for the served `no_leader` flag. */
export const NO_LEADER_WEEKS_TEXT = 'No leader in some weeks';

/**
 * P65 (ADR 0074, R65-8): a design step that crosses a leader handover names
 * each leader's weeks — "Leader: Anna (W10–W14), Ben (W15–W18)". Served
 * `leader_segments` only; null when there are none (one leader).
 */
export function leaderSegmentsPhrase(
  s: Pick<GanttStepRow, 'leader_segments'>,
  fmt: (week: number) => string = formatPlanWeek,
): string | null {
  const segs = s.leader_segments;
  if (!segs || segs.length === 0) return null;
  const items = segs.map((g) => {
    const range = g.from_week === g.to_week ? fmt(g.from_week) : `${fmt(g.from_week)}–${fmt(g.to_week)}`;
    return `${g.engineer_name} (${range})`;
  });
  return `Leader: ${items.join(', ')}`;
}

/**
 * P62 (ADR 0071, API_CONTRACT_P62 §5): which weeks of a lab step book the
 * chamber — "Room booked W73 '27" / "Room booked W72 '27–W73 '27", or "no room"
 * when the run booked none (`lab_hold_weeks` 0). Served fields only; null on a
 * non-lab, skipped or unplaced row.
 */
export function roomPhrase(s: GanttStepRow): string | null {
  if (s.kind !== 'lab' || s.skipped) return null;
  if (s.room_start_week !== null && s.room_end_week !== null) {
    return s.room_start_week === s.room_end_week
      ? `Room booked ${formatWeek(s.room_start_week)}`
      : `Room booked ${formatWeek(s.room_start_week)}–${formatWeek(s.room_end_week)}`;
  }
  return s.lab_hold_weeks === 0 ? 'no room' : null;
}

/**
 * P63 (ADR 0072, API_CONTRACT_P63 §2): a passed step's hover text — "Prototype
 * build · Passed (not recorded) — the project has already moved past this step
 * · marker W41 '26". The marker week is the served `planned_start_week`
 * (= `planned_end_week`); no week count is named.
 */
export function passedStepTitle(s: GanttStepRow): string {
  const parts = [s.step_name, PASSED_STEP_TEXT];
  if (s.planned_start_week != null) parts.push(`marker ${formatWeek(s.planned_start_week)}`);
  return parts.join(' · ');
}
