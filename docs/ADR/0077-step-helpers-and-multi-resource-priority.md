# ADR 0077 — Extra engineers on a step, and multi-resource projects schedule first

- **Status:** **Accepted** (owner, 2026-12-18): "for multiple resources (leader) we want that we can
  add the engineer for any particular step, also choose in which step we want to include the
  engineer and also for how many weeks or many days, and also if a project is given multiple
  resources it gets highest priority so in scheduling it will be done first". Owner answers the same
  day:
  - the helper **speeds up the step** (design steps only); the step waits until the helper is free;
    days count as days / 5 of a week;
  - a multi-resource project schedules **like a VIP**: ahead of every non-VIP project, keeping band
    and rank order among themselves.
- **Amends:** DOMAIN_RULES "Scheduling order" key 2, "Booking rules" / "Leader team (ADR 0075)" R66-5
  for a step with helpers, I1 as it reads helpers.
- **Does not change:** the leader team (ADR 0075), the frozen key, the counts-toward-year key (1a),
  VIP itself. A project with no team and no helper is scheduled exactly as before.

## Decision

1. **Step helper.** On one design step of a project, an Admin or Super Admin may add one or more
   **helpers**: an engineer and an amount of their time, in **weeks** (1..104) or **days** (1..520).
   The amount is stored as days (`help_days`, weeks × 5) plus the unit it was typed in, for display.
   A helper must be active and must not already be on the project's leader team. The same engineer
   can help on several steps of a project, at most once per step.
2. **Speed.** A helper with FTE `h` working `n` days contributes `h × n/5` weeks of effort. The
   helper works from the step's first week, next to the leaders. The step's span `D` is the smallest
   whole number of weeks for which
   `F × D + Σ_helpers h × min(D, n/5) ≥ d`
   where `d` is the step's remaining effort and `F` the leader team's FTE (ADR 0075). Exact
   decimals. With no helper this is `ceil(d / F)`, today's rule.
3. **Booking.** Each helper is booked, whole weeks, for the first `ceil(min(D, n/5))` weeks of the
   step. The step starts at the first week where every leader member is free for `D` weeks **and**
   every helper is free for their booked weeks (I1). So the step waits for a busy helper. A helper
   booked for part of a week (for example 3 days) is booked for that whole week.
4. **Multi-resource.** A project is **multi-resource** when it has a leader team of 2 or more, or at
   least one helper on a step that still has work to do. Scheduling key 2 becomes
   `is_vip OR multi_resource` descending: such a project walks with the VIP group, ahead of every
   non-VIP project. Keys 1 (frozen) and 1a (counts toward the year) still come first. Inside the
   group, band and rank order apply as for VIP. The project shows a "Multi-resource" badge that
   says it schedules first.
5. **Editing.** Helpers are edited on the project page (Edit form → "Step helpers", and the
   Workspace step list), by whoever may edit the project's details. The same base conflict check,
   audit (`project.update`, old and new helpers) and recalc-on-save apply.
6. **Fixed rows.** Frozen, Done and pinned rows ignore helpers (their weeks are fixed). An In
   Progress tail uses the helpers on its remaining effort, from the current week.
7. **What-if, plan import, CP-SAT.** The What-if and the plan import strip helpers, as they strip
   teams (ADR 0075). CP-SAT sends helper projects through the greedy fallback (`_needs_greedy`), as
   it does for teams. CP-SAT is still not activated (OQ #10).

Binding text: DOMAIN_RULES "Step helpers and multi-resource priority (ADR 0077)", R68-1 … R68-12,
I73.

## Consequences

- **Hosted plans move on the next recalculation.** Every project that already has a leader team of 2
  or more becomes multi-resource and jumps ahead of non-VIP projects. No stored row is rewritten,
  but the schedule changes. The owner must be told before deploy.
- A helper who is heavily booked can make a step **later**, because the step waits for them. The
  planner sees this in the preview after Save.
- Load: a helper's booked weeks count in Capacity, Planning resource load and engineer status like
  any design booking.
