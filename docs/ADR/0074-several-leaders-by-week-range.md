# ADR 0074 — Several leaders on a project, by week range (handover)

- **Status:** **Accepted** (owner, 2026-12-10: "assign multiple leader to a project that can be
  controlled by the superadmin"; answer "Date range (handover)"; "no efficiency"; "we assume he is
  giving 100% time").
- **Amends:** DOMAIN_RULES "Booking rules": a design step books the leader **covering each week**
  of its span, instead of one fixed leader. `ScheduleRun` rows record the leader per span segment.
- **Does not change:** I1 (one engineer, one design step per week, at full time), the FTE stretch
  (ADR 0032), and every project without a leader schedule. The "% of time" share is stored and
  shown but **not scheduled** (OQ #128); it is the later ~1.5-day change to I1.

## Decision

1. A Super Admin can give a project a **leader schedule**: an ordered list of
   `{engineer, from_week, to_week | open, time_pct}`. Week ranges don't overlap (handover). Gaps
   are allowed.
2. A project **without** a schedule behaves exactly as today. Its single `leader_engineer_id` leads
   every week.
3. With a schedule, the scheduler books, for each week of a design step's span, the leader whose
   range covers that week. A step may cross a handover. The span grows week by week using the
   covering leader's FTE, until the effort is done. With one leader this is exactly
   `ceil(d / fte)`. Weeks no leader covers can't host design work.
4. `leader_engineer_id` stays as the project's **current leader**, which every list, filter and
   picker reads. The server sets it, when the schedule is saved, to the leader covering the current
   week (else the next one to start, else the last one).

Binding text: DOMAIN_RULES "Several leaders by week range (ADR 0074)", R65-1 … R65-10, I70.

## Implementation note (P65-T02, algorithm-engineer, 2026-12-10)

- **CP-SAT path.** CP-SAT does not model a project with a leader schedule. `cp_sat._needs_greedy` sends such a project to the shared greedy walk, which runs on the shared resource state before the model is built, the same documented path as a Blocked hold. The model sees the bookings as fixed background occupancy.
  - Consequence: in CP-SAT, a scheduled project is walked ahead of every modelled project, whatever its priority. Greedy == CP-SAT therefore holds for these projects whenever no higher-priority modelled project competes for the same engineer-weeks; it does in every P65 golden.
  - A per-week-leader CP-SAT model (start → span and per-week-engineer options as optional intervals) is a possible later refinement.
- **Engine input for "supplies at w" (R65-5).** `EngineerInput.inactive_weeks` holds absolute inclusive ranges `(a, b | None)`. It is read only for projects with a schedule and omitted from the canonical hash when empty.
- **Fixed placements** (frozen, Done, pins, In Progress tails) book `leader(w)` whenever a row covers the week, whatever that leader's FTE or activity.
  - A tail grows by the usable weeks' FTE (`LeaderTimeline.fixed_end`).
  - `no_leader` on a row means an occupied week ≥ the consumed-from week has no covering row.
