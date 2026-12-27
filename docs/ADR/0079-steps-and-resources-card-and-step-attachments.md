# ADR 0079 — "Steps & resources" card on the project page; files and links per step

- **Status:** **Accepted** (owner, 2026-12-26). Owner words: "where is the option coming for selecting
  engineer to resources and for n days or n weeks and them being highest priority and also edit or
  add step option for each project and also add files or links for each step and all doesn't show on
  screen".
- **Amends:** ADR 0077 (step helpers were edited only inside the project Edit form) and ADR 0078
  (the project-only steps card sat at the bottom of the left column). Project files (P9, ADR 0012)
  gain an optional step.
- **Does not change:** scheduling. No engine input, run, key-2 order or booking changes. Helpers and
  project-only steps keep the P67–P69 write paths, rules and permissions. Financial fields are
  untouched. The "Ask the agent" panel is not extended (the client has a no-LLM policy).

## Context

P67–P69 shipped and are live, but the owner, signed in as Admin on a project page, could not find
any of it. The helper picker is only in the Edit form. The steps card is below the long
Prioritization Scoring table. The Multi-resource badge appears only after a Recalculate and is not
explained. Files and links per step did not exist.

## Decision

1. **One card, high on the page.** A full-width "Steps & resources" card goes directly under the
   header, the plan-week and read-only notices, and above everything else on the page (above the Ask
   the agent panel and the two-column body). It replaces the old "Steps of this project" placement.
   It lists every live step of the project in row order. Each row shows the step id, name, kind and
   plan weeks, the "This project only" mark, its helpers (engineer name + N weeks / N days), and its
   files and links.
2. **Who sees what.** The card is built from the workspace read (Project Workspace READ), so every
   workspace reader, including Engineer and Executive Viewer, sees steps, helpers and attachments
   read-only. The `GET /projects/{id}/steps` call (Project Registration READ) is made only for users
   who have that permission. Nobody gets a false 403 (keeps P67-69-R03).
3. **Row actions** (shown only to those allowed, the server re-checks):
   - *Helpers* on a design step: "Add helper" / "Edit helpers" opens a small dialog for that step.
     It saves through the existing `PATCH /projects/{id}` `step_helpers` (whole list; the other
     steps' helpers are sent back unchanged) with `base.step_helpers` (ADR 0059). Same gate as the
     Edit form: `project_workspace.write && project_registration.write`. Same codes and copy.
   - *Project-only steps*: "Add step to this project" in the card header; Edit / Remove on PS rows.
     Existing dialog and endpoints (ADR 0078), same gate.
   - *Attach file* and *Add link* on every step: same permission as uploading a project file
     (Workspace WRITE, or a project Editor grant). Removing a link and moving a file to another
     step (or off the step) needs the same permission as editing a project file (Workspace WRITE,
     or a project Admin grant).
4. **Explanation.** The card shows one line: "Projects with a helper or 2+ leaders are scheduled
   first, with the VIP group, after the next Recalculate." The Multi-resource badge in the header
   gets the same sentence as its description. When the project has helpers or 2+ leaders but the
   served `multi_resource` is still false, the card says a Recalculate is needed for it to apply.
5. **Files per step.** `project_files.step_id` (nullable, string up to 10, no FK) is added. Upload
   accepts an optional `step_id`; the file PATCH accepts `step_id` (a value attaches, `null`
   detaches to the project level). Files stay in MinIO exactly as today and stay listed in the Files
   panel, with the step shown.
6. **Links per step.** New table `project_step_links` (id, project_id FK, step_id, url, title,
   created_by_user_id, created_at, removed_at, removed_by_user_id). Remove is a soft remove
   (`removed_at`), never a DELETE. URL rules: trimmed, 1..2048 characters, scheme `http` or `https`
   only (case-insensitive), a host is required, no whitespace or control characters, no user:password
   part; `javascript:`, `data:`, `vbscript:`, `file:` and every other scheme are refused (422
   `BAD_URL`). Title 1..200 characters (defaults to the host). At most 50 live links per step (422
   `LINK_LIMIT`). Links render as plain text in `<a href target="_blank" rel="noopener noreferrer">`;
   no `dangerouslySetInnerHTML`.
7. **Step ids.** Every step-id input matches `^((PDD|OEM)-[A-Z]|PS-[1-9][0-9]{0,6})$` and must be a
   live step of the project on write (the project's workflow steps plus its live project-only
   steps); otherwise 422 `STEP_NOT_IN_PROJECT`.
8. **Removed and other-workflow steps (no silent orphans).** Removing a project-only step does
   **not** delete or move its files and links. They keep their `step_id` (PS ids are never reused)
   and the card lists them in a last group, "From removed or earlier steps", where they can be moved
   to another step, detached (files) or removed (links). The same group catches attachments of a step
   that left the project's workflow after a hub change. The remove-step confirmation states how many
   files and links will move to that group. Nothing is written to attachments by a step removal.
9. **Audit.** `project_file.upload` and `project_file.update` record `step_id` in their states.
   New actions `project_step_link.add` and `project_step_link.remove` record project id, step id,
   the link's host and title length, never the full URL query string (a URL may carry tokens).
10. **Gantt.** The step details show "N files, M links" when the step has any, if it can be served
    with one grouped count query per Gantt read; otherwise this is a logged follow-up.
11. **Migration.** Additive and schema-only (one nullable column, one new table, indexes). No UPDATE,
    DELETE or reseed of hosted rows. The downgrade refuses while any link row exists or any file has a
    `step_id`.

Binding text: DOMAIN_RULES "Steps & resources card and step attachments (ADR 0079)", R70-1 … R70-10,
I75.

## Consequences

- The owner finds helpers, project-only steps and attachments in one place at the top of the page.
- No schedule moves: attachments are not engine input (I75).
- On the Render demo, file upload depends on object storage being configured there; links do not.
