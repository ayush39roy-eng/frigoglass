# API contract — P63: Passed steps

Source of truth: DOMAIN_RULES "Passed steps" (R63-1 … R63-8, I68) and ADR 0072 (Accepted
2026-11-25). Hand-off from P63-T03 (backend) to P63-T04 (frontend). There is no new request
field: "passed" is derived from existing data (R63-8).

A step is **passed** when the project has already moved beyond it: it is Not Started, not skipped,
and some later started step (In Progress / Blocked / Done) starts strictly later in the project's
own unconstrained timeline (R63-1). The run books nothing for it (R63-2). Its stored stage stays
Not Started (R63-4).

## 1. Storage (migration `p72a_passed_steps`)

| Table | Column | Type |
|---|---|---|
| `schedule_run_project_steps` | `passed` | `boolean NOT NULL DEFAULT false` |

- Rows written before p72a read `false`.
- A passed row has `duration_weeks = 0` and `start_week = end_week` = the marker week. The marker
  is the smallest `actual_start_week` among the started steps that pass the step. The row has
  `assigned_engineer_id`, `assigned_chamber_id` and `lab_hold_weeks` NULL, and `skipped = false`.
- R63-7 one-off data fix (in the same migration): 26-S0596-14 / PDD-K goes back to Not Started,
  guarded. See the migration docstring.
- Downgrade drops the column only.

## 2. `GET /gantt` — `GanttStepRow`

| Field | Type | Meaning |
|---|---|---|
| `passed` | `boolean` (default `false`) | The active run's row is passed. |

On a passed row:

- `status` is the stored `Not Started`, and `percent_complete` is 0.
- `duration_weeks = 0`, and `planned_start_week == planned_end_week` = the marker week.
- `assigned_engineer_name`, `assigned_chamber_code`, `room_start_week` and `room_end_week` are
  null, and `lab_hold_weeks` is 0 on a lab step.
- `current_length_weeks` is the step's own length (pin / `eff` rule), not the 1-week marker
  window.

Draw it as a 0-length marker labelled **"Passed (not recorded)"**, with no week count (P63-T04).
Unplaced rows (`include_unplaced`) are always `false`.

`weekly_active_counts`, `current_step_counts`, the `start` sort, the project's
`design_weeks` / `lab_weeks` / `total_weeks` and `last_finish_week` ignore passed rows, the same way
they ignore skipped rows.

## 3. Readers (no shape change)

| Surface | Passed step |
|---|---|
| `current_step_code` (register popup `/projects/{id}/register-steps`, `/dashboard/projects`, Gantt `current_step` filter, cards) | Skipped over (R63-3). Computed from the live rows. |
| `/projects/{id}/workspace` `stages[].remaining_weeks` | 0 (I25). |
| `progress_pct` (Workspace, cards, Dashboard) | Counts as complete (I12). |
| Demand (`/capacity`, I25 remaining) | 0. |
| Capacity booked, utilisation matrix, planning load, Priority-board remaining, lab load | Nothing (I68). |
| Tracking / check-in "due" | Never due. A check-in on it still works (R63-4). |

## 4. Exports

- **Gantt export** (`/exports/gantt`, CSV and XLSX "Gantt data" sheet): new column `step_status`,
  labelled **"Step status"** and placed after `skipped`. It holds the live stage status, or
  `Passed (not recorded)` on a passed row. On the drawn Gantt sheet, a passed step has no bar,
  blank start/end cells, and the label suffix ` (Passed (not recorded))`.
- **What-if export** "Gantt data": new column `step_status`, placed after `skipped`. It holds
  `Passed (not recorded)` on a passed row and is blank otherwise. The chart is drawn as above.
- **Plan-import result export:** unchanged. Its served shape carries no `passed` flag (engine
  note, R63-8 hash parity). A passed step shows there as duration 0 / span 0.
