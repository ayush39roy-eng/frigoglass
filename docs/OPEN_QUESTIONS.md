# Open Questions

Numbered. Each entry: the question, why it matters, what we're assuming until answered, and who
must answer it. These go to the client before P1 starts.

**Status note (2026-08-29):** The project owner has directed the team to proceed past P0 on the
stated default assumptions below rather than block on formal client sign-off, with the explicit
understanding that these are revisited once real answers arrive. See the `docs/MEMORY.md` entry
for this decision. Questions #2, #3, #5 additionally now have ADRs (`docs/ADR/0002`, `0003`,
`0004`) recording the provisional decision and what changes if the eventual answer differs.
Question #8 (GDPR) remains hard-blocking for P4-T08 specifically — provisional-proceed does not
apply to it, since it requires an actual DPO determination, not an engineering default.

---

### 1. Are the 14 steps strictly sequential, or is there a real precedence DAG with parallel branches?

**Why it matters:** Determines whether the scheduler models a simple chain (current
`docs/DOMAIN_RULES.md` Invariant I3) or needs a general precedence graph — a materially different
implementation in P2.

**Assuming until answered:** Strictly sequential, per Invariant I3.

**Who must answer:** Client (product/process owner).

**Update 2026-09-27:** the client has said *some* steps can run in parallel and asked for an
option to set which. ADR 0009 makes precedence a configurable DAG (Workflow Settings, Super Admin)
with the strict chain as the seeded default. Still open: which pairs Frigoglass actually wants
parallel by default — see #17.

---

### 2. Should FTE gate scheduling throughput? (0.5 FTE = half-speed, or half the available weeks?)

**Why it matters:** The prototype has a known defect here — Capacity Planning reports FTE-scaled
capacity but the scheduler ignores FTE entirely. This is a real behavioural divergence, not just
cosmetic.

**Assuming until answered:** FTE is not applied in scheduling (matches prototype defect #1 in
DOMAIN_RULES.md), pending an ADR either way.

**Who must answer:** Client + orchestrator (needs an ADR regardless of the answer).

**Answered 2026-10-21 (owner):** "0.5 FTE represents half speed." A design step led by an
engineer with FTE `f` takes `duration / f` elapsed weeks (4 weeks at 0.5 FTE = 8 weeks), rounded
up to whole weeks per step. The engineer still does one step at a time. Lab, elapsed and skipped
steps, frozen projects and Done steps are not stretched. An In Progress tail stretches its
remaining effort. FTE ≤ 0 is a data error. Load stays in effort weeks, so booked % is comparable
with the FTE-scaled capacity. ADR 0032 records this and supersedes ADR 0002 (P20).

---

### 3. Do chamber `efficiency` and `weeks_per_chamber` constrain booking, or are they reporting-only?

**Why it matters:** Prototype defect #2 — these fields are currently display-only; only `max`
concurrent gates booking. If they should constrain booking, the booking rule in DOMAIN_RULES.md
changes.

**Assuming until answered:** Reporting-only, matching current prototype behaviour.

**Who must answer:** Client (capacity planning process owner).

**Update 2026-09-27:** answered by the client workbook for the *capacity supply* side — platform
count × efficiency × (52 − holidays − maintenance − breakdown − calibration) is the chamber's yearly
lab-week capacity (ADR 0008, `docs/CLIENT_FORMULAS.md` §2.2). `weeks_per_chamber` is retired.
Whether downtime/efficiency should also gate week-level *booking* remains open (ADR 0002/0003
booking behaviour unchanged).

---

### 4. Working calendars per hub — Greek, Indian and Romanian holidays differ substantially.

**Why it matters:** Week-based scheduling assumes uniform working weeks. Real holiday calendars
would shift effective capacity per hub per week.

**Assuming until answered:** No holiday calendar adjustment; all hubs use uniform 7-day/week
buckets for v1.

**Who must answer:** Client (HR/hub leads per region).

**Update 2026-09-27:** the client workbook supplies per-hub calendars (weekdays per week, national
holiday / medical / casual / annual leave days) and uses them for yearly capacity (ADR 0008). They
are now a `HubWorkCalendar` table feeding the Capacity surface. They still do not shift individual
week buckets in the scheduler.

---

### 5. Should delay propagate into downstream steps, or stay a terminal adjustment?

**Why it matters:** Prototype defect #3 — delay is currently applied once at the end
(`end + delay <= 52`) rather than pushed into downstream step start times. This changes whether a
delayed step pushes out every subsequent step in the same project.

**Assuming until answered:** Delay stays a terminal adjustment, matching current prototype
behaviour, pending an ADR either way.

**Who must answer:** Client + workflow-auditor (needs an ADR regardless of the answer).

---

### 6. What is the real horizon — the Gantt shows 2026–2027 but the logic caps at 78 weeks?

**Why it matters:** `HORIZON_WEEKS = 78` (~1.5 years) is shorter than a 2026–2027 display range
would imply (~104 weeks). Projects that would complete in year 2 under a longer horizon are
currently marked `LEFT_OUT`.

**Assuming until answered:** `HORIZON_WEEKS = 78`, per DOMAIN_RULES.md, exactly as extracted from
the prototype.

**Who must answer:** Client (portfolio planning owner).

---

### 7. Excel import/export contract — is the existing spreadsheet the system of record during transition?

**Why it matters:** Determines whether P5 (versioning/exports) needs a full round-trip-compatible
Excel format, or a one-way export only, and whether there's a cutover date after which the
spreadsheet is retired.

**Assuming until answered:** One-way export only (CSV/XLSX), no round-trip import contract, for v1.

**Who must answer:** Client (portfolio manager / IT).

---

### 8. GDPR: is per-engineer utilization personal data on EU employees (Greece, Romania)?

**Why it matters:** If yes, per-engineer utilization views/exports need a lawful basis, may require
DPO approval and works council consultation before P4 (design system + six surfaces) ships anything
showing named-engineer load.

**Scope extension (2026-09-08, Project Workspace / P8):** the same determination now also governs
(a) the display-only named engineer on the Project Workspace Progress panel, and (b) `@mention`
notifications and comment authorship, which attach an identified employee to a project record and
its activity feed. The withholding pattern from P3-T09 / P4-T08 applies to all of these until the
DPO signs off. **This is blocking for P8-T03's comment/@mention/named-engineer parts** as well as
for P4.

**Assuming until answered:** Treated as personal data requiring protection (encrypted at rest where
applicable, access-controlled, audit-logged) until the DPO confirms otherwise. **This is blocking
for P4 and for P8.**

**Who must answer:** Frigoglass DPO, with works council consultation as needed.

**Note (2026-10-21, P19-R01, security-auditor finding S19-I1):** since ADR 0032 a design step of a
part-time leader books `ceil(duration / fte)` calendar weeks. `GanttStepRow.span_fte` is withheld
from every caller who may not edit the step's timing, but that is defence in depth, not
confidentiality: every Gantt reader (Executive Viewer, Portfolio Manager, an Engineer on own
assignments) is served `start_week`, `end_week` and `duration_weeks`, and
`(end − start + 1) ÷ duration_weeks` reveals a leader's approximate FTE, i.e. part-time status. This
is recorded as an **accepted owner risk under ADR 0028** (per-engineer data is an owner residual
risk pending the DPO), not a block. If the DPO rules that part-time status must be hidden from
non-planners, withholding `span_fte` is not enough: the Gantt would also need to stop serving the
calendar span or the work weeks of design steps to those roles.

---

### 9. Which IdP, and can we get an app registration?

**Why it matters:** OIDC SSO integration (P6) is blocked without a concrete IdP target and app
registration/client credentials. `docs/PROJECT_AND_STACK.md` assumes Microsoft Entra ID with
Keycloak as fallback, but this needs confirmation and access before P6 can start.

**Assuming until answered:** Microsoft Entra ID as primary target; Keycloak as local/dev fallback
only.

**Who must answer:** Client IT/security team.

---

### 10. Should CP-SAT's optimizer be allowed to drop a schedulable P1 project entirely to lift other projects within-year?

**Why it matters:** Under ADR 0005's provisional objective (`band_weight × within_year`, summed over
outcomes), CP-SAT can score a P1 project exactly 0 whether it schedules it or not once that project
cannot finish within the year under any solver's contention profile — so reclaiming its engineer/
chamber capacity to lift other projects into within-year is a strict objective gain, not a bug.
Confirmed live on the real 46-project seed dataset: CP-SAT returns `left_out=True, steps=()` for
project `26-00201` (P1, category A, hub PD-India, customer Coca-Cola, hard-gated on "Customer
certification at risk (Coke/Pepsi)") while the greedy scheduler schedules the same project (all 14
steps booked, completing week 58, `spillover=True`). Both are invariant-clean (0 violations,
I1–I10) and both are correct implementations of their respective algorithms — this is ADR 0005
working exactly as specified, not a port bug. But "the optimizer silently produces zero scheduled
steps for a customer-certification-at-risk P1" is a materially different, more concerning UX than
greedy's "scheduled but late," and reaches an actual user for the first time in P4-T07 (Capacity
Planning's "Auto-assign," the first feature that would expose a CP-SAT-optimized schedule).
Identified by `algorithm-engineer` (P2-T07), reconfirmed by `rpd-orchestrator` and independently
re-derived and adjudicated by `workflow-auditor` (P2-T10) — see the P2-T07/T08/T10 `docs/MEMORY.md`
entries for full detail.

**Assuming until answered:** No change to ADR 0005's objective for P2 (already gated and closed).
This question is **blocking specifically for P4-T07** (Auto-assign), not for any task before it —
CP-SAT must not be wired into a user-facing "Auto-assign" action until this is resolved. Options on
the table, per P2-T07's review: (a) accept the behaviour, surfaced clearly in the UI (e.g. an
explicit "left out" reason distinguishing "infeasible" from "deprioritized for portfolio gain"); (b)
add a secondary objective term that still rewards scheduling high-priority-band projects even when
they land in spillover; (c) a soft or hard constraint that frozen/P1 (or hard-gated) projects are
always scheduled when feasible, even at the cost of the primary within-year objective. Whichever way
this is answered, it supersedes ADR 0005 via a new ADR — ADR 0005 itself documents this exact class
of outcome as a known, provisional consequence pending client resolution.

