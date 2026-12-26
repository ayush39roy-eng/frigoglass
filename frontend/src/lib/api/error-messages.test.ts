import { describe, expect, it } from 'vitest';

import { ApiError, parseApiError } from './client';
import {
  apiErrorMessage,
  CHECK_IN_RATE_LIMITED_MESSAGE,
  checkInRateLimitedMessage,
  flattenDetail,
} from './error-messages';

describe('apiErrorMessage — codes, not detail text', () => {
  it('maps every P9-T03 code to readable copy', () => {
    for (const code of ['BAD_STEP_SET', 'KIND_IN_USE', 'STAGE_INCONSISTENT', 'STAGE_SKIPPED', 'WORKFLOW_CHANGE_WITH_PROGRESS', 'NOT_AUTHOR', 'EDIT_LOCKED', 'RUN_IN_PROGRESS']) {
      const msg = apiErrorMessage(new ApiError(422, 'x', 'raw server text', code), 'fallback');
      expect(msg).not.toBe('fallback');
      // STAGE_INCONSISTENT deliberately appends the server's field errors.
      if (code !== 'STAGE_INCONSISTENT') expect(msg).not.toContain('raw server text');
    }
    expect(apiErrorMessage(new ApiError(409, 'x', undefined, 'RUN_IN_PROGRESS'), 'f')).toMatch(/already running/);
  });
  it('P14 codes read as clear messages: PREVIEW_STALE, PREVIEW_TIMEOUT, SOLVER_UNAVAILABLE', () => {
    expect(apiErrorMessage(new ApiError(409, 'x', 'raw', 'PREVIEW_STALE'), 'f')).toMatch(/nothing was applied/);
    expect(apiErrorMessage(new ApiError(503, 'x', 'raw', 'PREVIEW_TIMEOUT'), 'f')).toMatch(/took too long/);
    expect(apiErrorMessage(new ApiError(503, 'x', 'raw', 'SOLVER_UNAVAILABLE'), 'f')).toMatch(/scheduler is unavailable/);
  });
  it('P67 (ADR 0076): RANK_OUTSIDE_BAND prefers the server detail (it names the range), else readable copy', () => {
    expect(
      apiErrorMessage(new ApiError(422, 'x', 'That rank is outside P2. P2 ranks are 33–60.', 'RANK_OUTSIDE_BAND'), 'f'),
    ).toBe('That rank is outside P2. P2 ranks are 33–60.');
    expect(apiErrorMessage(new ApiError(422, 'x', undefined, 'RANK_OUTSIDE_BAND'), 'f')).toMatch(
      /outside this project's priority band/,
    );
    expect(apiErrorMessage(new ApiError(422, 'x', 'raw', 'RANK_AND_HUB_RANK'), 'f')).toBe(
      'Give one rank only. Reload the page and try again.',
    );
  });
  it('P36-R03: 503 BAND_RANK_BUSY reads as the contract §5 copy', () => {
    expect(apiErrorMessage(new ApiError(503, 'x', 'raw', 'BAND_RANK_BUSY', 5), 'f')).toBe(
      'Another priority change is being saved. Please try again in a moment.',
    );
  });

  it('appends field errors for STAGE_INCONSISTENT', () => {
    const detail = JSON.stringify([{ loc: ['body', 'actual_end_week'], msg: 'required when Done', type: 'value_error' }]);
    expect(apiErrorMessage(new ApiError(422, 'x', detail, 'STAGE_INCONSISTENT'), 'f')).toBe(
      'These progress values contradict each other. actual_end_week: required when Done',
    );
  });
  it('falls back to detail, then fallback; non-ApiError uses fallback', () => {
    expect(apiErrorMessage(new ApiError(500, 'x', 'boom'), 'f')).toBe('boom');
    expect(apiErrorMessage(new ApiError(500, 'x'), 'f')).toBe('f');
    expect(apiErrorMessage(new Error('x'), 'f')).toBe('f');
    expect(flattenDetail('plain')).toBe('plain');
  });
});

describe('P9-R02 codes (P9-R03)', () => {
  it('PROJECT_FROZEN carries the ruling-3 instruction', () => {
    expect(apiErrorMessage(new ApiError(409, 'x', 'frozen', 'PROJECT_FROZEN'), 'f')).toBe(
      'This project is frozen. Unfreeze on the Gantt to record stage progress.',
    );
  });

  it('check-in 429 (P12-R04) has its own copy, Retry-After-aware, never the comment copy', () => {
    expect(checkInRateLimitedMessage(4)).toBe('Too many check-ins in a row — wait 4 s and submit again.');
    expect(checkInRateLimitedMessage(0)).toBe('Too many check-ins in a row — wait 1 s and submit again.');
    expect(checkInRateLimitedMessage(undefined)).toBe(CHECK_IN_RATE_LIMITED_MESSAGE);
    expect(CHECK_IN_RATE_LIMITED_MESSAGE).toBe('Too many check-ins in a row — wait a few seconds and submit again.');
    expect(checkInRateLimitedMessage(4)).not.toMatch(/comment/i);
  });

  it('429 reads "Try again in N s" from Retry-After, and degrades without it', () => {
    expect(apiErrorMessage(new ApiError(429, 'x', 'slow', 'RATE_LIMITED', 7), 'f')).toBe(
      "You're commenting too fast. Try again in 7 s.",
    );
    expect(apiErrorMessage(new ApiError(429, 'x', 'slow', 'RATE_LIMITED'), 'f')).toBe(
      "You're commenting too fast. Try again in a minute.",
    );
    // A 429 from a proxy with no code still gets friendly copy.
    expect(apiErrorMessage(new ApiError(429, 'x'), 'f')).toBe("You're commenting too fast. Try again in a minute.");
  });

  it('parseApiError reads a delta-seconds Retry-After and ignores an HTTP-date', async () => {
    const body = JSON.stringify({ detail: 'slow', code: 'RATE_LIMITED' });
    const seconds = await parseApiError(new Response(body, { status: 429, headers: { 'Retry-After': '12' } }));
    expect(seconds.retryAfterSeconds).toBe(12);
    expect(seconds.code).toBe('RATE_LIMITED');
    const dated = await parseApiError(
      new Response(body, { status: 429, headers: { 'Retry-After': 'Wed, 21 Oct 2026 07:28:00 GMT' } }),
    );
    expect(dated.retryAfterSeconds).toBeUndefined();
  });
});
