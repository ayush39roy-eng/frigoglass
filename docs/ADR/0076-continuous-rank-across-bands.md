# ADR 0076 — Rank numbers run on across priority bands

- **Status:** **Accepted** (owner, 2026-12-18): "the ranking in P1 P2 should not be separate, it
  should be continuous, like if P1 last is 32 then P2 first should be 33". Owner answers the same day:
  - both the global rank and the hub rank run on across bands;
  - typing a rank moves the project inside its own band only. To change band you change the
    priority, as today.
- **Amends:** ADR 0050 (band rank) and ADR 0064 / ADR 0068 (rank on registration, hub rank). These
  change the **number shown and typed** only.
- **Does not change:** the stored `projects.band_rank` (dense 1..n per band), the scheduling order,
  the board's drag-and-drop (it is relative), I37. There is no migration and no schedule change.

## Decision

1. **Overall rank (served, derived).** Bands are taken in priority order P1 → P2 → P3 → P4 → Q,
   over the ranked projects only (`band_rank IS NOT NULL`, full band, every hub).
   `overall_rank = band_rank + (number of ranked projects in every higher band)`. So if P1 has 32
   ranked projects, P1's last is 32 and P2's first is 33.
2. **Hub overall rank (served, derived).** The same rule inside one hub:
   `hub_overall_rank = hub_rank + (number of ranked projects of the same hub in every higher band)`.
3. **Band range (served).** Every ranked row also serves the range its band covers:
   `overall_rank_first` / `overall_rank_last`, and `hub_overall_rank_first` / `hub_overall_rank_last`.
   This lets the form say "P2 ranks are 33–60" without any arithmetic in the browser.
4. **Display.** Every place that shows a rank (Priority board, Projects register, registration form,
   Workspace, Dashboard register, exports) shows the overall numbers in place of the per-band ones,
   keeping the ADR 0068 display rule: the hub number first, the global number on hover, and the hub
   number only when a hub filter is active.
5. **Typing a rank.** The rank write endpoints also accept the overall numbers
   (`to_overall_rank`, `to_hub_overall_rank`). The server converts them to the in-band position. A
   number outside the project's own band range gives 422 `RANK_OUTSIDE_BAND`, and the message names
   the range. The old in-band fields keep working.
6. **Not ranked stays not ranked.** Projects with `band_rank = NULL` (Draft, On Hold, Cancelled,
   Commercialized, not applicable) show no number and do not shift anyone's number.

Binding text: DOMAIN_RULES "Continuous rank (ADR 0076)", R67-1 … R67-7, I72.

## Consequences

- When a project enters or leaves P1, every rank number in P2 and below moves by one. This is
  expected: it is a position, not an id.
- A Hub Planner can work out how many other-hub projects sit in higher bands (the gap between the
  hub and overall numbers). This is the same class as the ADR 0050 addendum (L-1) and is accepted.
