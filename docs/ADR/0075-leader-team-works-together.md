# ADR 0075 — A project's leaders work together as a team

- **Status:** **Accepted** (owner, 2026-12-13): "if 3 leaders are applied to 1 project so it takes
  1 third time and all the leader first complete that project and then move to next project
  according to the priority"; "i want it to have the edit on the project page only like other".
  The owner's answers:
  - "Step is 3x faster"
  - "Remove [week ranges], all work together"
  - "In the project's Edit form, anyone who can edit the project"
  - "Remove % of time"
- **Supersedes:** ADR 0074 (several leaders by week range), apart from its storage table and the
  CP-SAT fallback path, which this ADR reuses. It also closes OQ #128: there is no % of time.
- **Amends:** DOMAIN_RULES "Booking rules", and I1 as it applies to a team. Each team member
  still works on one design step at a time, at full time.

## Decision

1. A project has a **leader team** of 1..8 distinct engineers, in order. The first is the **main
   leader**: `leader_engineer_id`, which every list, filter, picker and the What-if read. A team of
   one is today's single leader, so nothing changes for it.
2. There are no week ranges and no % of time. Every member works on the project's design steps
   together for the whole project.
3. **Booking.** A design step with effort `d` and team members of FTE `f1..fk` takes
   `ceil(d / Σ fi)` weeks, so three 1.0-FTE leaders do a 6-week step in 2. It starts at the first
   week where **every** member is free (I1) and supplying for the whole span. All members are
   booked for all those weeks. They then move on to their next project in priority order, through
   the usual greedy walk.
4. **Editing.** The team is edited in the project's normal **Edit** form, as a multi-select
   "Leaders" field that replaces the single "Leader" field. Whoever may edit the project's
   details (Admin and Super Admin) may change it. It uses the same field-conflict check, audit and
   recalculation as the other fields. The separate Super-Admin-only "Leaders" section and
   `PUT /projects/{id}/leaders` go away.
5. **Hosted data.** The leader schedules saved since 2026-12-10 are converted into a team by a
   migration:
   - It keeps the distinct engineers, in order of their `from_week`.
   - The project's current `leader_engineer_id` moves to the front if it is in the list.
   - Week ranges and `time_pct` are dropped, on the owner's instruction to remove them.

Binding text: DOMAIN_RULES "Leader team (ADR 0075)", R66-1 … R66-10, I71.

## Implementation note (P66-T02, engine, 2026-12-13)

- `ProjectInput.leader_team: tuple[str, ...] = ()` replaces `leader_schedule`. A team holds 2..8
  distinct ids, and its first id equals `leader_engineer_id`. Any other non-empty shape is a
  `ValueError` at input validation. An empty team is left out of the canonical/hashed input, so
  every pre-P66 hash and golden file is unchanged.
- **Rate.** `F` is the exact sum of the present members' FTE, counting only members with
  FTE > 0. It is the plan's stretch FTE (`workflow.leader_fte_of` returns a `Fraction`). So
  `span = ceil(d / F)` and an In Progress tail is `ceil(rem / F)`, through the ADR 0032 path.
  Frozen rows are never stretched (I10).
- **Booking.** Greedy books every booked member (`scheduling.leaders.LeaderTeam`). A searched
  step starts at the first week where all of them are free and supplying (R38-1,
  `EngineerInput.inactive_weeks`) for the whole span. Fixed rows (frozen, Done, pin, tail) book
  every member regardless of conflict.
- **Rows.** `StepSchedule.leader_team` is `((engineer_id, fte), ...)` of the booked members, or
  `None` when fewer than two are booked. `assigned_engineer_id` is the first booked member.
- **Member rules.** A member with FTE ≤ 0 is not booked. If no member has FTE > 0, a non-frozen
  project with design work left is a `data_error`. If no member is in the input, the result is
  `LEFT_OUT no_leader`.
- **CP-SAT.** Team projects keep the greedy fallback through `_needs_greedy`. The known
  limitation carries forward: a lower-priority team project is walked before the model, so a
  higher-priority single-leader project can wait for it in CP-SAT only (pinned by a test).
- **Invariant.** I71 (`_check_i71_leader_team`) replaces the I70 checks. I1 reads every listed
  member.
- **Demand (R66-9).** `demand.compute_remaining_design_demand_by_engineer` and
  `leaders.member_effort_shares` split demand and row load by `fte / F`. They use `d / k` for
  frozen, Done and pinned rows.
- **What-if and plan import.** Both strip teams (`without_leader_teams`). Monte Carlo keeps
  the team.
