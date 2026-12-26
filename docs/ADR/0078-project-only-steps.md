# ADR 0078 — Add a step to one project only

- **Status:** **Accepted** (owner, 2026-12-18): "for the add step we want the add step option
  globally, that exists, but also we want it for individual projects, that we have the option to add a
  step for a particular project". Owner answer the same day: **Admin and Super Admin** (whoever may
  edit the project) add it from the project page, and it **can be edited and removed**.
- **Amends:** ADR 0073 (added workflow steps): a step can now also belong to one project only.
- **Does not change:** the workflow-wide add step (ADR 0073), any other project's plan, the effort
  split, the Excel plan import columns.

## Decision

1. **Storage.** A project-only step is a `workflow_step_templates` row with a new nullable column
   `project_id` set. It has its own id `PS-<n>` (a global counter, never reused), name, code, kind
   and predecessors, plus `successor_ids` (the project's steps that wait for it). Every global
   reader of templates (Workflow Settings, lead times, the global add step's letter and order, the
   template editor, apply) reads `project_id IS NULL` only. The project's own step row
   (`project_workflow_steps`) is created as usual, so pins, timing, progress, exclusion and manual
   weeks work on it unchanged.
2. **Fields.** Name (unique within the project's steps), kind (design / lab / elapsed), "after"
   step (display position), predecessors (default: the "after" step), successors (default: the steps
   that waited for the "after" step), weeks 0..104, and lab hold weeks for a lab step.
3. **Position and precedence.** As R64-4 / R64-5, but for this project only: the project's later
   step rows shift by one in `sequence_order`, and the successors wait for the new step **in this
   project only**. Cycles are refused (422 `CYCLE`).
4. **Scheduling.** The engine treats it like any step of its kind (R64-9). It is outside the effort
   split (weight 0), so a typed effort figure never resizes it. A lab project-only step needs a
   chamber whose `allowed_stages` include it; by default none does, so a lab step with weeks > 0 is
   LEFT_OUT `no_chamber` until a Super Admin ticks a chamber (same as R64-9). The add dialog warns.
5. **Edit and remove.** Name, weeks and precedence can be edited. Remove deletes the project's step
   row and marks the template row removed (`removed_at`); its id is never reused. Stored runs keep
   their rows (I14). Every add, edit and remove is audit-logged and recalculates the project.
6. **Limit.** At most 10 project-only steps per project (live ones).
7. **What-if and CP-SAT.** The What-if keeps project-only steps (they are part of the project's
   plan). CP-SAT sends such projects through the greedy fallback. The Excel plan import ignores
   them.

Binding text: DOMAIN_RULES "Project-only steps (ADR 0078)", R69-1 … R69-10, I74.

## Consequences

- Adding a project-only step at 0 weeks with the default precedence leaves that project's plan
  unchanged (I74) and never touches another project.
- Removing one is the only way a step leaves a plan; workflow-wide added steps still cannot be
  removed (OQ #127).
