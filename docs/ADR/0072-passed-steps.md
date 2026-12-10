# ADR 0072 — Passed steps: a not-started step behind the project's furthest started step is not scheduled

- **Status:** **Accepted** (2026-11-25, owner answers of 2026-11-25 to "Coffee TF-2" and "Passed
  steps"). DOMAIN_RULES "Passed steps (ADR 0072)" carries the binding text R63-1 … R63-8 and I68.
- **Amends:** DOMAIN_RULES "How progress feeds a schedule run" (a new first case), R35-4 / I34 (one
  exception: a current-step move resets an excluded / skipped step after the new current step), the
  module rule "Current step (owner, 2026-11-17)" in `services/register_steps.py`, I25 (remaining
  of a passed step is 0), I12 (a passed step counts as complete).
- **Does not change:** any project whose started steps are a prefix of its applicable steps (the
  normal case), frozen projects, Cancelled / Commercialized projects, the effort split, the lead
  times, gaps, lab hold weeks.

## Context

Hosted 2026-11-25 (run v321). The owner reported "Coffee and vending cooler combo" (26-S0596-14,
PDD, A, P1, VIP, Romania): TF-2 drawn from W41 '26 to W15 '27.

Audit trail:

1. Before 18 Nov: B–J Done (W34–W40), TF-2 (PDD-K) In Progress since W41, 50 %.
2. 18 Nov: TF-2 and TF-3 excluded (Register).
3. 19 Nov: current step moved back to Feasibility (PDD-B). The reset made B In Progress and C–J
   Not Started, but **skipped the excluded TF-2** (R35-4 / I34: exclusion never writes progress).
4. 23 Nov: TF-2 and TF-3 included again. TF-2 came back In Progress, started W41.
5. The scheduler keeps `actual_start_week = 41` and puts the tail after TF-1 (W65–W66), so TF-2
   spans W41–W67, 27 weeks.

A scan of all 376 hosted projects found ~35 more with a started step (In Progress / Done) after a
Not Started applicable step. Most are steps brought back by settings changes after the project
had already moved on (Pr. Pr / TF-2 re-applicable after P58 / P62 / template applies; PDD-D
"Final Technical Brief" not recorded). Example: 11 SAF projects In Progress in Commercialization
with Pr. Pr and TF-2 Not Started; the plan books those two steps in 2027 and moves the end to
2027 W35–W42 (spans of 31–54 weeks on a 1-week Commercialization).

## Decision (owner 2026-11-25)

1. **Passed steps (owner: "Treat as passed").** For a progress-tracked, non-frozen project, a
   non-skipped step X that is Not Started is *passed* when some started step S (In Progress,
   Blocked or Done) comes after it in workflow order **and** S's planned start offset in the
   project's own unconstrained timeline (its own lengths and gaps) is at or after X's planned end
   (amended at P63-T02; see DOMAIN_RULES R63-1).
   The project has already moved beyond X. The offset test keeps genuinely parallel steps
   (negative gaps) from being passed: in hosted category B, TF-1 and Pr. Pr overlap
   Certification, so a started Pr. Pr must not pass Certification. A passed step books nothing, never
   gates a successor and has no remaining effort. No hosted data is rewritten; the step shows on
   the Gantt as "Passed (not recorded)". Recording progress on it later works as today.
2. **Current-step reset covers excluded steps.** Moving the current step back resets every step
   after it to Not Started, including excluded / skipped ones. Otherwise a later re-include brings
   back progress that is ahead of the project's current step (the TF-2 case).
3. **One-off data fix (owner: "Reset TF-2 to Not Started").** 26-S0596-14 / PDD-K goes back to
   Not Started (audited). This is the only hosted progress row written.

## Consequences

- The 11 SAF projects and the others finish from where they really are; within-year counts rise.
- A user who marks a later step In Progress by mistake makes the earlier steps "passed". The Gantt
  label makes that visible, and moving the current step back (rule 2) undoes it.
- Steps that may run in parallel by a negative gap are never passed by each other (offset test).
  Hosted B today: start offsets H 0, I 0, J 2, K 3 with a 4-week H, so J and K start before H
  ends and pass neither H nor I.
- OQ #126 asks the owner to confirm that a recorded later step means the earlier ones were done
  or dropped in practice.