**Who must answer:** Client (portfolio/commercial owner — this is fundamentally "is it acceptable for
the system to deprioritize a customer-certification-at-risk P1 project for portfolio-level gain,
and if not, how should the trade-off be made instead").

---

## Added 2026-09-27 — from the client formula workbook and the feature requests of that day

### 11. Prioritization matrix — band rule vs the deck's own example

**Why it matters:** The deck (slide 4) scores an example project 103 weighted points and labels it
"Priority 1". Under the band rule we implement (`normalised_pct = weighted / 1400 × 100`; ≥70 → P1,
≥55 → P2, ≥40 → P3), 103 points is 7% → P4. Either the example is a stale mock-up or the bands are
meant on a different scale (e.g. raw points, or only the dimensions actually scored).

**Assuming until answered:** The 70/55/40 percentage bands as implemented (P4-T04), hard gates
override to P1.

**Who must answer:** Client (portfolio owner).

### 12. Which per-project design/lab man-week figure drives load?

**Why it matters:** `Final RPD` holds two different per-category numbers — the process-derived sum
of lead times (design 22/18/8/4, lab 12/10/6/1) and a hand-entered "Man Weeks/Project" (design
19/15/4/3, lab 16/14/10/2) — and the capacity pivot's per-project values match neither (e.g. Greece
A+ = 30), so the source sheet enters them per project.

**Assuming until answered:** The schedule and the "process-derived" load use the lead-time table;
an optional per-project `estimated_design_weeks` / `estimated_lab_weeks` feeds a second "Estimated"
column, exactly as the workbook shows both side by side.

**Who must answer:** Client (RPD process owner).

### 13. Design-time formula for B and C categories

**Why it matters:** The A+/A design-time formula counts Marketing Brief (A) and Pr. Pr (J); the B and
C formulas omit them although both are 1 week for B and C. Either B/C projects genuinely need no
engineer for those weeks, or the formula is inconsistent.

**Assuming until answered:** A and J are engineer-booked design steps for every category
(ADR 0007). Impact if wrong: 2 man-weeks per B project, 1 per C.

**Who must answer:** Client.

### 14. OEM workflow — which steps book an engineer, a chamber, or nothing?

**Why it matters:** The OEM lead-time rows have no design/lab split formula.

**Assuming until answered:** By analogous name — design = OEM-A, B, D, G, I, J, K, M; lab = OEM-E,
H; elapsed = OEM-C, F, L, N (ADR 0007). Also assumed: OEM categories rank after C in scheduling
order (`A+ → A → B → C → A-OEM → B-OEM → C-OEM`).

**Who must answer:** Client (OEM programme owner).

### 15. Lab consumption per project-week

**Why it matters:** The prototype charged 0.5 chamber-units per project-week; the client's load is a
plain sum of lab weeks against platform-weeks of supply.

**Assuming until answered:** 1.0 platform-week per project-week (ADR 0007). Capacity numbers on the
surface change accordingly.

**Who must answer:** Client (lab manager).

### 16. Workbook inconsistencies to confirm as errors

`docs/CLIENT_FORMULAS.md` §2.4 lists them: Greece/Romania lab-load cells summing design weeks;
Greece/Romania using India's remaining-year fraction; India dividing medical leave by 5 but other
leave by 6; India lab holidays 13/5 with 6 weekdays; current week 15 vs 17 in one workbook. Also, every chamber uses 13/5 = 2.6 holiday weeks while Greece's engineer calendar has 12 national-holiday days (12/5 = 2.4). Under ADR 0008 chamber holiday weeks come from the region's calendar, so Greece lab capacity is 73.34 (workbook 72.96) and India 188.30 (workbook 186.22); found by workflow-auditor at the P9 gate.

**Assuming until answered:** All are errors; ADR 0008's normalised formulas apply.

**Who must answer:** Client (workbook owner — "Gahlot Sachin" per the cell comments).

### 17. Which workflow steps should be parallel by default?

**Assuming until answered:** Strict chain seeded; the client configures pairs on Workflow Settings.
Likely candidates from the step semantics: Certification (H) ∥ TF-1 (I) / Pr. Pr (J); Online CAPEX
approval (G) ∥ Proof of Concept (F). A per-project override of the DAG is not offered.

**Who must answer:** Client (RPD process owner).

### 18. Super Admin vs Admin

**Assuming until answered:** Super Admin = every right, sole manager of admin roles and Workflow
Settings; Admin = the existing matrix row plus read on Workflow Settings (ADR 0010).

**Who must answer:** Client IT / application owner.

### 19. "Expected completion" on the Gantt

**Why it matters:** The client asked for two lines per project — "expected completion" and "will be
completed" — in different colours.

