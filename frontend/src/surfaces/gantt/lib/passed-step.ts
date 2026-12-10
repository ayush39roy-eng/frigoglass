/**
 * P63 (ADR 0072, DOMAIN_RULES R63-1…R63-3, API_CONTRACT_P63 §2): copy for a
 * PASSED step — a Not Started step the project has already moved beyond. The
 * flag is the served `GanttStepRow.passed`; it is never derived here (I9).
 * Its run row is a zero-length marker (planned start = end = the marker week),
 * so no week count is ever shown for it.
 */

/** Status word, the same text the exports use (R63-3). */
export const PASSED_STATUS_LABEL = 'Passed (not recorded)';

/** Row text / tooltip. */
export const PASSED_STEP_TEXT = `${PASSED_STATUS_LABEL} — the project has already moved past this step`;

/** Short word for the step row's week cell and status chip. */
export const PASSED_SHORT_LABEL = 'Passed';
