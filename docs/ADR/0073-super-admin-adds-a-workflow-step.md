# ADR 0073 — Super Admin adds a step to a workflow

- **Status:** **Accepted** (owner, 2026-12-10: "add a option to add a step like in pdd and all if
  superadmin want"; answer "Whole workflow, 0 wks on old"). DOMAIN_RULES "Added workflow steps
  (ADR 0073)" carries the binding text R64-1 … R64-12 and I69.
- **Amends:** DOMAIN_RULES "Workflow templates — two workflows, 14 steps each" (a workflow may now
  have 14 to 26 steps), "Precedence" (a new step joins the DAG), the `sequence_order BETWEEN 1 AND
  14` CHECK, and every `[A-N]` / "ABCDEFGHIJKLMN" step-id pattern.
- **Does not change:** steps A–N, their kinds, lead times, gaps, lab hold weeks, effort split or
  special rules (lab hold J/L, passed steps, category C). It also does not change any existing
  project's plan when the defaults are used (I69).

## Context

The client wants to add their own steps to the PDD (and OEM) workflow, the way the 14 workbook
steps exist today. Until now each workflow was fixed at 14 steps: `PUT /workflow-settings/steps`
rejects any other set (`BAD_STEP_SET`), and step ids are matched by `[A-N]` throughout.

## Decision

1. **Who.** Only a Super Admin can add a step (ADR 0058 pattern). Admins see added steps but can't
   add them.
2. **Where.** The step goes into the workflow template, so it applies to every project of that
   workflow.
   - **Existing projects** get their own copy of the step at **0 weeks**, which means it is
     skipped. Their plans don't move until someone sets the weeks on that project or applies the
     template.
   - **Projects registered afterwards**, and the existing copy paths (category change, apply),
     take the category weeks like any other step.
3. **Effort split.** An added step is outside the effort split. Its split weight is 0 and is
   immutable. Adding a step therefore never re-splits any project's typed effort figure. The step's
   duration is the project's own length (`plan_weeks`), like a step with a manual length.
4. **Position.** The step goes in the display order after a chosen step. It waits for chosen
   predecessors (default: the step it was placed after). Chosen successors also wait for it
   (default: every step that waited for the "after" step). The successors' existing predecessors
   are kept, and the new step is added to them.
5. **No removal in this ADR.** Removing an added step is follow-up OQ #127. Until then, a step
   added by mistake is neutralised by setting it to 0 weeks.

See DOMAIN_RULES for the exact rules R64-1 … R64-12.

## Consequences

- Adding a step marks every schedulable project of the workflow stale. It never auto-solves.
- The Excel plan import / import format keep their 14 fixed columns. An added step is not
  imported, and keeps 0 / category weeks (OQ #127).
- The prototype oracle is retired, so there is no divergence to record.