**Assuming until answered:** *Expected* = the project's entered target end week (`Project End Date
- LATEST` in the charter; `target_end_week`, editable on Registration and the Workspace), falling
back to the unconstrained process-derived finish (start + critical path of lead times, ignoring
resource contention) when no target is entered. *Will be completed* = the active run's projected
finish (`last_step_end + delay`, ADR 0004). Both are served by the API, never computed in the
browser (I16).

**Who must answer:** Client — confirm the fallback and whether they want a calendar date rather than
a week number.

### 20. Current week

**Why it matters:** `CURRENT_WEEK = 31` is a constant; the workbook uses 15 (India) and 17
(Greece/Romania) in the same file. A live system should derive the current ISO week from the date.

**Assuming until answered:** One global `CURRENT_WEEK`, still a configured constant for v1.

**Who must answer:** Client + orchestrator (an ADR is needed either way before it becomes live).

### 21. Safety certification

**Why it matters:** The workbook counts "Safety Certification Required" per project and has an
empty "Safety Time" column. It is unclear whether safety certification adds lead time, needs a
separate resource, or is a flag only.

**Assuming until answered:** Flag only; no scheduling effect.

**Who must answer:** Client (certification lead).

### 22. Charter fields not yet in Project Registration

Product Type (ICM/HA/VF/CF/Other), Requesting Department, Plant/OEM, Part of "IMPACT", Marketing
Brief Yes/No, Testing Required (POC/Performance/Energy/Comparison/Reliability), Project Status
"Cancelled" and "Delayed".

**Assuming until answered:** `Cancelled` is added as a non-schedulable status now (cheap, clearly
needed); the rest wait for the client to say which are required at registration.

**Who must answer:** Client (portfolio manager).

## Added 2026-09-30 — from the project owner's access-control and "Ask the agent" request

### 23. External LLM API for "Ask the agent" — Groq, for now

**Why it matters:** this application is delivered on-premise, behind Frigoglass's corporate
network, explicitly not a SaaS product (`CLAUDE.md`). "Ask the agent" (ADR 0014) sends a
redacted context (never financial fields, never real engineer names) about one project to Groq, a
third-party, US-hosted inference API, to answer a free-text question. That is a real departure
from the on-premise posture, even with the redaction — the question and the non-financial context
still leave the corporate network.

**Assuming until answered:** built and enabled for the dev/demo environment now, at the project
owner's explicit instruction ("we can use groq api key for that now"). Ships **off** (503
`AGENT_UNAVAILABLE`) unless `RPD_GROQ_API_KEY` is explicitly configured, so no environment calls
out to Groq unless someone deliberately turns it on. Not assumed to be the production default.

**Who must answer:** the client (whoever owns the on-premise/data-residency posture — likely IT
security, the same audience as OQ #9). Is Groq (or any third-party API) acceptable for production,
or does "Ask the agent" need a self-hosted/on-premise model instead once it ships for real users.

## Added 2026-10-09 — from the client's change requests (priority move, booked %, On Hold)

### 24. Should edits other than priority also recalculate automatically?

**Why it matters:** ADR 0015 makes a priority move recalculate the timeline at once, as asked.
Every other input edit still only marks the plan stale until someone presses Recalculate (ADR
0006). That covers stage progress, status, category, leader and Workflow Settings. Two rules for
similar edits may surprise users.

**Assuming until answered:** only priority recalculates by itself.

**Who must answer:** the client (portfolio owner). Should status, category or leader changes also
recalculate by themselves? Stage progress is updated often, so it would trigger many runs.

### 25. What does "booked %" mean, and are 85 % / 100 % the right "near full" / "full" lines?

**Why it matters:** "Europe design booked 90 percent and lab 50 percent" can be read three ways:
- (a) **Planned work ÷ capacity** — what ADR 0016 builds. It is the inverse of the workbook's
  completion %, and can go above 100 % when over-booked.
- (b) **Share of the calendar the scheduler has already filled** — engineer-weeks and
  chamber-weeks booked in the active plan ÷ weeks available. This cannot go above 100 %.
- (c) **An input**: only 90 % of Europe's design time and 50 % of its lab time is available to
  R&D, because the rest is reserved for other work. The planner should then treat that capacity as
  full at those levels.

Reading (c) would change capacity, and possibly booking. (a) and (b) are reporting only.

**Assuming until answered:** (a), with near full from 85 % and full from 100 %. Thresholds are
constants (`domain_constants.BOOKING_NEAR_FULL_PCT`, `BOOKING_FULL_PCT`).

**Who must answer:** the client (whoever sent the 90 % / 50 % example). Is it a reading or a
setting? If a setting, is it per area or per hub, and should the scheduler respect it?

### 26. Area grouping — is OEM part of India?

**Why it matters:** ADR 0016 groups hubs by lab region:
- **Europe:** R&D-Greece and PD-Romania.
- **India:** R&D-India, PD-India, OEM-HCK and OEM-Seltek.

The OEM hubs land in India only because their testing uses India's chambers (DOMAIN_RULES lab-
region table). The workbook gives OEM hubs no design capacity. Their design load would therefore
raise India's design booked % with no matching capacity.

**Assuming until answered:** OEM is part of India.

**Who must answer:** the client. Should OEM be its own area, or be left out of the design figure?
Are there more areas coming (China, Indonesia, …)?

### 27. Dashboard "On Hold" tile — stage holds only, or also projects with status On Hold?

**Why it matters:** ADR 0017 relabels "Blocked" as "On Hold". The app already has a project
*status* "On Hold", which takes the whole project out of the plan. The Dashboard tile, formerly
"Blocked", counts projects held at a stage that are still in the plan. Projects with status On Hold
are listed separately as paused.

**Assuming until answered:** the tile counts stage holds only. Its caption reads "In the plan,
waiting at a stage".

**Who must answer:** the client. Should one "On Hold" number include both?

## Added 2026-10-10 — from the client's second change batch (Kanban, Gantt drag, hub filter, live tracking, VIP)

### 28. Priority board — does order *inside* a column matter?

**Answered 2026-10-10 by the project owner:** "do whatever suits" → column = priority, order inside a column by score (ADR 0018 as written).

**Why it matters:** ADR 0018 lets a planner drag a card between P1/P2/P3/P4/Q. Inside a column,
cards are sorted by weighted score. The scheduler has no manual rank within a priority, so dragging
a card up inside P2 would mean nothing.

**Assuming until answered:** column = priority only; order inside a column is by score.

**Who must answer:** the client. Do they want to rank projects inside P1 by hand (which would make
that rank a new scheduling input)?

### 29. Gantt drag — should it recalculate immediately?

**Answered 2026-10-10 by the project owner:** "calculate straight away" → ADR 0019 as written; rapid drags coalesce into one follow-up run (ADR 0023).

**Why it matters:** ADR 0019 makes a dragged step duration or start recalculate the whole timeline
straight away (like a priority move), so other projects can shift. The alternative is to drag
several steps and press "Recalculate" once.

**Assuming until answered:** recalculate on each drop (greedy), with "deferred" when a run is
already in flight.

**Who must answer:** the client. Also: should a dragged duration be visible to the hub that owns
the lead-time table as a deviation report?

### 30. Weekly check-in — a fixed weekly recalculation?

**Answered 2026-10-10 by the project owner:** "recalculate and do whatever you think is best" → each check-in batch recalculates, with one coalesced follow-up run (ADR 0023); no fixed weekly cron needed.

**Why it matters:** ADR 0021 keeps a check-in as "mark stale" (no run per submission). Planners
press Recalculate. A fixed weekly run (e.g. Monday 12:00 after check-ins close) would keep the
plan live without anyone pressing a button.

**Assuming until answered:** no automatic weekly run.

**Who must answer:** the client — and which weekday/time the check-in window closes.

### 31. "The project itself should move through it" — auto-advance?

**Answered 2026-10-10 (owner delegated):** no automatic stage advance; the plan itself moves forward on every run and missed reports show as Due/Overdue with "per plan" progress (ADR 0023 §5). Reopen if the client wants auto-advance.

**Why it matters:** we show "per plan" progress next to the reported % when nobody has checked in,
but we never write it into the stage, because a stage marked Done becomes fixed history (I11). The
other reading is that stages should auto-advance (start / complete) at week close when no engineer
reports.

**Assuming until answered:** display only; no auto-advance.

**Who must answer:** the client. If auto-advance is wanted: after how many missed weeks, and should
it ever mark a stage Done on its own?

### 32. VIP projects — curated, automatic, or both?

**Why it matters:** ADR 0022 shows pinned projects first, then fills to 15 by priority and score.
"Critical" might instead be a list leadership picks by hand, per year.

**Assuming until answered:** pins plus automatic fill; any Hub Planner (own hub) or Portfolio
Manager may pin; a pin is not per year.

**Who must answer:** the client. Who decides a VIP, is the list per year, 10 or 15, and should VIP
projects be scheduled ahead of others in the same priority?

### 33. Check-in reminders — in-app only, or email too?

**Answered 2026-10-10 (owner delegated):** in-app only for now (ADR 0023 §6); email still needs Frigoglass IT's SMTP relay.

**Why it matters:** the app shows a due count and Overdue chips. Email reminders need the
corporate SMTP relay (not configured on-premise yet).

**Assuming until answered:** in-app only.

**Who must answer:** Frigoglass IT (SMTP relay) and the client (reminder day/time).

### 34. Plant and Requesting Department — where does the data come from?

**Why it matters:** the client's mock-up "All active registered projects" table and its
"Project Registered By Plant" and "Requested By" charts use a project's **Plant** (Multiplant, SAF,
IND, ROM, OEM, Egypt…) and its **Requesting Department** (Central Procurement Group, Marketing/Sales,
Central R&D…). Neither is in our model, and the 2026 workbook import does not store Plant (MEMORY
2026-10-13 "Not mapped").

**Assuming until answered:** both columns are hidden. We do not invent values.

**Who must answer:** the client. Is Plant the workbook's "Plant" column, and is Requesting Dept a
fixed list? Should both become required fields on Project Registration?

### 35. Matrix financial columns — ROI, payback, annual RM savings: which formulas?

**Why it matters:** the mock-up Matrix shows ROI `(Margin 3Y − CapEx) / CapEx`, Payback
`CapEx / avg annual margin` and Annual RM savings `Vol × RM/unit`. We store `capex_keur` and
`rm_savings_keur`, but not volume, RM/unit or a 3-year margin. RM Category and Component Group are
not stored either.

**Assuming until answered:** columns not shown.

**Who must answer:** the client. Confirm the formulas and the source columns (the
"RM Saving.xlsx" in their old app).

### 36. "Apply & Save All", global undo, and saved baselines

**Why it matters:** their old app staged every edit in the browser and saved in one batch, with
named baselines to revert to. Ours saves each change on the server immediately, with an audit
record, and recalculates.

**Assuming until answered:** keep immediate saves. Versions & History lists schedule runs and
scenario versions read-only.

**Who must answer:** the client. Do they need named baselines with a one-click revert of the whole
portfolio?

### 37. Gantt 2026–2027 two-year view

**Why it matters:** the mock-up has a "2026-2027" toggle. On 2026-10-13 the client asked for the
52-week year only (ADR 0024).

**Assuming until answered:** 52 weeks only.

**Who must answer:** the client.

### 38. Delete project, Excel import with merge, Weeks/Days, Manage Tabs, AI question bar

**Why it matters:** these all appear in the old app.
- **Deletion:** destroys audit history.
- **Import:** needs a merge policy.
- **Days:** needs the man-days-per-week factor. The mock-up implies about 5.0, for example
  291 wks ≈ 1457 days.
- **Manage Tabs:** per-user tab renaming conflicts with RBAC-driven navigation.
- **AI question bar:** portfolio-wide questions go beyond the per-project "Ask the agent".

**Assuming until answered:** none built. "Days" uses 5 days/week once confirmed.

**Who must answer:** the client.

**OQ #8 addendum (2026-10-19, P13 gate):** P13 withholds leader names unless the viewer is the
leader. It still serves `leader_engineer_id`, so Portfolio Manager, Hub Planner and Admin can map
an id to a name through `GET /engineers`. Registration already allows this. The DPO should confirm
whether showing leader names to these roles, as the client's mock-up does, is acceptable. If it is,
withholding can be relaxed for them.

### 39. VIP board: areas and meaning of highlights *(2026-10-19, P14, ADR 0027) — ANSWERED 2026-10-19: yellow = VIP; areas are Greece / India / Romania (ADR 0027 amendment)*

We built VIP as three areas, one per slide sent: **OEM** (OEM-HCK, OEM-Seltek), **Europe**
(R&D-Greece, PD-Romania) and **India** (PD-India, R&D-India). Please confirm:

1. Is that the grouping you mean by "2–3 VIP per hub", or do you want one tile per hub (six)?
2. Does a yellow highlight on the slide mean "VIP"? We show highlighted items with an accent and
   all other items plainly.
3. Many items are themes, not one project. Examples are "IC2-40 Coke Certification", "Family
   Fridge" and "ERX 3.0". We linked an item to a project only where the name clearly matched. Who
   should maintain these links? Today that is Portfolio Manager and Admin.

### 40. Freezing a project that never started *(2026-10-19, P14-T03 finding S2, non-blocking)*

Freeze locks a project's dates from a user-entered start week. Today an **In Queue** project can be
frozen at a week in the past. 26INN004 was frozen at W3, which makes it "finish" at W9 and count
as completing within the year, although no work has started. Should freezing be allowed only for
projects that have actually started (In Development or later), or should a past start week be
rejected?

**Also for the client, an observation:** the Capacity "remaining" booked % divides the full-year
load by the remaining weeks' capacity only (ADR 0016). At W42 this reads about 520 %. That is the
agreed formula. Please confirm this is how you want to read it.

**OQ #8 — RESOLVED FOR BUILDING (2026-10-19):** the owner, relaying the client, confirmed per-engineer
utilization and leader names may be used ("it is not a problem"). ADR 0028 enables them. The
DPO / works council confirmation is kept as an accepted residual risk and is no longer blocking.

### 41. Prioritization weights total 295, not 300 *(2026-10-19, P16, ADR 0029, non-blocking)*

With 3-Year Volume at 25 and CAPEX at 15, and every other weight unchanged (ROI keeps 25), the total
is **295**, not the 300 the client expects. The scoring is scaled to 100 whatever the total, so
nothing breaks. Which dimension should carry the missing 5 points (for example New Models 15 → 20,
or ROI 25 → 30)? Or is 295 acceptable?

### 42. Pipeline total: Cancelled projects, and where Spillover / Unregistered come from *(2026-10-20, P17, ADR 0030, non-blocking)*

The Dashboard total now counts every project. Two things the client should confirm.
(a) Should `Cancelled` projects count in the total? The client's 239 lists no cancelled projects;
our real-2026 seed has 29, so the total is 253.
(b) The client workbook we seeded has no carry-over or registration-date column, so the seed sets
`reg_year = 2026`, `carry_over = false` for every project and the row shows Spillover 0 / New 253 /
Unregistered 0. Where do their 76 spillover and 3 unregistered come from (a column in their
workbook, or a rule such as "request date before the plan year")? Until answered the owner can
set `carry_over` and `reg_year` on Project Registration.

### 43. What-if planner: how a hypothetical project gets a leader, and whether added designers take over existing work *(2026-10-20, P18, ADR 0031, non-blocking)*

The scheduler needs a leader per project. For a hypothetical project (and for the projects of a
removed designer) the engine picks, deterministically, the eligible designer of the hub with the
fewest led design-weeks per FTE (ties by id). Added designers start at zero, so they absorb the new
projects. Existing projects are not rebalanced onto added designers. Should "add a designer" also
take some existing projects off an overloaded leader? Until answered it does not (the effect of a
designer is then a lower bound for the existing portfolio).

### 44. What-if planner: defaults for a hypothetical project *(2026-10-20, P18, ADR 0031, non-blocking)*

A hypothetical project defaults to status `In Queue` and priority `P3` when the caller gives neither
a priority nor a score. A score (0..100) maps to a priority with the DOMAIN_RULES bands. Hard gates
are not modelled, so a hypothetical project is never forced to P1. Is `P3` the right default, and
should what-if projects be able to carry hard gates?

### 45. What-if planner: which capacity basis and what "below full" means *(2026-10-20, P18, ADR 0031, non-blocking)*

The instant formulas compare the lead-time demand of every schedulable project (the same Sum of
durations as I6/I7, including work already done) with year capacity (or remaining capacity, a
parameter), exactly as the Capacity surface does. "Stays below BOOKING_FULL_PCT" means the served
booked % is strictly less than 100 (status not `full`). Is year or remaining the basis the client
wants the headline recommendation on, and should the target be configurable (for example below 85)?
Both are parameters of the engine; the default is year and 100.

### 46. What-if planner: chamber downtime and the new-chamber norm *(2026-10-20, P18, ADR 0031, non-blocking)*

Downtime does not gate chamber booking (DOMAIN_RULES "Capacity supply"), so a what-if downtime change
moves supply and booked % but not the schedule. An added chamber with no explicit values takes the
region's norm: platforms = lower median, efficiency and the three downtime figures = mean, allowed
stages = union of the region's chambers. Should downtime instead reduce bookable platforms in the
simulation (a heavier model than the rules ask for)?

### 47. What-if planner: the 52-week year makes most new projects unreachable *(2026-10-20, P18, ADR 0031, non-blocking)*

With `CURRENT_WEEK = 42` and a 52-week year, a new project can only finish in the plan year if its
critical path is 11 weeks or less (PDD/C is 8, OEM/C-OEM is 4; PDD/B is 18, PDD/A 38). No amount of
added capacity changes that. The engine reports these as `unattainable` (and excludes them from the
minimum-additions search) rather than recommending impossible numbers. Should the planner offer a
"finish by W78 / next year" target as well?

### 48. What-if planner: cost of a designer versus a chamber, and search limits *(2026-10-20, P18, ADR 0031, non-blocking)*

"Smallest additions" counts a designer and a chamber as one unit each (ties prefer fewer chambers,
the dearer unit). Added designers are 1.0 FTE (a parameter). The search is capped at 60 greedy runs
and 25 additions per pool, and reports `capped` when that stops it. Does the client want weighted
costs (a chamber is worth several designers) or different limits?

#### Notes appended 2026-10-21 (P18-R02, ADR 0031 follow-up) to #43, #45 and #47

- **#45 amended.** The text above ("the lead-time demand of every schedulable project ... including work already done")
  is superseded. The "before" load of the instant estimate is what the ACTIVE SCHEDULE books (one greedy run of the
  unmodified plan, the same Sum of non-skipped step durations as Capacity, I6/I7), so finished history is not counted
  against remaining capacity and estimate "before" = simulate "before" = Capacity booked % to 2 dp (verified on the seeded
  client_2026 plan at W42: PD-India design 520.12 % remaining basis, India lab 524.46 %). Only the work the scenario ADDS
  is sized at its full lead-time demand. The headline totals ("designers/chambers needed") now cover only the hubs and lab
  regions the scenario touches (`touched_hubs`, `touched_lab_regions`); a portfolio-wide deficit is the per-row
  `min_extra_*` of untouched rows. Question for the client: is "needed for the hubs this scenario touches" the right
  headline, or should an overall deficit also be shown?
- **#47 amended (exactness).** `exact` on the minimum-additions result is now true only when every smaller combination of
  designers and chambers was actually simulated and failed. Greedy scheduling is not monotone in capacity (more chambers
  can make a schedule worse), so the search cannot prove a minimum from monotonicity; otherwise the answer is "the smallest
  found, assuming more capacity never hurts" with an explanatory line, and the UI must not say "minimum" unqualified.
  Audited case on the seeded plan (+25 PDD/C P1 at PD-India, `no_existing_slips`): the solver returns 10 designers and 0
  chambers (the brute-force minimum) with `exact=false`, 59 of 60 runs, 10 smaller combinations not simulated.
- **#43 (note).** Unchanged decision. Added: a What-if "within the year" count follows the Dashboard's rule (it includes
  Commercialized projects), so the numbers shown beside the Dashboard agree.
- **New, #49: egress of the chat.** The user's typed question and aggregate scenario figures go to the configured model
  endpoint (Groq by default). A user may type a customer or person name. Mitigations in place: a UI hint "do not type names or
  prices", question text never stored in the audit log, no financial field or name ever put in the model's context, https
  required for the endpoint (`RPD_GROQ_ALLOW_INSECURE_BASE_URL` for a private self-hosted one). Does the client accept
  aggregate figures leaving the network, or must the chat use a self-hosted model (ties to #23)?

### 50. Exchange rates for EGP, ZAR and IDR, and who may set them *(2026-10-21, P21, non-blocking)*

The Matrix now offers the Egyptian pound, South African rand and Indonesian rupiah. No rate was
invented: the three are "not configured" and converting into them is refused (422
`CURRENCY_NOT_CONFIGURED`) until a rate is set. Which rates (EUR → EGP / ZAR / IDR) should we load,
and from which source and date? Rates can be set today by **Super Admin and Admin** (the existing
`PUT /currency-rates/{code}` rule since P3); should it be Super Admin only?

### 51. P1 capacity fill: hard gates, the load basis and spillover work *(2026-10-21, P25, ADR 0036, non-blocking)*

The Matrix now promotes projects scoring below 70 to a suggested "P1 (capacity fill)" while a hub's
P1 design load is under its remaining-year design capacity (owner ruling, 2026-10-21). Three details
were decided by us and need confirmation:
1. **Hard gates.** A hard-gated project (forced to P1 when committed) that scores below 70 is not in
   the base P1 load; it is an ordinary candidate. Should hard-gated projects count as base P1 load
   instead (which would leave less room for promotions)?
2. **Load basis.** The P1 load is the *remaining* design work of the active schedule, including work
   that runs past W52, compared with the *remaining-year* capacity. Should work past W52 be left out
   (more promotions), or should the whole-year load be compared with the whole-year capacity?
3. **Zero load.** A candidate with no remaining design work (no design step left, or not in the
   schedule) is skipped, not promoted, and the walk continues. Is that right?

## Added 2026-10-21 — from the seed data correction (P24, ADR 0035)

The seed now uses the client's real roster and project data (ADR 0035). These are the points the
owner marked "client to confirm". None blocks development: each has a stated assumption already in
the seed.

### 52. Project leaders who are not on the capacity roster, and projects with no leader *(2026-10-21, P24, ADR 0035, non-blocking)*

The project file names six leaders who are not in the `RPD Capacity` roster. They lead 77 projects:
Dipak 52, Elena Micu 12, Theoni 9, Marian 2, Sailesh 1, Antonis 1. The client's older app instead
gives some of this work to roster engineers.
1. Are these six design engineers, whose time the scheduler should book? Or are they responsible
   leads only, with the design work done by roster engineers (and if so, by whom)?
2. What is each one's FTE? What is each one's hub?
3. Who leads the 20 projects with a blank leader? They are OEM-HCK 9, OEM-Seltek 8, PD-India 1,
   PD-Romania 1 and R&D-Greece 1.

**Assuming until answered:**
- The six are seeded as engineers, flagged provisional, at FTE 1.0.
- Each is in the hub where they lead the most projects: Dipak R&D-India, Elena Micu and Marian
  PD-Romania, Theoni OEM-HCK, Sailesh and Antonis PD-India.
- Each may lead the categories of the projects they lead.
- The 20 blank-leader projects stay unassigned. The 18 open ones are left out with "no leader".

### 53. Zero-FTE placeholders on the roster *(2026-10-21, P24, ADR 0035, non-blocking)*

The roster has two rows at Resource Count 0: "New Hiring" (PD-India) and "New engineer-Contractual"
(PD-India, 3rd party). An engineer needs FTE ≥ 0.01, and a leader at 0 FTE would make each of their
projects a data error (ADR 0032). So these rows are **not created**. Should they be? If so, with
what FTE, and from which week? Or should the app accept planned hires with a start week?

### 54. Which categories may each engineer lead? *(2026-10-21, P24, ADR 0035, non-blocking)*

The formula workbook gives no allowed categories per engineer, so the roster uses the client app's
chips (ADR 0035 §3). The client's `data.xlsx` disagrees in places:
- it says "A only" for Greece where the app gives A+, A;
- it says "C only" for Nikhil, Praveer Kumar Singh and Ayush Kumar.

Rishi's chip "M" has no category in this app and was dropped. Which list is right? A mismatch only
warns (CAT_NOT_ALLOWED, 7 projects on the current seed); it never blocks scheduling. Should it block?

### 55. OEM: who designs OEM work, does it count against capacity, and "Seltek" or "Seitek"? *(2026-10-21, P24, ADR 0035, non-blocking)*

The workbook gives the OEM hubs (OEM-HCK, OEM-Seltek) no engineers and no capacity row. OEM work is
therefore led only by a provisional leader named on the project (Theoni, OEM-HCK). The other 17 OEM
projects have no leader and are left out.
1. Who designs OEM work? Options: R&D-Greece, as the client's older app does; OEM's own people; or
   the OEM supplier ("Steps are done by OEM" in `Final RPD`).
2. Should OEM design and lab load count against any capacity?
3. What work calendar applies to the OEM hubs? They use India's today.
4. The workbook writes the hub as "Seitek" (`OEM-SEITEK`, plant `OEM-Seitek`), while the app says
   **"OEM-Seltek"**. Which spelling is right? We kept "OEM-Seltek" and map the workbook's spelling
   onto it.

### 56. The real prioritization scores *(2026-10-21, P24, ADR 0035, non-blocking)*

None of the client data we hold has the 13 dimension scores per project. The seeded scores are
**synthetic**: derived so that each project's band matches its Marketing Priority rank, or its
status when unranked. Leaving them blank would put every project in "Unscored" and empty the Matrix.
Can the client send the real scores, or the inputs for them (volumes, CAPEX, ROI, savings, ...)?

### 57. Which chamber may run which test *(2026-10-21, P24, ADR 0035, non-blocking)*

Our chamber `allowed_stages` come from the prototype. The client's own mapping (older app
`data.xlsx`, `Lab Capacity`) differs:
- India CH-2 runs "ALL test", including certification. Ours allows POC only.
- Greece CH-2 runs "POC & Certification". Ours allows POC only.
- India CH-4: the formula workbook says "reliability / industrialization only, non-calibrated" and
  `data.xlsx` says "POC & Industrialization". Ours books nothing on it.
- No source covers Romania.

Which tests may each chamber run? We kept our mapping. On the current seed the client's mapping does
not change the within-year count, because design is the bottleneck.

### 58. Project types BC, AC and SER *(2026-10-21, P24, ADR 0035, non-blocking)*

67 of the 253 projects have a type the app does not know: BC (Business Continuity) 59, AC
(Alternative Component) 6 and SER (Service) 2. They are stored with no type. The workbook's list
(`Lists & Explanations` J) is NM, NO, CO, IMP, AC, SER, CER, BC, OEM and "RPD Support". The app has
NM, NO, CO, IMP and RC, and RC is not in the client's list.
1. Is the client's list the type list?
2. Should RC go?

**Proposal (not done):** adding the codes is small and safe. It needs:
- a migration that adds the values to the `project_type` enum;
- the `ProjectType` enum and its frontend mirror;
- the extractor's type map.

No scheduling rule depends on type. The Dashboard Hub × Type views would gain columns.

### 59. India medical leave: divided by 5 or 6 days? *(2026-10-21, P24, ADR 0035, non-blocking)*

The formula workbook divides India's 7 medical-leave days by 5 working days. It divides every other
India deduction by 6. We divide by 6, which gives 44.17 working weeks per engineer. The workbook
gives 43.93. Which is right? (OQ #16 item 3.) We kept 6.

### 60. Projects requested before 2026 *(2026-10-21, P24, ADR 0035, non-blocking)*

The seed holds only projects requested in 2026 (ADR 0024). The project file also has, from 2024–25:
- 39 open projects: PD-India 29, R&D-Greece 3, OEM 5, R&D-India 1, PD-Romania 1;
- 61 On Hold projects.

These are not imported. Should the open ones be in the plan (as spillover)? Should the On Hold ones
be shown? Ties to OQ #42.

### 61. Who does the Marketing and OEM steps *(2026-10-21, P24, ADR 0035, non-blocking)*

The client's "For Gannt — time activity wise" sheet says:
- PDD-A (Marketing Brief) is done by Marketing;
- PDD-J, L and N are "engineering";
- most OEM steps are "done by OEM".

Our step kinds (ADR 0007) book the project leader for PDD-A and for several OEM steps. No change was
made. Should these steps book nobody (elapsed time only) or a different resource? (OQ #13/#14.)

### 62. Dates and flags in the project file *(2026-10-21, P24, ADR 0035, non-blocking)*

1. **End dates in 2025.** 7 open projects have "Project End Date - LATEST" = 2025-12-01, which is
   already past. Week numbers start at 2026 W1, so these dates are **not imported**. Each project's
   expected finish is the scheduler's unconstrained finish instead. Should a past end date count as
   overdue, and how should it show? 15 dates in 2026 are imported (W1–W49).
2. **`Spillover '25` on 2026 requests.** 17 projects requested in 2026 are flagged `Spillover '25`.
   We set `carry_over = true` and `reg_year = 2025`, so the Dashboard shows Spillover 17. Is that the
   intended meaning? Or should `reg_year` stay 2026?
3. **Department "Development".** 5 projects have the requesting department "Development". It is not
   on the workbook's own list (PD, Marketing/Sales, Quality, Service, Central Procurement Group,
   Central / Local Supply Chain, Central / Local R&PD, Central / Local Quality, "CR&PD & CPG"). Is it
   a list entry the client forgot, or another department written differently? It is stored as
   written.

#### Notes appended 2026-10-21 (P24, ADR 0035) to #34 and #42

- **#34 (partly answered by the data).** Plant, requesting department and product type are the
  project file's `Plant/OEM`, `Requesting Department` and `Product Type` columns. They are now
  stored and served read-only. The question that remains is whether they should be editable, or
  required, on Project Registration.
- **#42 (b).** The project file has a `Spillover '25` column. The Dashboard pipeline now shows
  Spillover 17 / New 236 / Unregistered 0 (see #62.2). The client's 76 spillover projects still
  cannot be reproduced from the 2026 rows alone; see #60.

### 63. Executive view: data the mock-up shows that the system does not have *(2026-10-22, P28, ADR 0039, non-blocking)*

The helicopter-view mock-up includes figures with no source in the RPD application today:
1. **CAPEX utilization** (72 % in the mock-up) — no CAPEX field exists on a project or hub. Should
   CAPEX (budget + spent) be registered per project, and who maintains it?
2. **Product roadmap** (Q1: S-60 Upgrade … Q4: Smart Cooler) — is this a curated list someone types
   in, or derived from project target end dates?
3. **Executive alerts** (BEE Testing Delay, Supplier Qualification, …) — curated by whom? Today the
   Executive view derives risks from served data only (blocked projects, overdue check-ins, VIP
   projects not completing within the year).
4. **Testing & validation figures** (BEE tests 14, field trials 28, open issues 7, success rate
   94 %) — test outcomes/issues are not recorded in the system. Lab *booked %* is shown instead.
5. **Hiring status** (2 open positions) — not in the system.

Until answered, the Executive view shows only served figures (ADR 0039 §5).

## Added 2026-10-22 — from the data reconciliation (`docs/DATA_RECONCILIATION_2026.md`, ADR 0041 draft, ADR 0042)

Only questions the data cannot answer. Each states what the app assumes until answered.

### 64. Who are the project leaders who are on no capacity roster, and who leads the leaderless OEM rows? *(2026-10-22, reconciliation, non-blocking)*

The project sheet names Dipak (52 projects: 28 R&D-India, 24 PD-India), Theoni (12: OEM-HCK 5,
R&D-Greece 4, OEM-Seitek 3), Antonis (1), Sailesh (1) and — once the flagged 2024/25 rows are
imported — Vaggelis (1 A+ project, R&D-Greece, requested 2025). None is in `RPD Capacity!I42:T50`.
1. Are they design engineers whose weeks should count as supply (then: hub and FTE), or leads only?
   Dipak alone carries 112 design weeks of R&D-India work against a counted roster of 2.0 FTE.
2. Is Theoni the Greek R&D OEM coordinator? Should she count in Greece's 2.8 FTE?
3. Who leads the 20 OEM rows with a blank leader (OEM-HCK 9, OEM-Seitek 11)? ADR 0042 §7 assigns a
   provisional Greek roster engineer.

**Assuming until answered:** ADR 0042 §5 — Theoni, Dipak, Antonis, Sailesh (and Vaggelis, added by
the reconciliation) stay leaders at 1.0 FTE with `counts_in_capacity = false`; Theoni's hub is
R&D-Greece.

### 65. Rishi 1.0 or 0.5 FTE, Atul 0.5 or 0? *(2026-10-22, reconciliation, non-blocking)*

The formula workbook (2026-09-15, `RPD Capacity!J42`, `J48`) says Rishi 1, Atul 0.5. The older
`data.xlsx` behind the client's previous app says Rishi 0.5 ("PLM and other miscellaneous
activities") and Atul 0 ("Plant support & Field issues"). The difference is 1.0 FTE = 44 man-weeks
of PD-India supply. **Assuming:** the later workbook (1.0 / 0.5).

### 66. Elena Micu and Marian *(2026-10-22, reconciliation, non-blocking)*

Both lead PD-Romania projects (15 and 2) and appear in the older app's `RESOURCE REF` as PD-Romania
engineers, but not in the formula workbook's roster (Σ Romania 3.75 FTE). Are they design engineers
and at what FTE? With them counted Romania's capacity is 253.00 man-weeks; without, 165.00.
**Assuming:** counted at 1.0 each (ADR 0042 §5), flagged "not in capacity roster — confirm".

### 67. Which per-project effort figure is authoritative, and what do blank cells mean? *(2026-10-22, reconciliation, non-blocking)*

`Process Design Man Week` (column 16) is typed per project: India enters 4 per B and 3 per C (the
`Final RPD` conversion table), Romania enters 20 per B and 15 per C, Greece 20–30 per A/A+. The
lead-time table gives 8/4 (your R column) and the app's step kinds 10/6. 36 of the 300 rows in the
full-year scope have no figure (PD-India 18, PD-Romania 17 — all of Romania's unflagged 2026 rows,
S.No 596 block — OEM-HCK 1).
1. Is column 16 the figure the plan should book and the Capacity page should sum?
2. For a blank cell: the category table (A 18 / B 10 / C 6, Romania +150 wk) or the hub's own
   convention (Romania B 20 / C 15, +291 wk)? Should Romania's convention be a per-hub default?
3. Same for `Lab Weeks- Process Derived` (column 21): 50 open rows say "Certification Testing
   Required = Yes" with no lab weeks (28 of them R&D-India BEE-star-labelling projects).

**Assuming:** column 16/21 drive the schedule and the load (ADR 0041); blank → category table.

### 68. The `RPD Capacity` pivot is stale *(2026-10-22, reconciliation, non-blocking)*

The pivot in the formula workbook was last refreshed on 2026-06-29 from a 595-row copy of the
project sheet that the file no longer contains. Since then 23 flagged rows moved from PD-India to
R&D-India and 5 more were added there, so the pivot shows PD-India 207 projects / 794 design weeks
and R&D-India 2 / 38 where the live sheet says 181 / 690 and 30 / 150. Please confirm the live
`2024-25-26 Projects` sheet is the reference and refresh the pivot; the app reproduces the live
figures (`docs/DATA_RECONCILIATION_2026.md` §1.1).

### 69. `RPD Capacity!E7` and `E9` sum the wrong field *(2026-10-22, reconciliation, non-blocking)*

`E7` (Greece lab load) sums "Process Design Man Week" (65) instead of lab weeks (4); `E9` (Romania
lab load) sums "Actual Design Man Week" (413) instead of lab weeks (854 all rows / 560 cert = Yes).
Confirm these are copy-paste errors. **Assuming:** yes; the app sums lab weeks.

### 70. Lab weeks and the "Certification Testing Required" flag *(2026-10-22, reconciliation, non-blocking)*

Your pivot sums `Lab Weeks- Process Derived` over every flagged row; the flag does not filter it
(and "Count of Certification Testing Required" counts Yes and No cells). The app skips a project's
lab steps when the flag is not Yes. 13 open rows carry lab weeks with the flag blank or No (PD-India
C rows at 2 wk, one PD-Romania B row at 70 wk). What does the flag govern — certification only,
with POC/other testing still booked? **Assuming:** a project with typed lab weeks needs the lab
(ADR 0041 import rule).

### 71. Romania's platforms and India CH-4 *(2026-10-22, reconciliation, non-blocking)*

`RPD Capacity!N66:N69` gives Romania 2/2/2/2 platforms; `V89:V92` gives 1/4/2/1 (both Σ 8; the
capacity uses 1/4/2/1). India CH-4: the formula workbook says "only for reliability /
industrialization — non-calibrated", the older `Lab Capacity` sheet says "POC & Industrialization".
May CH-4 run POC? Which Romania split is right? **Assuming:** 1/4/2/1; CH-4 runs POC (PDD-F) only.

### 72. Full-year scope: unflagged 2026 rows, On Hold in the remaining year *(2026-10-22, reconciliation, non-blocking)*

68 rows requested in 2026 are not flagged for capacity (29 Cancelled, 17 Commercialized, 15 On
Hold, 7 open; 67 design weeks). Should they be flagged? And does the remaining-year load include On
Hold projects? **Assuming:** full-year load = every imported non-cancelled project (adds those 67
weeks); remaining-year load = open statuses only, On Hold excluded.

### 73. Column 55 "Status/2025/2026 Spillover" *(2026-10-22, reconciliation, non-blocking)*

Values R-2026 (114), D-2026 (20), I-2025 (18), D-2025 (13), Yes (13), POC (4), I-2026 (2), CERT (2)
are undocumented. What do they mean, and how do they relate to `Spillover '25` (Yes/Y on 30 rows,
17 of them requested in 2026)? **Assuming:** ignored; carry-over is the request year < 2026.

### 74. `Development Step` on Industrialization and In Que rows *(2026-10-22, reconciliation, non-blocking)*

24 Industrialization rows carry a step before or at certification (PDD-B…PDD-J) and 8 In Que rows
carry PDD-A/F/H/J. Is the column the project's current step regardless of status? **Assuming:**
yes for Industrialization and Development; In Que projects have not started.

### 75. Duplicate rows and codes *(2026-10-22, reconciliation, non-blocking)*

S.No 596 is used on 17 PD-Romania rows (599–622), 392 and 399 twice; PD code `26-00412` and RM code
`26ROM005` appear twice; four names appear twice ("Super 550 development in C class", "Max-1200
front grid fixing improvement for Lidl", "Reed switch ease as alternative to AIN tech. for 1m
cable", "SFC-700 HC @ 60Hz …"). Are these distinct projects? **Assuming:** yes; the app generates
unique codes.

### 76. An applied template length beats the project's effort figure — confirm the size of the effect, and later projects *(2026-11-13, P33 / ADR 0046, blocking P33-T08)*

The owner ruled that an applied length replaces that step's effort share. Most projects (275 of
330) carry an effort figure, and many have a share far below the table. One `+` on a step can
therefore move such a project by several weeks. Example: a B project with design effort 4 has
E = 2. After B/E goes 4 → 5 and is applied, E = 5, and the project's design goes 4 → 7.

Two questions:
- (a) Is the absolute template value intended, rather than "+1 on the project's current length"?
- (b) Should a project registered later (or moved into the category) also take a length an Admin
  has set over its effort figure?

**Assuming:** (a) absolute, as ruled; (b) yes: an Admin-set template length governs every project
that takes the template (ADR 0046 Q3(b)). The apply preview shows every project's before → after so
the effect is visible before saving.

**ANSWERED 2026-11-13 (owner, verbatim): "if it is manually set then use them only as the timeline".**
"Manually set" means the project has its own client effort figure (from the spreadsheet import or
the Registration Design / Lab effort boxes). Ruling (ADR 0046 "Owner ruling" OR-1..OR-6):
- A project **with** its own figure for a kind keeps its own weeks for that kind. Template length
  changes are not applied to those steps, and the split shape does not move (weights =
  `effort_weight_weeks`).
- A project **without** a figure for a kind follows the template length exactly (absolute value).
- Gap changes apply to every project under the stage rule.
- New registrations and category changes use their own figure if entered, otherwise the template.
So (a) absolute, for projects without a figure; (b) no: nothing ever pins over an effort figure.
The concern above (one `+` moving an effort project by several weeks) no longer arises. Closed.

### 77. Giving a step back to the effort figure *(2026-11-13, P33, non-blocking)*

Once a length is applied (pinned), nothing in P33 returns that step to the project's effort split,
except a category change. Is a "use project effort" control wanted on the template step? **Assuming:**
not in P33. Follow-up if asked.

**ANSWERED 2026-11-13 (owner, with #76):** there is no separate control. Removing a project's effort
figure (Registration / Workspace edit) makes that kind follow the template: the current template
weeks are re-copied onto the steps the project has not reached (ADR 0046 OR-5). Closed.

### 78. The What-if import Gantt keeps its drag *(2026-11-13, P33 / ADR 0048, non-blocking)*

Per-project timing editing is removed from the live Timeline and the Workflow "Project step timing"
tab. The What-if "Import plan" Gantt (P32-T06) is a scenario that is never saved. Should it keep
its move, resize and overlap drag? **Assuming:** yes, it is a what-if.

### 79. Rename, deactivate, delete or re-rank a category *(2026-11-13, P33 / ADR 0047, non-blocking)*

P33 only adds categories. Should a later phase allow renaming one, deactivating one (no new
projects), deleting one (only when unused) or moving one in the scheduling order? Re-ranking
changes the scheduling order of existing projects and would recalculate. **Assuming:** out of scope
until asked.

### 80. A gap on a 0-week step *(2026-11-13, P33 / ADR 0046, non-blocking)*

Several categories have 0-week steps (for example PDD/B "Business Case Approval"). A 0-week step
is skipped and takes no time, so a gap set on it is ignored. The preview marks it "0-week step: gap
ignored". If the client means "wait N weeks for business-case approval", they should give the step
a length instead (an elapsed step books nothing). **Assuming:** ignore, as above. *(2026-11-13, R33-4:)* The same applies to a step the project's own effort split zeroed (for
example D, J, M of a B project with design figure 4). The apply preview flags it per project as
`gap_ignored_skipped`.

### 81. Per-project step exclusion: may a user also INCLUDE a step the category has at 0 weeks? *(2026-11-13, P35, blocking P35-T03)*

The old tool lets a click on an "N/A" step include it. Our 0-week step has no length to run with.
**Assuming:** exclude only; a project that needs an extra step needs another category (ADR 0047).

### 82. Excluding a step that has started or is Done *(2026-11-13, P35, blocking P35-T03)*

**Assuming:** only Not Started steps can be excluded; recorded work is never erased (ADR 0041 R3).

### 83. Does saving design / lab time or an exclusion recalculate the schedule straight away? *(2026-11-13, P35, non-blocking)*

Today a figure edit marks the schedule stale and never solves (ADR 0041 R6), so the Gantt changes
only after "Recalculate". The old tool redrew at once. **Assuming:** keep stale + the recalculate
prompt; one run per Save if the owner wants it immediate.

*(2026-11-13, owner answers.)* **#81:** exclude only. **#82:** Not Started and In Progress steps may
be excluded; Done steps may not ("the one completed has no significance"). **#83:** recalculate on
Save (one run per Save). Folded into ADR 0049 (Proposed) and P35.
*(2026-11-13, P35-T03 ruling, non-blocking assumption on #82.)* A **Blocked** (stage "On Hold") step
is treated like In Progress: it may be excluded. Its recorded progress is kept and comes back on
re-include. Weeks already worked on an excluded step drop out of the full-year demand.

### 84. Which status should each current step imply? *(2026-11-13, P35-T08, blocking the mismatch outline only)*

The register should outline Status in red when it disagrees with the current step. The old tool
used: step A → In Queue; B–H → In Development; I–M → Under Industrialization; N → Commercialized
(same letters for PDD and OEM). *(2026-11-15: built on this as an assumption; owner may still change it.)* **Proposed:** adopt that mapping, served by the backend as
`expected_status`; no warning for On Hold, Cancelled, In Buyoff or Draft; all steps done →
Commercialized.

### 85. Actual dates are stored as plan weeks *(2026-11-13, P35-T02, non-blocking)*

Actual start / end are typed as dates and stored as plan weeks (2026 ISO weeks 1–52, 2027 = 53–78,
ADR 0035 §11); the day is shown as that week's Monday. Dates outside 2026–27 are refused.
**Assuming:** week precision is enough, as the old tool's dates fed a weekly Gantt.

### 86. Should a ranked project still jump ahead when its status changes? *(2026-11-15, P36, non-blocking)*

Since ADR 0050 every project in a band has a planner-set rank, so a project moving to In Buyoff no
longer moves up its band on its own. **Assuming:** the rank is kept; the planner re-ranks by drag.

### 87. In a What-if plan import (merge), should the file's PRIORITY rank override the live P1 order? *(2026-11-15, P36, non-blocking)*

**Assuming:** no. A merged row replacing a live project in the same band keeps that project's rank;
other imported rows go last in their band (ADR 0050, R36-7).

### 88. What happens to the planning year on 4 January 2027? *(2026-11-16, P37 / ADR 0052, blocking before 28 Dec 2026)*

Every stored week number is in 2026 plan weeks: 2026 W1–W52, then 2027 = 53–78. That covers runs,
actual start and end weeks, check-ins, target end weeks and the 78-week search limit. On 4 Jan 2027
the calendar enters 2027-W01. Options:
- (a) the week **stays at 52** and the app says "Planning year 2026 closed" until an Admin opens
  2027;
- (b) the app **rolls to 2027 automatically**. Every stored week is re-based by −52 in one audited
  migration, and the 2026 runs are kept read-only as history. Within-year then means 2027, and the
  search limit moves to 2028-W26;
- (c) a **rolling 52-week window** from today instead of a calendar year. That is a different
  within-year rule.

A related point: the search limit is fixed at 2027-W26. At W47 a not-started step longer than 31
weeks can no longer be placed (late December: 26 weeks).

**Assuming until answered:** (a). The week holds at 52 from 28 Dec 2026, and from 4 Jan 2027 it is
flagged as closed. Nothing is re-based. (b) needs its own phase, so we need the answer by
mid-December to build it in time. **Who must answer:** owner / client.

**Answered 2026-11-17 (owner):** "no problem, now we don't need to show dummy data, so make the week follow". Closed: assumption (a) and its contract follow-up (R37-10: check-ins are refused while the year is closed). Opening 2027 needs its own ADR and phase (P37-F01), which must be planned before 28 Dec 2026.

### 89. Should the Monday recalculation replace a plan made with the optimizer (CP-SAT)? *(2026-11-16, P37, non-blocking; same question as P32-R12)*

Every Monday the plan is recalculated so it starts from the new week. If the active plan came from
the optimizer, a greedy run replaces it, as every other automatic recalculation does today (P32
gate finding F2). Options:
- (a) greedy replaces it;
- (b) re-run the optimizer. This takes minutes and needs the solver worker, which the hosted demo
  does not run;
- (c) keep the optimizer plan and show "plan from W*n*" until someone recalculates.

**Assuming until answered:** (a), consistent with today. **Who must answer:** owner.

**Answered 2026-11-17 (owner):** "no problem, now we don't need to show dummy data, so make the week follow". Closed: (a): the Monday greedy rollover may replace an optimizer plan. No `held` status is built.

### 90. Check-ins since 19 October were recorded as week 42 *(2026-11-16, P37, non-blocking)*

Because the week was fixed, every check-in submitted from 19 Oct onwards was stamped week 42, and
so were the actual start and end weeks it filled in. Check-in rows are immutable history. Options:
- (a) leave them, and let a planner correct actual dates on the project register (P35);
- (b) re-stamp them from their submission date in one audited migration.

**Assuming until answered:** (a). P37-T07 reports how many rows are affected. **Who must answer:**
owner.

**Answered 2026-11-17 (owner):** "no problem, now we don't need to show dummy data, so make the week follow". Closed: (a): rows stamped 42 stay as they are; planners may correct actual dates on the register.

### 91. "Weeks left" does not count the current week *(2026-11-16, P37, non-blocking)*

At W47 the header says "5 wks left" (W48–W52), but work can still be placed in W47, so there are 6
placement weeks. The remaining-capacity formulas use the same `52 − week` basis (ADR 0008).
**Assuming until answered:** keep "5 wks left" and the formulas as they are. **Who must answer:**
owner.

**Answered 2026-11-17 (owner):** "no problem, now we don't need to show dummy data, so make the week follow". Closed: keep "N wks left" = 52 − week (the current week excluded).

### 92. Accepting the drop when the plan jumps from week 42 to week 47 *(2026-11-16, P37, blocking the P37 release, not the build)*

The first recalculation after P37 ships starts the plan at W47, not W42:
- not-started work can no longer use W42–W46;
- in-progress work gets no credit for those five weeks without check-ins;
- within-year falls, and spillover and left-out rise.

P37-T07 measures the before and after per hub; nothing is tuned. Everyone due a check-in will show
"overdue" at once, because no check-in carries W46 or W47. The progress data is still the client's
April status (ADR 0041).

**Questions:**
- Do we ship P37 to the client as it stands?
- Or do we first ask the client for current progress, or for a bulk check-in?

**Assuming until answered:** build and audit now; deploy to the client only after the owner sees the
P37-T07 figures. **Who must answer:** owner.

**Answered 2026-11-17 (owner):** "no problem, now we don't need to show dummy data, so make the week follow". Closed: the drop is accepted (measured at P37-T01: 135 → 114 within-year at W47, 77 at W52); the owner no longer needs the demo figures, so the P37 release is not gated on P37-T07's figures.

### 93. Who may deactivate an engineer? *(2026-11-17, P38, ADR 0053, non-blocking)*

Today a Hub Planner can delete an engineer of their own hub; Admin and Super Admin can delete any
engineer. In practice the delete almost always fails, because the engineer is still referenced.
Deactivating changes the hub's capacity and can take leaders off projects. That is the same kind
of change as "counts in capacity", which only Admin and Super Admin may make.
**Assuming until answered:** Admin and Super Admin only. A Hub Planner sees inactive engineers but
cannot deactivate or reactivate them. **Who must answer:** owner.

### 94. An engineer who leaves mid-year: how much of their year counts as capacity? *(2026-11-17, P38, ADR 0053 §4, non-blocking)*

Example: someone leaves in week 40. Options:
- (a) **pro rata**: their weeks 1–40 count in the year's capacity and they add nothing after;
- (b) they are removed from the **whole year**, so the year's capacity drops as if they never
  worked. The work they did stays in the demand, so the hub looks over-booked;
- (c) they count for the whole year.

Remaining capacity drops to zero for them in every option.
**Assuming until answered:** (a), with the leaving week counted as worked. **Who must answer:**
owner.

### 95. GDPR: how long do we keep the data of engineers who have left, and how do we erase it? *(2026-11-17, P38, extends #8, non-blocking for P38; blocking any erasure feature)*

An inactive engineer is kept forever so that old projects still show their name. Their name
also sits in stored plans (by reference) and in the audit log, which cannot be changed by
design. A full delete is impossible without rewriting history. The possible erasure is
**pseudonymisation**: a Super Admin replaces the name with "Former engineer NN". Names already in
audit-log rows would stay unless the DPO allows an exception.
**Questions:**
- What is the retention period?
- Is pseudonymisation on request enough?
- May the audit log keep the original name?

**Assuming until answered:** nothing is erased and no purge is built. **Who must answer:**
Frigoglass DPO.

### 96. Should deactivating an engineer also switch off their login? *(2026-11-17, P38, non-blocking)*

Some engineers have an app login linked to their engineer record. Deactivating the engineer does
not touch the login. While the login stays active, it can still see the projects they led. The
deactivate popup says whether a login is linked and points to Users.
**Assuming until answered:** the two are kept separate. Logins are usually removed through
Frigoglass's single sign-on when someone leaves. **Who must answer:** owner.

### 97. Reason for deactivation: fixed list or free text? *(2026-11-17, P38, non-blocking)*

**Assuming until answered:** a fixed list: Left the company, Changed role, Long absence, Other. No
free text, so that no one records health or personal details about a colleague in a permanent
record. **Who must answer:** owner (DPO if free text is wanted).

### 98. Past stages of a reassigned project: whose name? *(2026-11-17, P38, non-blocking)*

When an open project gets a new leader, the plan treats the new leader as leading the whole project.
That includes stages already done by the person who left, so those stages show the new name on the
Gantt. P38 adds a "Former leader: Name (Inactive), until week N" line on the project. Options:
- (a) the project-level line is enough;
- (b) each past stage keeps the name of whoever led it at the time. This needs per-stage history:
  more work, and a scheduler-adjacent change.

**Assuming until answered:** (a). **Who must answer:** owner.

### 99. Deactivating someone in advance ("leaves on 31 December")? *(2026-11-17, P38, non-blocking)*

**Assuming until answered:** a deactivation takes effect at once, in the current week. To plan
ahead for a departure, use the What-if planner (remove a designer). **Who must answer:** owner.

### 100. Marketing Brief is "others": what about Commercial Brief, and the word on screen? *(2026-11-17, P39, ADR 0007 amendment, non-blocking)*

The owner ruled on 2026-11-17 that PDD-A Marketing Brief is "under others, not a design step". From
P39 it books nobody but still takes its calendar weeks.

**Questions:**
- **(a) OEM-A Commercial Brief** is still a design step: it books the project leader (Theoni, via
  the Greece capacity hub). The client's old tool lists OEM-A as "R&D Resource", so we left it
  unchanged. Is that right, or is it also Marketing / "others"?
- **(b) The label.** Steps that book nobody are labelled "Elapsed" today (approvals, Pilot,
  Commercialization, and now Marketing Brief). Should the label say "Others" (the old tool's word)?
  Only the label would change.
- **(c) Pr. Pr (PDD-J)** is "engineering" in the old tool, and Pilot and Commercialization are too.
  We book the leader for Pr. Pr and nobody for Pilot and Commercialization. Keep it that way? (Still
  open from #13 / #61.)

**Assuming until answered:** (a) OEM-A stays design; (b) the label stays "Elapsed"; (c) no change.
**Who must answer:** owner.

### 101. Must a frozen project always get a new leader when its leader is deactivated? *(2026-11-17, P38, ruling R38-3, non-blocking)*

The deactivate popup lets the Admin leave projects without a leader. For a **frozen** project
(dates locked on the Gantt), "no leader" would make the plan drop its locked dates and release its
lab chamber weeks, silently. So the popup does not allow it: the Admin picks a new leader, or
first unfreezes the project on the Gantt. Today no project is frozen.
**Assuming until answered:** yes, a frozen project always needs a new leader. **Who must answer:**
owner.

### 102. Should a project with no leader keep its recorded stages on the Gantt? *(2026-11-17, P38, ruling R38-3, non-blocking; follow-up, not in P38)*

Today a project with no leader drops out of the plan entirely. Its Done stages, its in-progress
stages and any lab test in flight disappear from the Gantt, and the chamber is freed in the plan.
This already applies to the projects with no leader that exist today. A "Deactivate anyway" adds
more. For example, leaving Elena Micu's 4 projects without a leader drops 56 plan rows, including
their Done history. The popup warns about this. Keeping those stages would be a scheduler change
for every project with no leader.
**Assuming until answered:** no change in P38. It is listed as a follow-up. **Who must answer:**
owner.

### 103. Theoni's R&D-Greece B/C projects have no eligible replacement *(2026-11-17, P38, ruling R38-3, informational)*

In R&D-Greece only Theoni may lead category B or C projects. If she is deactivated, 3 of her 6
active projects (R&D-Greece, B/C, In Development) have nobody to offer in the popup. They can only
be left without a leader, or given a leader after someone's allowed categories are widened on
Capacity Planning. Measured: deactivating her, with reassignment where possible, moves the
within-year count 63 → 58.
**Assuming until answered:** nothing changes; the popup shows "No eligible engineer in
R&D-Greece" for those rows. **Who must answer:** owner (for information; widen categories first if
she leaves).

### 104. Should the editable import format cover more than the column header names? *(2026-11-17, P41, ADR 0055, non-blocking)*

Admin and Super Admin can now rename the columns the import recognises. The parser also uses
words inside the cells, and these are still fixed in code:
- the Status words, for example "Running" and "Spillover";
- the hub words, for example "Rom/…", "Unbound" and "OEM";
- the layout of the `Process steps` sheet.

**Assuming until answered:** only the header names are editable. **Who must answer:** owner and
client.

### 105. Who may see a saved import scenario? *(2026-11-17, P41, ADR 0055 D3, non-blocking)*

A saved scenario is visible to:
- Admin and Super Admin;
- any What-if user whose hubs cover every hub in the scenario.

So a scenario that touches all hubs is visible only to users who can see all hubs. Should it instead
be private to the user who saved it, with sharing optional?
**Assuming until answered:** hub-scoped, as above; the creator always sees their own (ADR 0055 gate amendments). **Who must answer:** owner.

### 106. How long should saved import scenarios be kept? *(2026-11-17, P41, non-blocking)*

The limits are 200 per user and 2,000 in total. Nothing is deleted automatically. A saved scenario
holds engineer names (GDPR, OQ #8).
**Assuming until answered:** they are kept until someone deletes them. **Who must answer:** client
(DPO).

### 107. A frozen P4 project: does it still book capacity? *(2026-11-17, P42, ADR 0056 D2, non-blocking)*

P4 is "no scheduling". A frozen project has its dates locked because work has started.
**Assuming until answered:** the workflow-auditor's P42-T01 ruling. The proposal is that it books
nothing, and a planner who wants it planned moves it to P3 or higher. **Who must answer:** owner.

### 108. A started P4 project *(2026-11-17, P42, non-blocking)*

The owner kept started P3 projects scheduled. P4 has no started projects today, so P4 is excluded
whatever its status. Should a P4 project that is In Development keep scheduling, as P3 does?
**Assuming until answered:** no, P4 is never scheduled. **Who must answer:** owner.

### 109. Do delivered (Commercialized) P4 projects still count as within year? *(2026-11-17, P42 R42-11, non-blocking)*

Dev has 51 of them, and today they count. **Assuming until answered:** yes, as today. **Who must
answer:** owner.

### 110. A VIP pin on a queued P3 no longer jumps ahead of P1/P2 *(2026-11-17, P42 R42-5, non-blocking)*

Queued work only gets spare capacity, so VIP orders projects only inside the queued tier.
**Assuming until answered:** as stated. **Who must answer:** owner to confirm.

*(OQ #107 update, P42-T01 ruling R42-2:)* the assumption is now that **a frozen P4 still books its
locked capacity**, and does not count toward the year.

### 111. Default priority of a What-if added project *(2026-11-17, P42-T02, non-blocking)*

A hypothetical project added with no priority or score defaults to P3 and In Queue. Under P42 that
means it is queued and never counts toward the year. A score below 40 maps to P4, which is never
scheduled. Should an added project default to P2 instead?
**Assuming until answered:** unchanged (P3, In Queue). The What-if shows it as "Queued". **Who must
answer:** owner.

### 112. Does anyone parse our exported spreadsheets by column name? *(2026-11-17, P43, ADR 0057, non-blocking)*

The exports now use readable column names ("Project", "Planned start week") instead of
`project_name` / `planned_start_week`.
**Assuming until answered:** nobody parses them automatically. **Who must answer:** client.

### 86. "Lab hours and design required" — weeks or hours? *(2026-11-18, P45, non-blocking)*

The cards show weeks (design man-weeks, lab chamber-weeks). **Assuming:** weeks. Hours would need
an hours-per-week figure for engineers and for chambers.

### 87. Executive dashboard: the Executive role and Capacity data *(2026-11-18, P45, non-blocking)*

The hub cards read Capacity. **Assuming:** Executive Viewer may see these hub-level figures (no
engineer-level data is shown, so GDPR OQ #8 is not touched).

### 113. The hosted demo runs in dev mode with weak test logins *(2026-11-18, P46, ADR 0058, non-blocking for the dev stage, BLOCKING for go-live)*

During development the client signs in with two test accounts whose password equals the username
(`superadmin` / `admin`). In dev mode the API can also be told to act as any seeded user. The demo
URL is public, so anyone who finds it can sign in and change the data.
**Assuming until answered:** acceptable while in development, with no real or confidential data on
the demo. Before go-live, OIDC SSO (Entra ID) replaces the test logins (OQ #9).
**Who must answer:** owner and client IT.

### 114. Should the app show who else is editing a project right now? *(2026-11-18, P47, ADR 0059 C4, non-blocking)*

Since P47, a second person who saves the same field gets a conflict dialog instead of silently
overwriting the first person's change. Should the app also show a live "Maria is editing this
project" marker, so people find out before they start typing?
**Assuming until answered:** no. The conflict check is enough for v1.
**Who must answer:** owner and client.

### 115
**How far past the year end should the planner look before calling a project "cannot be done"?**
(2026-11-19.) Today: plan-year end + 26 weeks (live plan to W26 of next year; a 2027 What-if import
to W26 of 2028). The 26 weeks came from the prototype's 78-week limit, not from Frigoglass. A
project finishing inside the window is "spillover"; one that does not fit is "not placed".
Options: 6 months (today), 12 months, or only the year end.
**Assuming until answered:** 26 weeks.
**Who must answer:** client.

### 116
**After 4 Jan 2027 the 2026 plan year is closed; what should "today" be for a What-if "Plan from"?**
(R49-14.) Until P37-F01 lands the earliest/default Plan-from week reads 52. Proposed: 52 + ISO week
of 2027. P37-F01 must be planned before 28 Dec 2026.
**Assuming until answered:** 52.
**Who must answer:** owner.

### 117
**Queued P3 now counts toward the year** (R53-2; reverses the ADR 0056 owner answer "P3 queued, not counted").
**Assuming until answered:** yes, counted. **Who must answer:** owner + client.

### 118
**A Commercialized project with no actual end date** is treated as delivered in 2026.
**Assuming until answered:** 2026. **Who must answer:** client.

### 119
**Search limit N years** (Admin setting): default 5, range 1–10 — confirm.
**Assuming until answered:** 5. **Who must answer:** owner.

### 120
**Typed step Start/End pins only inside the current plan year?**
**Assuming until answered:** yes. **Who must answer:** owner.

*(#88, #115, #116 closed by ADR 0063 / R53, 2026-11-19.)*

### 121
**What-if import default "plan until"** in the last quarter: end of the current year (today, R53-4) or end
of next year (as ADR 0044 had)? **Assuming until answered:** end of the current year. **Who must answer:** owner.

### 122
**Which edit changed the India chambers between 23 and 25 Nov 2026?** *(2026-11-25, P62, non-blocking)*

- On 23 Nov (P58 hosted fix), MEMORY records that IN-CH2 and IN-CH3 got PDD-J / PDD-L, and IN-CH4
  was left as PDD-F only.
- On 25 Nov (run v319), India J/L could book only IN-CH4.
- Some chamber edit in between is not accounted for. Since then the caller has added J/L to
  IN-CH1..3, which the owner approved.

P62-T06 reads the `chamber.update` audit trail for 23–25 Nov and reports who changed what.
**Assuming until answered:** the current hosted chamber lists (J/L on IN-CH1..4) are intended.
**Who must answer:** owner (after T06 reports the audit trail).

### 123
**OEM Pr. Pr / Pilot (OEM-J, OEM-L): should they also be room-only lab steps that book 1 week?** *(2026-11-25, P62, ADR 0071, non-blocking)*

On hosted, OEM-J is `design` (it books the leader) and OEM-L is `elapsed`; only the PDD workflow
changed. Their lengths: A-OEM J 1, B-OEM J 1, C-OEM J 0; L is 0 in every OEM category.
**Assuming until answered:** no change. OEM-J stays design and OEM-L stays elapsed, with no room
weeks. If the owner says yes, a Workflow Settings kind edit plus an apply setting 1 room week is
enough, with no code.
**Who must answer:** owner.

### 124
**Close P51-T03 ("lab chamber stages J/L, on hold: decide later")?** *(2026-11-25, P62, non-blocking)*

The owner's 2026-11-25 answers settle it:

- Pr. Pr and Pilot are lab steps that book the room only, for their last week.
- The project's own lab figure covers PoC + Certification only.
- Category C has neither step.

This matches the client's 2027 Process-steps sheet (lab = F + H).
**Assuming until answered:** closed, by ADR 0071 R62-1 / R62-11 / R62-13. The plan row is re-marked
at the P62 gate.
**Who must answer:** owner (confirm).

### 125
**Room weeks and the lab rules are linked; is that what the owner wants?** *(2026-11-25, P62, ADR 0071, non-blocking)*

1. **The rules follow the room-weeks value, not the step.** Any lab step with a "Room weeks" value
   is treated like Pr. Pr / Pilot: it is left out of the project's own lab figure and it is not
   skipped when certification testing is off. A lab step set to "Full" is treated like PoC /
   Certification. This only matters if someone later puts a room-weeks value on PoC /
   Certification, or sets Pr. Pr / Pilot back to Full. The editor warns when they do.
2. **Our reading of "c doesnt have else have".** We read it as follows:
   - Category C has no Pr. Pr and no Pilot. The C template's Pr. Pr length becomes 0, and
     not-started C projects drop it.
   - Every other category always has both steps, whether or not certification testing is required.

   If the owner meant something else (for example "C keeps Pr. Pr but books no room"), R62-11 is
   reverted on its own.

**Assuming until answered:** both as built (ADR 0071 R62-1, R62-2, R62-11).
**Who must answer:** owner.

### 126
**Does a recorded later step mean the earlier steps were done or dropped?** *(2026-11-25, P63, ADR 0072, non-blocking)*

When a project has a later step In Progress or Done but an earlier step still Not Started (for
example, Commercialization in progress while Pre-Production was never recorded), the planner now
treats the earlier step as **passed**. It is not scheduled again and shows on the Gantt as
"Passed (not recorded)".

- Steps that the template lets run side by side (negative gaps, for example category B's TF-1 and
  Certification) never pass each other.
- If a step really still has to be done, record it (check-in or Register), or move the current
  step back to it.

**Assuming until answered:** as built (ADR 0072, owner answer "Treat as passed").
**Who must answer:** owner (confirm).

### 127
**Added workflow steps: removal and the Excel import** *(2026-12-10, P64, ADR 0073, non-blocking)*

1. Should a Super Admin be able to **remove** a step they added? As built, they can't, and setting it to 0 weeks neutralises it.
2. The Excel plan import and the import format keep their 14 columns (A–N). Should added steps get import columns too?

**Assuming until answered:** no removal; the import ignores added steps.
**Who must answer:** owner.

### 128
**Should "% of time" change the plan?** *(2026-12-10, P65, ADR 0074, non-blocking)*

A leader row records the share of the leader's time given to the project (e.g. 50%). As built, the % is shown but the planner books every leader full time, on one design step at a time. Making it count, so a 50% leader works at half speed and can lead another project in the same week, is a change to the core booking rule (~1.5 days).

**Assuming until answered:** shown only, not scheduled.
**Who must answer:** owner.

> **Answered 2026-12-13 (owner, ADR 0075):** no % of time. The project's leaders all work on it together, and the step is shorter in proportion. Closed.

> **#8 register addition (2026-12-10, security gate S65-1):** each project's leader schedule (engineer, weeks, % of time) can be read by everyone who can read that project's Workspace. This is per-engineer allocation data, not utilisation, but it should be listed with the other engineer-level personal data in OQ #8.

> **#8 register addition (2026-12-19, P67–P69 security gate, ADR 0077):** step helpers are engineer-level allocation data. (a) `step_helpers` (engineer name, step, amount in weeks/days, `added_week`) is served on ProjectRead, ProjectListItem and the Workspace to everyone who can read the project. (b) The Gantt step row `helpers` serves each booked helper's name, FTE, booked weeks and effort share to every Gantt reader of the project. (c) Helper bookings count in Capacity engineer utilisation, Planning resource load and engineer status like any design booking. (d) A booked helper gains own-assignment read scope on the project (as R65-8). A helper may come from another hub (R68-2), so a hub's readers see that other-hub engineer's allocation on the projects they can read; they see nothing on projects outside their scope (probed 2026-12-19). Covered by the 2026-10-19 resolution; the helper FTE on the Gantt is not used by the UI (security L-1, data minimisation).

### 129
**Continuous rank: P4 and Q** *(2026-12-18, P67, ADR 0076, non-blocking)*

The continuous numbers run P1 → P2 → P3 → P4 → Q, over ranked projects only. Today P4 / Q projects mostly have no rank. Should P4 be numbered on after P3, or should the numbers stop at P3?

**Assuming until answered:** every ranked project counts, in band order.
**Who must answer:** owner.

### 130
**Step helpers: partial weeks, hubs, and the queue jump on existing teams** *(2026-12-18, P68, ADR 0077, non-blocking)*

1. A helper booked for 3 days is booked for that whole week (the planner works in whole weeks), so they can't do other design work that week. Is that acceptable?
2. Helpers may come from any hub, and their time counts in their own hub's capacity. Is that right?
3. Every project that already has 2 or more leaders becomes "multi-resource" and now schedules ahead of every non-VIP project. Their plans, and the plans behind them, will move at the next recalculation. Confirm before deploy.

**Assuming until answered:** whole-week booking; any hub; the jump applies to existing teams too.
**Who must answer:** owner.

### 131
**Project-only lab steps need a chamber** *(2026-12-18, P69, ADR 0078, non-blocking)*

A lab step added to one project has no chamber that accepts it until a Super Admin ticks one in Chambers, so with weeks > 0 the project is left out (`no_chamber`). Should a project-only lab step instead accept every chamber in the project's lab region by default?

**Assuming until answered:** no chamber by default (same as workflow-wide added steps), with a warning in the dialog.
**Who must answer:** owner.

### 132
**Defaults from the scheduler review of helpers and project-only steps** *(2026-12-18, P68/P69, ruling P68-T02, non-blocking)*

1. On a step already in progress, a helper's days count from the later of the step's start and the week the helper was added. Days that have passed are used up.
2. A lab step added to one project gets its chamber(s) picked by the Admin in the add dialog (otherwise it could never be booked).
3. In the What-if and the plan import, helpers and extra leaders are not modelled (as today for leader teams), but those projects keep their "schedules first" position so the comparison with the live plan stays fair.

**Assuming until answered:** all three as written.
**Who must answer:** owner.

### 133
**Files and links per step** *(2026-12-26, P70, ADR 0079, non-blocking)*

1. When a project-only step is removed, its files and links stay on the project in a "From removed or earlier steps" group (nothing is deleted). Is that right, or should they be deleted with the step?
2. Who may remove a link: today it is the same as editing a project file (Admin, Super Admin, in-scope Hub Planner, project Admin grant). Should the person who added a link also be able to remove it?
3. On the hosted demo, file upload needs object storage configured on the server; links work without it. On Frigoglass's own servers MinIO is part of the stack.

**Assuming until answered:** 1 and 2 as written.
**Who must answer:** owner.
