"""P3-T07 (qa-inspector): contract tests confirming the real FastAPI OpenAPI
schema matches the hand-authored `// PLACEHOLDER` frontend TS types that every
P4 surface (Dashboard/Capacity/Matrix/Gantt) built against, per
`docs/IMPLEMENTATION_PLAN.md` P3-T07.

`frontend/`'s `api/types.ts` files were hand-authored by guessing at the
backend's Pydantic response shapes, because P3-T07 (this task) did not exist
yet when P4-T02..T05 were built (see each surface's own docs/MEMORY.md entry).
Since there is no generated OpenAPI TS client in this repo (see
`frontend/src/types/README.md`), this module is the mechanical check that
those hand-authored shapes have not drifted from the real schema.

Method: `api.main.app.openapi()` is generated fully in-process (FastAPI's
schema builder introspects the registered Pydantic models; it does not touch
the database, Redis, or any network resource), so this needs no
testcontainers fixture at all — it runs as a fast, DB-free unit test. Each
frontend `api/types.ts` file is parsed with a small brace-matching TS
interface parser (`_extract_ts_interfaces`, tested directly below) to get its
declared field set, `extends` included. For every (backend schema, frontend
interface) pair this task has identified as a full mirror, the two field-name
sets (and required-ness) must match EXACTLY — extra or missing fields on
either side fail the test with the concrete diff. A short explicit allowlist
covers the few interfaces that are DELIBERATE partial mirrors (documented in
their own frontend docstring, e.g. `FreezeToggleResponse` is a
`ProjectRead` subset "only the fields the surface reads are typed") — those
are checked as a subset relationship instead of full equality, never skipped
outright.

This test module owns no application code — it is read-only over both
`backend/schemas/*.py` (via the OpenAPI schema, not by re-parsing the source)
and `frontend/src/surfaces/*/api/types.ts` (via the small parser below). It
must never import anything from `backend/scheduling/` and does not touch it.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest

from api.main import app

FRONTEND_SRC = Path(__file__).resolve().parent.parent.parent / "frontend" / "src"


# --------------------------------------------------------------------------
# A small, purpose-built TS interface parser. Good enough for this repo's
# hand-authored `api/types.ts` files (no nested-brace field types like
# `{ foo: { bar: string } }` appear in any of them today; if one ever does,
# this brace-matching approach still finds the correct outer boundary since it
# counts `{`/`}` characters rather than assuming a single-line body).
# --------------------------------------------------------------------------


def _strip_ts_comments(src: str) -> str:
    src = re.sub(r"/\*.*?\*/", "", src, flags=re.DOTALL)
    src = re.sub(r"//[^\n]*", "", src)
    return src


def _extract_ts_interfaces(path: Path) -> dict[str, dict[str, Any]]:
    """Parse every `export interface Name (extends Parent(, Parent2)*)? { ... }`
    block in a TS file.

    Returns ``{interface_name: {"extends": [...], "fields": {field_name:
    {"optional": bool, "type": str}}}}``. `extends` is NOT resolved here
    (fields from a parent interface are not merged in) — callers that need
    the flattened field set call `_resolve_ts_fields` below.
    """
    raw = path.read_text()
    out: dict[str, dict[str, Any]] = {}
    for m in re.finditer(r"export interface (\w+)(?:\s+extends\s+([\w,\s]+))?\s*\{", raw):
        name = m.group(1)
        extends = [e.strip() for e in (m.group(2) or "").split(",") if e.strip()]
        start = m.end()
        depth = 1
        i = start
        while depth > 0 and i < len(raw):
            if raw[i] == "{":
                depth += 1
            elif raw[i] == "}":
                depth -= 1
            i += 1
        body = _strip_ts_comments(raw[start : i - 1])
        fields: dict[str, dict[str, Any]] = {}
        for stmt in body.split(";"):
            stmt = stmt.strip()
            if not stmt:
                continue
            fm = re.match(r"(\w+)(\?)?\s*:\s*(.+)", stmt, flags=re.DOTALL)
            if not fm:
                continue
            fname, optional, ftype = fm.group(1), bool(fm.group(2)), fm.group(3).strip()
            fields[fname] = {"optional": optional, "type": ftype}
        out[name] = {"extends": extends, "fields": fields}
    return out


def _resolve_ts_fields(
    interfaces: dict[str, dict[str, Any]], name: str
) -> dict[str, dict[str, Any]]:
    """Flatten `extends` chains for `name` within `interfaces` (same file)."""
    info = interfaces[name]
    fields: dict[str, dict[str, Any]] = {}
    for parent in info["extends"]:
        if parent in interfaces:
            fields.update(_resolve_ts_fields(interfaces, parent))
    fields.update(info["fields"])
    return fields


def _ts_type_imports(path: Path) -> dict[str, Path]:
    """Map each name in a file's `import type { A, B } from '@/...'` statements
    to the imported `.ts` file (`@/` is `frontend/src/`). Only the `@/` alias is
    resolved; that is the only form the `api/types.ts` files use.
    """
    out: dict[str, Path] = {}
    raw = path.read_text()
    for m in re.finditer(r"import\s+type\s*\{([^}]*)\}\s*from\s*'@/([^']+)'", raw):
        target = FRONTEND_SRC / f"{m.group(2)}.ts"
        for name in m.group(1).split(","):
            name = name.strip()
            if name:
                out[name] = target
    return out


def _resolve_ts_fields_with_imports(path: Path, name: str) -> dict[str, dict[str, Any]]:
    """`_resolve_ts_fields`, but a parent interface that is not declared in
    `path` is looked up in the file it is imported from (P9-R04: the §7
    `WorkspaceProject extends ProjectRead` crosses files). A parent that can be
    found in neither place fails loudly instead of being silently dropped.
    """
    interfaces = _extract_ts_interfaces(path)
    imports = _ts_type_imports(path)
    info = interfaces[name]
    fields: dict[str, dict[str, Any]] = {}
    for parent in info["extends"]:
        if parent in interfaces:
            fields.update(_resolve_ts_fields_with_imports(path, parent))
        elif parent in imports and imports[parent].exists():
            fields.update(_resolve_ts_fields_with_imports(imports[parent], parent))
        else:
            raise AssertionError(f"{path}: cannot resolve `extends {parent}` of {name}")
    fields.update(info["fields"])
    return fields


def _ts_type_is_nullable(ts_type: str) -> bool:
    """True when a TS field type admits `null` (a `| null` union member)."""
    return re.search(r"(^|\|)\s*null\s*($|\|)", ts_type) is not None


# --------------------------------------------------------------------------
# OpenAPI-side helpers.
# --------------------------------------------------------------------------


def _openapi_schemas() -> dict[str, Any]:
    schema = app.openapi()
    components: dict[str, Any] = schema["components"]
    schemas: dict[str, Any] = components["schemas"]
    return schemas


def _backend_fields(schema_name: str) -> tuple[set[str], set[str]]:
    """Returns (all_property_names, required_property_names) for a component
    schema, resolving a top-level `allOf: [{$ref: ...}]` wrapper if present
    (Pydantic v2 emits that shape for models with a field-level description
    override; none of the schemas checked here currently need it, but this
    keeps the helper robust rather than silently mis-reading such a shape).
    """
    schemas = _openapi_schemas()
    node = schemas[schema_name]
    if "allOf" in node and "properties" not in node:
        # Merge every $ref'd component in the allOf list.
        props: dict[str, Any] = {}
        required: set[str] = set()
        for sub in node["allOf"]:
            ref = sub.get("$ref")
            if ref:
                sub_name = ref.rsplit("/", 1)[-1]
                sub_node = schemas[sub_name]
                props.update(sub_node.get("properties", {}))
                required |= set(sub_node.get("required", []))
        return set(props.keys()), required
    props = node.get("properties", {})
    required = set(node.get("required", []))
    return set(props.keys()), required


def _backend_nullable_fields(schema_name: str) -> set[str]:
    """Property names whose OpenAPI schema admits `null` (Pydantic v2 emits
    `anyOf: [..., {"type": "null"}]` for `X | None`)."""
    node = _openapi_schemas()[schema_name]
    out: set[str] = set()
    for fname, prop in node.get("properties", {}).items():
        variants = prop.get("anyOf") or prop.get("oneOf") or [prop]
        if any(v.get("type") == "null" for v in variants):
            out.add(fname)
    return out


# Response fields the backend declares nullable where the TS mirror is
# knowingly non-null. Each entry needs a reason. Request schemas (`*Request`)
# are exempt from the nullability check altogether: a TS request type that is
# narrower than the server accepts is stricter, not unsafe.
_NULLABILITY_ALLOWLIST: dict[tuple[str, str], str] = {
    # P43-T04: a request body named `*In`, so the `*Request` exemption misses it.
    # The browser omits a blank name and never sends null (whatif-export.ts).
    ("SimulateExportIn", "name"): "request body; TS narrower than the server accepts",
    # Deprecated P3-era aliases, typed `?: number` and never read by the
    # frontend. `api/routers/capacity.py` always fills them with numbers.
    ("HubCapacityRow", "design_capacity_weeks"): "deprecated alias, never read",
    ("HubCapacityRow", "lab_capacity_units"): "deprecated alias, never read",
    ("HubCapacityRow", "lab_load_units"): "deprecated alias, never read",
}


# Backend response fields served ahead of their frontend mirror. An "exact"
# row tolerates exactly these as "only in backend" until the frontend task
# named in the reason adds them; that task removes the entry (a stale entry
# fails `test_pending_frontend_fields_are_still_pending`).
#: P42-T04 mirrored every P42-T03 field (docs/API_CONTRACT_P42.md) and
#: emptied this list.
#: P62-T05 mirrored every P62-T04 room-weeks field (docs/API_CONTRACT_P62.md
#: §3–§5) and emptied this list.
_PENDING_FRONTEND_FIELDS: dict[tuple[str, str], str] = {
    # P66-T03 (ADR 0075 R66-1): the leader team on the Matrix and Gantt
    # project rows; mirrored by P66-T04 or a follow-up.
    ("PriorityMatrixRow", "leaders"): "P66-T04 frontend mirror",
    ("GanttProjectRow", "leaders"): "P66-T04 frontend mirror",
    # P67-T03 mirrored every P67-T02 continuous-rank field (ADR 0076) and
    # removed its entries.
    # P68-T05 / P69-T04 mirrored every P68-T04 / P69-T03 field (ADR 0077 /
    # 0078) and removed their entries.
    # P70-T03 mirrored every P70-T02 field (ADR 0079) and removed its entries.
}


# Backend response fields REMOVED ahead of their frontend mirror. An "exact"
# row tolerates exactly these as "only in frontend" until the frontend task
# named in the reason drops them; that task removes the entry (a stale entry
# fails `test_pending_frontend_removals_are_still_pending`).
_PENDING_FRONTEND_REMOVALS: dict[tuple[str, str], str] = {
    # P67-69-R01 (security L-1, OQ #8): the frontend follow-up dropped
    # `GanttStepHelper.fte` / `.effort` from the TS mirror and removed their
    # entries. Kept (empty) for the exact-mode drift check and future use.
}


# --------------------------------------------------------------------------
# Per-surface (frontend file, mapping) tables.
#
# mode="exact": the TS interface must declare exactly the backend schema's
#   field set, and its required (non-`?`) fields must exactly equal the
#   backend's `required` list.
# mode="subset": the TS interface is a DELIBERATE partial mirror (its own
#   docstring in `api/types.ts` says so) — every TS field must exist on the
#   backend schema with the same required/optional-vs-nullable posture, but
#   the backend schema may have additional fields the TS interface omits.
# --------------------------------------------------------------------------

_DASHBOARD_TS = FRONTEND_SRC / "surfaces" / "dashboard" / "api" / "types.ts"
_CAPACITY_TS = FRONTEND_SRC / "surfaces" / "capacity" / "api" / "types.ts"
_MATRIX_TS = FRONTEND_SRC / "surfaces" / "matrix" / "api" / "types.ts"
_GANTT_TS = FRONTEND_SRC / "surfaces" / "gantt" / "api" / "types.ts"
# P9-T03: the P9 surfaces (docs/API_CONTRACT_P9.md §1-§3, §6).
_SESSION_TS = FRONTEND_SRC / "lib" / "api" / "session.ts"
_ADMIN_USERS_TS = FRONTEND_SRC / "surfaces" / "admin-users" / "api" / "types.ts"
_WORKFLOW_SETTINGS_TS = FRONTEND_SRC / "surfaces" / "workflow-settings" / "api" / "types.ts"
_REGISTRATION_TS = FRONTEND_SRC / "surfaces" / "registration" / "api" / "types.ts"
# P9-R04: contract §7 (Project Workspace), notifications, and the planning
# surface's chamber/engineer/run types — absent from this table until the P9
# gate found the gap (P9-T05 item 3).
_WORKSPACE_TS = FRONTEND_SRC / "surfaces" / "project-workspace" / "api" / "types.ts"
_NOTIFICATIONS_TS = FRONTEND_SRC / "lib" / "api" / "notifications.ts"
_PLANNING_TS = FRONTEND_SRC / "surfaces" / "planning" / "api" / "types.ts"
# P11 (docs/API_CONTRACT_P11.md §1–§3): priority move and the run change list.
_PRIORITY_MOVE_TS = FRONTEND_SRC / "lib" / "api" / "priority-move.ts"
# P12-T03 / P12-T05 (docs/API_CONTRACT_P12.md §2, §5, §6).
_CHECKINS_TS = FRONTEND_SRC / "lib" / "api" / "check-ins.ts"
_PRIORITY_BOARD_TS = FRONTEND_SRC / "surfaces" / "priority-board" / "api.ts"
# P35-T02: the Projects register batch save (`POST /projects/register-edits`).
_REGISTER_EDITS_TS = FRONTEND_SRC / "surfaces" / "projects" / "api" / "register-edits.ts"
# P14 (ADR 0027): the `/vip` surface was deleted; the P12 mirrors moved to
# `lib/api/vip.ts` together with the P14 VIP board types.
_VIP_TS = FRONTEND_SRC / "lib" / "api" / "vip.ts"
# P18-T03 (docs/API_CONTRACT_P18.md section 9): the What-if planner.
_WHATIF_TS = FRONTEND_SRC / "surfaces" / "planning" / "api" / "whatif-types.ts"
# P29-T03: shared reference data (`GET /hubs`, `GET /reference/project-types`).
_REFERENCE_TS = FRONTEND_SRC / "lib" / "api" / "reference.ts"
# P68-T05 (ADR 0077): the step helper read / write shapes.
_STEP_HELPERS_TS = FRONTEND_SRC / "lib" / "step-helpers.ts"
# P69-T04 (ADR 0078): `/projects/{id}/steps` (project-only steps).
_PROJECT_STEPS_TS = FRONTEND_SRC / "lib" / "api" / "project-steps.ts"

# (frontend file, ts interface name, backend openapi schema name, mode)
CONTRACT_TABLE: list[tuple[Path, str, str, str]] = [
    # --- Dashboard (backend/schemas/dashboard.py + schedule_run.py) ---
    (_DASHBOARD_TS, "PipelineTotals", "PipelineTotals", "exact"),
    (_DASHBOARD_TS, "StatusOverview", "StatusOverview", "exact"),
    (_DASHBOARD_TS, "HubTypePipelineRow", "HubTypePipelineRow", "exact"),
    # P9-F02: back to "exact" (the temporary "subset" is over; the TS mirror
    # now carries `blocked` / `blocked_count`, same as the backend schema).
    (_DASHBOARD_TS, "CompletingWithinYearRow", "CompletingWithinYearRow", "exact"),
    (_DASHBOARD_TS, "CompletingWithinYear", "CompletingWithinYear", "exact"),
    (_DASHBOARD_TS, "PriorityDeliveryBand", "PriorityDeliveryBand", "exact"),
    # Owner request 2026-11-16: per-country delivery buckets.
    (_DASHBOARD_TS, "DeliveryRegionRow", "DeliveryRegionRow", "exact"),
    (_DASHBOARD_TS, "ProjectFilterRow", "ProjectFilterRow", "exact"),
    (_DASHBOARD_TS, "ProjectFilterResult", "ProjectFilterResult", "exact"),
    # P13 (docs/API_CONTRACT_P13.md §2–§3): country chips and register facets.
    (_DASHBOARD_TS, "RegionSummaryRow", "RegionSummaryRow", "exact"),
    (_DASHBOARD_TS, "RegionSummary", "RegionSummary", "exact"),
    # P13-T10 (docs/API_CONTRACT_P13.md §5): Dashboard analytics. The generic
    # TS `AnalyticsBucket<K>` is not parsed (generic header); its backend side
    # is pinned by `tests/test_p13_slice_a.py`.
    (_DASHBOARD_TS, "DashboardAnalytics", "DashboardAnalytics", "exact"),
    (_DASHBOARD_TS, "CompletingHubTypeCell", "CompletingHubTypeRow", "exact"),
    (_DASHBOARD_TS, "CompletingByTypeRow", "CompletingByTypeRow", "exact"),
    (_DASHBOARD_TS, "CompletingByHubRow", "CompletingByHubRow", "exact"),
    # P9-R04: back to "exact" (the P9-R02 temporary "subset" is over; the TS
    # mirror now carries `solver_status: string | null`).
    (_DASHBOARD_TS, "ScheduleRunSummary", "ScheduleRunSummary", "exact"),
    # --- Capacity (backend/schemas/capacity.py + schedule_run.py) ---
    # P29-T01 (ADR 0042, docs/API_CONTRACT_P29.md): `HubCapacityRow` gains `members` +
    # `selected_member`; `HubP1Fill` and `DesignHubSummary` gain `members` +
    # `selected_member` (+ `not_counted_engineer_count`); `EngineerRead`,
    # `EngineerCreateRequest`, `EngineerResourceLoad` and `EngineerUtilizationRow`
    # gain `counts_in_capacity`; `ProjectRead` / `WorkspaceProject` gain
    # `leader_is_provisional`. Red until P29-T03 mirrors them.
    # P45-T01 (D45-1/D45-2) adds `design_demand_by_priority`,
    # `lab_demand_by_priority`, `design_remaining_by_priority`,
    # `lab_remaining_by_priority`, `design_need_p1_weeks`,
    # `design_need_p1_p2_weeks`, `lab_need_p1_weeks`, `lab_need_p1_p2_weeks`:
    # red until P45-T02 mirrors them in `capacity/api/types.ts`.
    (_CAPACITY_TS, "HubCapacityRow", "HubCapacityRow", "exact"),
    # P29-T03 (ADR 0042): the Greece row's members breakdown. P30-T02 (ADR 0041
    # R12) adds `design_load_remaining_weeks`, `design_load_booked_weeks`,
    # `booked_project_count`: red until P30-T03 mirrors them.
    (_CAPACITY_TS, "CapacityHubMember", "CapacityHubMember", "exact"),
    (_REFERENCE_TS, "Hub", "HubRead", "exact"),
    (_REFERENCE_TS, "ProjectTypeRead", "ProjectTypeRead", "exact"),
    # P42-T04 (API_CONTRACT_P42 §1): `GET /reference/priorities`.
    (_REFERENCE_TS, "PriorityBandRead", "PriorityBandRead", "exact"),
    (_REFERENCE_TS, "CurrencyRate", "CurrencyRateRead", "exact"),
    # P30-T03: the prototype-era `base_weeks` shape was replaced by the served one.
    (_REFERENCE_TS, "WorkflowStepTemplate", "WorkflowStepTemplateRead", "exact"),
    (_CAPACITY_TS, "CapacityChamberRow", "CapacityChamberRow", "exact"),
    (_CAPACITY_TS, "HubCapacitySummary", "HubCapacitySummary", "exact"),
    # P11 (docs/API_CONTRACT_P11.md §4, ADR 0016): the Europe / India roll-up.
    (_CAPACITY_TS, "CapacityArea", "CapacityArea", "exact"),
    (_CAPACITY_TS, "ClassBreakdownRow", "ClassBreakdownRow", "exact"),
    (_CAPACITY_TS, "ClassBreakdown", "ClassBreakdown", "exact"),
    # P13-T11 (docs/API_CONTRACT_P13.md §6): the priority and per-hub splits.
    (_CAPACITY_TS, "PriorityLoadSplit", "PriorityLoadSplit", "exact"),
    (_CAPACITY_TS, "PriorityCountSplit", "PriorityCountSplit", "exact"),
    (_CAPACITY_TS, "ClassHubSplit", "ClassBreakdownHubRow", "exact"),
    # P13-T11 addendum: served portfolio totals (design per hub, lab per region once).
    (_CAPACITY_TS, "CapacityTotals", "CapacityTotals", "exact"),
    # --- P19-T03/T04: served days on the Capacity surface (API_CONTRACT_P19 §1) ---
    (_CAPACITY_TS, "YearRemaining", "YearRemaining", "exact"),
    (_CAPACITY_TS, "LabRegionCapacityRow", "LabRegionCapacityRow", "exact"),
    # This is the known P3-T09 GDPR-remediation drift this task exists to
    # catch: `EngineerWeekLoad.name` was removed server-side; the frontend
    # type was fixed in this same task to match. `mode="exact"` here is
    # deliberate — this must stay a hard failure if it ever regresses.
    (_CAPACITY_TS, "EngineerWeekLoad", "EngineerWeekLoad", "exact"),
    (_CAPACITY_TS, "ChamberWeekLoad", "ChamberWeekLoad", "exact"),
    (_CAPACITY_TS, "UtilizationMatrix", "UtilizationMatrix", "exact"),
    # P15-T01 (ADR 0028): the Engineers x Weeks mirrors are added by
    # frontend-builder in parallel; each row below is appended after the table
    # (`_P15_PENDING`) only once the TS interface exists, so this does not
    # break the build while the mirror is in flight. Once declared, it is held "exact".
    # P9-R04: back to "exact" (the P9-R02 temporary "subset" is over; the TS
    # mirror now carries `solver_status: string | null`).
    (_CAPACITY_TS, "ScheduleRunSummary", "ScheduleRunSummary", "exact"),
    # --- Matrix (backend/schemas/priority.py) ---
    (_MATRIX_TS, "PriorityMatrixRow", "PriorityMatrixRow", "exact"),
    # P34-T01 (D34-4): `PriorityMatrixRow.last_score_version` is a nullable
    # `LastScoreVersion`; `ScenarioApplyRunSummary` (and so the Detail) gains
    # `project_count`. Red here until P34-T02 mirrors them.
    (_MATRIX_TS, "LastScoreVersion", "LastScoreVersion", "exact"),
    (_MATRIX_TS, "PriorityPortfolioSummary", "PriorityPortfolioSummary", "exact"),
    # P16-T01 (ADR 0029): the served dimension table and per-row points.
    (_MATRIX_TS, "ScoringDimension", "DimensionInfo", "exact"),
    (_MATRIX_TS, "ScoringDimensionTable", "PriorityDimensionsResponse", "exact"),
    (_MATRIX_TS, "DimensionPoints", "DimensionPoints", "exact"),
    (_MATRIX_TS, "PriorityScoreUpdateRequest", "PriorityScoreUpdateRequest", "exact"),
    # P47-R03 (QA-2): the body actually sent to `PUT /priorities/{id}`
    # (`hard_gates` optional, sent only when the gates change). Same backend
    # schema; P48-T03 (QA48-1).
    (_MATRIX_TS, "PriorityScoreChangeBody", "PriorityScoreUpdateRequest", "exact"),
    (_MATRIX_TS, "PriorityScoreRead", "PriorityScoreRead", "exact"),
    # P21-T01 (docs/API_CONTRACT_P21.md §3-§5): rubric scores on rows, band
    # distribution and compare. TS names are P21-T02's; rows stay red until it mirrors
    # the served field names (and `PriorityMatrixRow.dimension_scores` above).
    (_MATRIX_TS, "DimensionScore", "DimensionScore", "exact"),
    (_MATRIX_TS, "BandDistributionEntry", "BandShare", "exact"),
    (_MATRIX_TS, "ScoreHistogramBucket", "ScoreHistogramBucket", "exact"),
    (_MATRIX_TS, "PriorityDistribution", "PriorityDistribution", "exact"),
    (_MATRIX_TS, "PriorityCompareProject", "PriorityCompareItem", "exact"),
    # The Matrix currency picker reads `currency_code, name, rate_to_eur,
    # configured` of `GET /currency-rates` (deliberate partial mirror).
    (_MATRIX_TS, "CurrencyOption", "CurrencyRateRead", "subset"),
    (_MATRIX_TS, "PriorityCompareResponse", "PriorityCompareResponse", "exact"),
    # P25-T01 (ADR 0036, docs/API_CONTRACT_P25.md): the P1 capacity fill. The
    # row / compare / distribution / summary mirrors above gain fields, and these
    # two are new; all red until P25-T02 mirrors them.
    (_MATRIX_TS, "HubP1Fill", "HubP1Fill", "exact"),
    (_MATRIX_TS, "PriorityCapacityFill", "PriorityCapacityFill", "exact"),
    # P26-T01 (ADR 0037, docs/API_CONTRACT_P26.md §7): the editable scoring
    # rubric. `PriorityMatrixRow`, `PriorityCompareProject`, `PriorityScoreRead`,
    # `PriorityScoreUpdateRequest`, `ScoringDimensionTable`,
    # `ScenarioPriorityScoreChange` and `WorkspacePriorityScore` change shape;
    # the rows below are new. All red until P26-T02 mirrors them.
    (_MATRIX_TS, "ScoringRubric", "ScoringRubricRead", "exact"),
    (_MATRIX_TS, "ScoringRubricDimension", "ScoringRubricDimension", "exact"),
    (_MATRIX_TS, "ScoringRubricDimensionInput", "ScoringRubricDimensionInput", "exact"),
    (_MATRIX_TS, "ScoringRubricUpdateRequest", "ScoringRubricUpdateRequest", "exact"),
    (_MATRIX_TS, "ScoringRubricPreviewRequest", "ScoringRubricPreviewRequest", "exact"),
    (_MATRIX_TS, "ScoringRubricVersions", "ScoringRubricVersionsResponse", "exact"),
    (_MATRIX_TS, "ScoringRubricPreview", "ScoringRubricPreview", "exact"),
    (_MATRIX_TS, "RubricPreviewProject", "RubricPreviewProject", "exact"),
    (_MATRIX_TS, "RubricBandChange", "RubricBandChange", "exact"),
    # --- Matrix: Scenario Apply + Versions & History (backend/schemas/scenario.py,
    # P5-T01/P5-T02/P5-T03) ---
    (_MATRIX_TS, "ScenarioPriorityScoreChange", "ScenarioPriorityScoreChange", "exact"),
    (_MATRIX_TS, "ScenarioApplyRequest", "ScenarioApplyRequest", "exact"),
    (_MATRIX_TS, "ScenarioApplyResponse", "ScenarioApplyResponse", "exact"),
    (_MATRIX_TS, "ScenarioApplyRunSummary", "ScenarioApplyRunSummary", "exact"),
    (_MATRIX_TS, "ScenarioApplyRunDetail", "ScenarioApplyRunDetail", "exact"),
    (_MATRIX_TS, "ScenarioApplyChangeDetail", "ScenarioApplyChangeDetail", "exact"),
    # `ScenarioApplyChangeSummary` (backend) is only ever used as the Pydantic
    # base class of `ScenarioApplyChangeDetail` — no route returns it
    # standalone, so FastAPI's OpenAPI generator never emits it as its own
    # `components/schemas` entry (confirmed by inspecting `app.openapi()`
    # directly: `"ScenarioApplyChangeSummary" not in components["schemas"]`,
    # while `ScenarioApplyChangeDetail` — the only schema that actually goes
    # over the wire — does include exactly these 5 fields plus
    # `before_state`/`after_state`). The frontend interface has the identical
    # base-class-only role (only ever `extends`ed by the frontend
    # `ScenarioApplyChangeDetail`, never constructed standalone either — see
    # `frontend/src/surfaces/matrix/api/types.ts`). Checked as a `"subset"` of
    # `ScenarioApplyChangeDetail`, the actual wire schema that contains it,
    # exactly like `GanttActiveRun` -> `ScheduleRunSummary` below.
    (_MATRIX_TS, "ScenarioApplyChangeSummary", "ScenarioApplyChangeDetail", "subset"),
    # --- Gantt (backend/schemas/gantt.py) ---
    # P33-T12 (docs/API_CONTRACT_P33.md Part G): `GanttStepRow` drops
    # `timing_editable` / `duration_override_weeks` / `start_not_before_week` /
    # `overlap_weeks` and gains `plan_weeks` / `gap_weeks` / `own_effort`;
    # mirrored by P33-T15.
    (_GANTT_TS, "GanttStepRow", "GanttStepRow", "exact"),
    # P66 (ADR 0075 R66-8): one member of a design row's leader team.
    (_GANTT_TS, "GanttLeaderTeamMember", "LeaderRef", "exact"),
    # P68 (ADR 0077 R68-9): one helper booked on a design row.
    (_GANTT_TS, "GanttStepHelper", "GanttStepHelper", "exact"),
    # P68-T05 (ADR 0077): helpers on `ProjectRead` / create / PATCH.
    (_STEP_HELPERS_TS, "StepHelperRead", "StepHelperRead", "exact"),
    (_STEP_HELPERS_TS, "StepHelperWrite", "StepHelperWrite", "exact"),
    # P69-T04 (ADR 0078): project-only steps.
    (_PROJECT_STEPS_TS, "ProjectStepRead", "ProjectStepRead", "exact"),
    (_PROJECT_STEPS_TS, "ProjectStepsRead", "ProjectStepsRead", "exact"),
    (_PROJECT_STEPS_TS, "ProjectStepWriteResponse", "ProjectStepWriteResponse", "exact"),
    (_PROJECT_STEPS_TS, "ProjectStepCreateRequest", "ProjectStepCreate", "exact"),
    (_PROJECT_STEPS_TS, "ProjectStepUpdateRequest", "ProjectStepUpdate", "exact"),
    (_GANTT_TS, "GanttProjectRow", "GanttProjectRow", "exact"),
    (_GANTT_TS, "GanttResponse", "GanttResponse", "exact"),
    # P13-T13 (docs/API_CONTRACT_P13.md §7).
    (_GANTT_TS, "GanttWeeklyActiveCount", "GanttWeeklyActiveCount", "exact"),
    (_GANTT_TS, "FreezeToggleRequest", "FreezeToggleRequest", "exact"),
    # P40-T03b (docs/API_CONTRACT_P40.md §1): `PUT /gantt/step-pins`.
    (_GANTT_TS, "StepPinItem", "StepPinItem", "exact"),
    (_GANTT_TS, "StepPinsRequest", "StepPinsRequest", "exact"),
    (_GANTT_TS, "StepPinChange", "StepPinChange", "exact"),
    (_GANTT_TS, "StepPinsResponse", "StepPinsResponse", "exact"),
    (_GANTT_TS, "StepPinError", "StepPinError", "exact"),
    # P12 (docs/API_CONTRACT_P12.md §3): the Gantt drag's `StepTimingRequest`
    # / `StepTimingResponse` are gone with the endpoint (P33-T13, ADR 0048:
    # it answers 410 `STEP_TIMING_RETIRED`) and their TS mirrors (P33-T15).
    # Deliberate partial mirrors — see each interface's own docstring in
    # `frontend/src/surfaces/gantt/api/types.ts`.
    (_GANTT_TS, "FreezeToggleResponse", "ProjectRead", "subset"),
    (_GANTT_TS, "GanttActiveRun", "ScheduleRunSummary", "subset"),
    # --- P9-T03: session (backend/schemas/session.py) ---
    (_SESSION_TS, "SurfacePermission", "SurfacePermission", "exact"),
    # 2026-09-30 (P10-F03): backend `MeResponse` gained `is_delegate_manager`
    # (the "/me signal for delegation rights" the `/admin/users` route guard
    # ORs into — `frontend/src/app/routes.tsx`). The frontend-builder P10-F03
    # follow-up added the matching TS field
    # (`frontend/src/lib/api/session.ts`), so this is back to an exact match
    # — the "subset" relaxation above was only ever temporary (same "backend
    # landed first" pattern as `UserRead`'s P10-T02/T03 entry below).
    (_SESSION_TS, "MeResponse", "MeResponse", "exact"),
    (_SESSION_TS, "DevUser", "DevUser", "exact"),
    # P37 (API_CONTRACT_P37 §1): `GET /me` `plan_week`. P48-T03 (QA48-1).
    (_SESSION_TS, "PlanWeek", "PlanWeek", "exact"),
    # P46 (ADR 0058 L1): `POST /me/dev-login` body.
    (_SESSION_TS, "DevLoginRequest", "DevLoginRequest", "exact"),
    # --- P9-T03: user / role admin (backend/schemas/user_admin.py) ---
    # `UserUpdateRequest extends Partial<UserCreateRequest>` is not matched by
    # the parser's `extends` regex (generic type argument), so it is not
    # declared as far as this test is concerned; the backend model is
    # covered by tests/test_user_admin_api.py.
    # 2026-09-30 (ADR 0012, P10-T02/P10-T03): backend `UserRead` gained
    # `manager_id` for manager delegation; the P10-T03 frontend task added
    # the matching field to the TS interface
    # (`frontend/src/surfaces/admin-users/api/types.ts`), so this is back to
    # an exact match — the "subset" relaxation above was only ever temporary
    # (same "backend landed first" pattern as
    # `ScenarioApplyChangeSummary`/`GanttActiveRun`).
    (_ADMIN_USERS_TS, "UserRead", "UserRead", "exact"),
    (_ADMIN_USERS_TS, "UserList", "UserList", "exact"),
    (_ADMIN_USERS_TS, "UserCreateRequest", "UserCreateRequest", "exact"),
    (_ADMIN_USERS_TS, "RoleRead", "RoleRead", "exact"),
    # 2026-09-30 (ADR 0012, P10-T02/P10-T03): project access grants
    # (backend/schemas/project_access.py). The frontend types file is the
    # existing `/admin/users` surface's `api/types.ts` (P10-T03's Project
    # Access tab), not a new surface file.
    (_ADMIN_USERS_TS, "ProjectAccessGrantRead", "ProjectAccessGrantRead", "exact"),
    (
        _ADMIN_USERS_TS,
        "ProjectAccessGrantCreateRequest",
        "ProjectAccessGrantCreateRequest",
        "exact",
    ),
    # 2026-09-30 (P10-F02): `GET /users/me/manageable-projects` — the
    # Project Access tab's project picker, re-pointed off `GET /projects`
    # (`schemas/project_access.py::ManageableProjectRead`).
    (_ADMIN_USERS_TS, "ManageableProjectRead", "ManageableProjectRead", "exact"),
    # --- P9-T03: workflow settings (backend/schemas/workflow_settings.py) ---
    (_WORKFLOW_SETTINGS_TS, "WorkflowStepSetting", "WorkflowStepSetting", "exact"),
    (_WORKFLOW_SETTINGS_TS, "WorkflowSetting", "WorkflowSetting", "exact"),
    # P64-T03/T04 (ADR 0073): `POST /workflow-settings/steps/{workflow_id}`.
    (_WORKFLOW_SETTINGS_TS, "StepCreateRequest", "AddStepRequest", "exact"),
    (_WORKFLOW_SETTINGS_TS, "StepCreateResponse", "AddStepResponse", "exact"),
    # P33-T09 (contract P33 C1/C2) gap / weight / category / flag / version
    # fields; mirrored by P33-T16/T17, so back to "exact".
    (_WORKFLOW_SETTINGS_TS, "LeadTimeSetting", "LeadTimeSetting", "exact"),
    (_WORKFLOW_SETTINGS_TS, "HubCalendarSetting", "HubCalendarSetting", "exact"),
    (_WORKFLOW_SETTINGS_TS, "ChamberSetting", "ChamberSetting", "exact"),
    (_WORKFLOW_SETTINGS_TS, "WorkflowSettings", "WorkflowSettings", "exact"),
    (_WORKFLOW_SETTINGS_TS, "WorkflowSettingsCategory", "CategorySetting", "exact"),
    # P13-T16 (docs/API_CONTRACT_P13.md §5): workflow previews.
    (_WORKFLOW_SETTINGS_TS, "TimelineStep", "TimelineStep", "exact"),
    (_WORKFLOW_SETTINGS_TS, "CategoryTimeline", "CategoryTimeline", "exact"),
    # P33-T16..T18 (contract P33 B2, D, E): backend/schemas/workflow_templates.py.
    (_WORKFLOW_SETTINGS_TS, "TemplateStepOverride", "TemplateStepOverride", "exact"),
    (_WORKFLOW_SETTINGS_TS, "TimelinePreviewRequest", "TimelinePreviewRequest", "exact"),
    (_WORKFLOW_SETTINGS_TS, "TimelinePreviewResponse", "TimelinePreviewResponse", "exact"),
    (_WORKFLOW_SETTINGS_TS, "TemplateChangeEntry", "TemplateChangeEntry", "exact"),
    (_WORKFLOW_SETTINGS_TS, "TemplateChangeSet", "TemplateChangeSet", "exact"),
    (_WORKFLOW_SETTINGS_TS, "ApplySelection", "ApplySelection", "exact"),
    (_WORKFLOW_SETTINGS_TS, "TemplateApplyRequest", "TemplateApplyRequest", "exact"),
    (_WORKFLOW_SETTINGS_TS, "ApplyPreviewStep", "ApplyPreviewStep", "exact"),
    (_WORKFLOW_SETTINGS_TS, "ApplyPreviewProject", "ApplyPreviewProject", "exact"),
    (_WORKFLOW_SETTINGS_TS, "CurrentStage", "CurrentStage", "exact"),
    (
        _WORKFLOW_SETTINGS_TS,
        "ApplyPreviewChoosableProject",
        "ApplyPreviewChoosableProject",
        "exact",
    ),
    (
        _WORKFLOW_SETTINGS_TS,
        "ApplyPreviewOwnEffortProject",
        "ApplyPreviewOwnEffortProject",
        "exact",
    ),
    (_WORKFLOW_SETTINGS_TS, "ApplyPreviewNeverProject", "ApplyPreviewNeverProject", "exact"),
    (_WORKFLOW_SETTINGS_TS, "ApplyPreviewCategory", "ApplyPreviewCategory", "exact"),
    (_WORKFLOW_SETTINGS_TS, "ApplyPreviewCounts", "ApplyPreviewCounts", "exact"),
    (_WORKFLOW_SETTINGS_TS, "ApplyPreviewResponse", "ApplyPreviewResponse", "exact"),
    (_WORKFLOW_SETTINGS_TS, "TemplateVersion", "TemplateVersion", "exact"),
    (_WORKFLOW_SETTINGS_TS, "AppliedCounts", "AppliedCounts", "exact"),
    (_WORKFLOW_SETTINGS_TS, "NotApplied", "NotApplied", "exact"),
    (_WORKFLOW_SETTINGS_TS, "TemplateApplyResponse", "TemplateApplyResponse", "exact"),
    (_WORKFLOW_SETTINGS_TS, "CategoryCreateRequest", "CategoryCreateRequest", "exact"),
    (_WORKFLOW_SETTINGS_TS, "CategoryCreateResponse", "CategoryCreateResponse", "exact"),
    (_WORKFLOW_SETTINGS_TS, "BEquivalentRow", "BEquivalentRow", "exact"),
    (_WORKFLOW_SETTINGS_TS, "HubCalendarUpdateRequest", "HubCalendarUpdateRequest", "exact"),
    (
        _WORKFLOW_SETTINGS_TS,
        "ChamberSettingUpdateRequest",
        "ChamberSettingUpdateRequest",
        "exact",
    ),
    # --- P9-T03: project registration (backend/schemas/project.py, §6) ---
    # P27-T01 (ADR 0038, docs/API_CONTRACT_P27.md §5): `ProjectCreateRequest`
    # gains `scoring_tags`; `ProjectRead` (so `WorkspaceProject`) and the Matrix
    # `PriorityMatrixRow` gain `scoring_tags` + `tag_dimension_keys`. Red until
    # P27-T02 mirrors them.
    (_REGISTRATION_TS, "ProjectCreateRequest", "ProjectCreateRequest", "exact"),
    (_REGISTRATION_TS, "ProjectRead", "ProjectRead", "exact"),
    (_REGISTRATION_TS, "HardGateStatus", "HardGateStatus", "exact"),
    (_REGISTRATION_TS, "ProjectSubmitRequest", "ProjectSubmitRequest", "exact"),
    # --- P9-R04: project workspace (backend/schemas/workspace.py, §7) ---
    # `WorkspaceProject extends ProjectRead`, imported from the registration
    # types file; resolved across files by `_resolve_ts_fields_with_imports`.
    (_WORKSPACE_TS, "WorkspaceProject", "WorkspaceProject", "exact"),
    (_WORKSPACE_TS, "WorkspaceSchedule", "WorkspaceSchedule", "exact"),
    # P33-T12 (Part G): gains `plan_weeks` / `gap_weeks` / `own_effort`;
    # mirrored by P33-T15.
    (_WORKSPACE_TS, "WorkspaceStage", "WorkspaceStage", "exact"),
    # P25-T03 (ADR 0036, docs/API_CONTRACT_P25.md §5): gains `score_band`,
    # `capacity_fill`, `capacity_fill_reason` (`suggested_band` is now the
    # promoted band). Red here and in `test_section7_nullability_matches_exactly`
    # until P25-T04 mirrors them.
    (_WORKSPACE_TS, "WorkspacePriorityScore", "WorkspacePriorityScore", "exact"),
    (_WORKSPACE_TS, "FileRead", "FileRead", "exact"),
    (_WORKSPACE_TS, "CommentRead", "CommentRead", "exact"),
    (_WORKSPACE_TS, "WorkspaceResponse", "WorkspaceRead", "exact"),
    (_WORKSPACE_TS, "StagePatchRequest", "StageUpdateRequest", "exact"),
    (_WORKSPACE_TS, "FilePatchRequest", "FileUpdateRequest", "exact"),
    # P70-T02 (ADR 0079, R70-7): step links (`WorkspaceRead.step_links`,
    # `POST /projects/{id}/step-links`). `FileRead.step_id`,
    # `FileUpdateRequest.step_id` and `WorkspaceRead.step_links` ride on the
    # rows above.
    (_WORKSPACE_TS, "StepLinkRead", "StepLinkRead", "exact"),
    (_WORKSPACE_TS, "StepLinkCreateRequest", "StepLinkCreateRequest", "exact"),
    (_WORKSPACE_TS, "MentionCandidate", "MentionCandidate", "exact"),
    (_WORKSPACE_TS, "RecalculateResponse", "RecalculateResponse", "exact"),
    # 2026-09-30 (ADR 0014, P10-T02/P10-T03): "Ask the agent"
    # (backend/schemas/ask_agent.py). The 503 `{"error": "AGENT_UNAVAILABLE"}`
    # body is a raw `JSONResponse`, not a Pydantic model, so it has no
    # component schema and is not (and cannot be) checked here — the frontend
    # mirror documents that shape as a named constant instead
    # (`ASK_AGENT_UNAVAILABLE_STATUS`), checked by
    # `ask-agent-panel.test.tsx`/`ask_agent`'s own backend tests.
    (_WORKSPACE_TS, "AskAgentRequest", "AskAgentRequest", "exact"),
    (_WORKSPACE_TS, "AskAgentResponse", "AskAgentResponse", "exact"),
    # --- P9-R04: notifications (backend/schemas/notification.py) ---
    (_NOTIFICATIONS_TS, "NotificationRead", "NotificationRead", "exact"),
    (_NOTIFICATIONS_TS, "NotificationListResponse", "NotificationList", "exact"),
    (
        _NOTIFICATIONS_TS,
        "NotificationMarkReadResponse",
        "NotificationMarkReadResponse",
        "exact",
    ),
    (
        _NOTIFICATIONS_TS,
        "NotificationMarkAllReadResponse",
        "NotificationMarkAllReadResponse",
        "exact",
    ),
    # --- P9-R04: planning (backend/schemas/{chamber,engineer,schedule_run}.py) ---
    (_PLANNING_TS, "ChamberRead", "ChamberRead", "exact"),
    (_PLANNING_TS, "ChamberCreateRequest", "ChamberCreateRequest", "exact"),
    (_PLANNING_TS, "EngineerRead", "EngineerRead", "exact"),
    (_PLANNING_TS, "EngineerCreateRequest", "EngineerCreateRequest", "exact"),
    (_PLANNING_TS, "ScheduleRunSummary", "ScheduleRunSummary", "exact"),
    (_PLANNING_TS, "GreedyRecalcResponse", "GreedyRecalcResponse", "exact"),
    # --- P38-T04: deactivation (backend/schemas/engineer.py, API_CONTRACT_P38 §2) ---
    (_PLANNING_TS, "DeactivationCandidate", "DeactivationCandidate", "exact"),
    (_PLANNING_TS, "DeactivationOpenProject", "DeactivationOpenProject", "exact"),
    # The supply effect, preview, request and response declare inline object
    # types this parser cannot read: frontend_only below, pinned by
    # `tests/test_p38_engineer_deactivation.py::test_contract_shapes`.
    # --- P19-T03: capacity summary + resource load (backend/schemas/planning.py) ---
    (_PLANNING_TS, "BasisPair", "YearRemaining", "exact"),
    (_PLANNING_TS, "DesignHubSummary", "DesignHubSummary", "exact"),
    (_PLANNING_TS, "DesignTotalSummary", "DesignTotal", "exact"),
    (_PLANNING_TS, "LabRegionSummary", "LabRegionSummary", "exact"),
    (_PLANNING_TS, "LabTotalSummary", "LabTotal", "exact"),
    (_PLANNING_TS, "EngineerLoadRow", "EngineerResourceLoad", "exact"),
    (_PLANNING_TS, "ChamberLoadRow", "ChamberResourceLoad", "exact"),
    (_PLANNING_TS, "LoadTotals", "ResourceLoadTotal", "exact"),
    (_PLANNING_TS, "ResourceLoadFiltersApplied", "ResourceLoadFilters", "exact"),
    (_PLANNING_TS, "ResourceLoadResponse", "ResourceLoadResponse", "exact"),
    # --- P11: priority move + run changes (backend/schemas/{project,schedule_run}.py) ---
    (_PRIORITY_MOVE_TS, "PriorityMoveRequest", "PriorityMoveRequest", "exact"),
    (_PRIORITY_MOVE_TS, "PriorityMoveResponse", "PriorityMoveResponse", "exact"),
    (_PRIORITY_MOVE_TS, "ScheduleRunChangeRow", "ScheduleRunChangeRow", "exact"),
    (_PRIORITY_MOVE_TS, "ScheduleRunChanges", "ScheduleRunChanges", "exact"),
    # --- P12-T03: weekly check-in (backend/schemas/checkin.py) ---
    (_CHECKINS_TS, "CheckInDueStage", "CheckInDueStage", "exact"),
    (_CHECKINS_TS, "CheckInDueProject", "CheckInDueProject", "exact"),
    (_CHECKINS_TS, "CheckInDueSummary", "CheckInDueSummary", "exact"),
    (_CHECKINS_TS, "CheckInDueResponse", "CheckInDueResponse", "exact"),
    (_CHECKINS_TS, "CheckInEntry", "CheckInEntry", "exact"),
    (_CHECKINS_TS, "CheckInSubmitRequest", "CheckInRequest", "exact"),
    (_CHECKINS_TS, "CheckInSubmitResponse", "CheckInResponse", "exact"),
    (_CHECKINS_TS, "CheckInHistoryRow", "CheckInHistoryRow", "exact"),
    # --- P35-T01/T02: register batch save (backend/schemas/project.py) ---
    (_REGISTER_EDITS_TS, "RegisterEditPatch", "RegisterEditPatch", "exact"),
    (_REGISTER_EDITS_TS, "RegisterEditsRequest", "RegisterEditsRequest", "exact"),
    (_REGISTER_EDITS_TS, "RegisterEditsResponse", "RegisterEditsResponse", "exact"),
    # Register Edit popup (P35-T05, docs/API_CONTRACT_REGISTER_POPUP.md):
    # `step_exclusions[]`, the Save's per-step `eff` changes (R35-7) and the
    # popup read `GET /projects/{id}/register-steps`.
    (_REGISTER_EDITS_TS, "StepExclusionEdit", "StepExclusionEdit", "exact"),
    (_REGISTER_EDITS_TS, "RegisterEditEffChange", "RegisterEditEffChange", "exact"),
    (_REGISTER_EDITS_TS, "RegisterStepsResponse", "RegisterStepsRead", "exact"),
    (_REGISTER_EDITS_TS, "RegisterStep", "RegisterStepRead", "exact"),
    # --- P12-T03: priority board (backend/schemas/priority_board.py) ---
    # P25-T03 (ADR 0036, docs/API_CONTRACT_P25.md §5): the card gains
    # `external_code`, `suggested_band`, `score_band`, `capacity_fill`,
    # `capacity_fill_reason`. Red until P25-T04 mirrors them.
    (_PRIORITY_BOARD_TS, "PriorityBoardCard", "PriorityBoardCard", "exact"),
    (_PRIORITY_BOARD_TS, "PriorityBoardColumn", "PriorityBoardColumn", "exact"),
    (_PRIORITY_BOARD_TS, "PriorityBoardResponse", "PriorityBoardResponse", "exact"),
    # --- P12-T03: VIP projects (backend/schemas/vip.py) ---
    (_VIP_TS, "VipCurrentStage", "VipCurrentStage", "exact"),
    (_VIP_TS, "VipProject", "VipProject", "exact"),
    (_VIP_TS, "VipHub", "VipHub", "exact"),
    (_VIP_TS, "VipProjectsResponse", "VipProjectsResponse", "exact"),
    (_VIP_TS, "VipPinRequest", "VipPinRequest", "exact"),
    (_VIP_TS, "VipPinResponse", "VipPinResponse", "exact"),
    # --- P14-T02: VIP board (backend/schemas/vip_board.py, ADR 0027) ---
    (_VIP_TS, "VipPillarInfo", "VipPillarRef", "exact"),
    (_VIP_TS, "VipItemProject", "VipBoardProject", "exact"),
    (_VIP_TS, "VipItem", "VipBoardItem", "exact"),
    (_VIP_TS, "VipItemRef", "VipBoardVipItem", "exact"),
    (_VIP_TS, "VipBoardArea", "VipBoardArea", "exact"),
    (_VIP_TS, "VipBoardResponse", "VipBoardResponse", "exact"),
    (_VIP_TS, "VipItemCreateRequest", "VipItemCreateRequest", "exact"),
    # TS omits `area` (the Dashboard editor never moves an item between areas).
    (_VIP_TS, "VipItemUpdateRequest", "VipItemUpdateRequest", "subset"),
    (_VIP_TS, "VipItemLinksRequest", "VipItemLinksRequest", "exact"),
    # --- P14-T01: priority move preview (backend/schemas/project.py, ADR 0026) ---
    (_PRIORITY_MOVE_TS, "PriorityPreviewRequest", "PriorityPreviewRequest", "exact"),
    (_PRIORITY_MOVE_TS, "PriorityPreviewMoved", "PriorityPreviewMoved", "exact"),
    (_PRIORITY_MOVE_TS, "PriorityPreviewSummary", "PriorityPreviewSummary", "exact"),
    (_PRIORITY_MOVE_TS, "PriorityPreviewChange", "PriorityPreviewChange", "exact"),
    (_PRIORITY_MOVE_TS, "PriorityPreviewResponse", "PriorityPreviewResponse", "exact"),
    # P36-T03 (ADR 0050, API_CONTRACT_P36 §2–§3): the re-rank bodies. The
    # responses reuse PriorityPreviewResponse / PriorityMoveResponse (above).
    # 2026-11-17 (contract §6, `to_rank`): the TS body is now a union of two
    # placement interfaces (anchors | to_rank) and the request types are type
    # aliases, so each half is a "subset" of the backend request and
    # `test_band_rank_request_union_p36_to_rank` pins that the halves together
    # cover the backend fields exactly and never mix.
    (_PRIORITY_MOVE_TS, "BandRankAnchorPlacement", "BandRankPreviewRequest", "subset"),
    (_PRIORITY_MOVE_TS, "BandRankToRankPlacement", "BandRankPreviewRequest", "subset"),
    # P60 (ADR 0068): the third placement shape, `{hub_rank}`.
    (_PRIORITY_MOVE_TS, "BandRankHubRankPlacement", "BandRankPreviewRequest", "subset"),
    # P67 (ADR 0076 R67-6): the continuous-number placements.
    (_PRIORITY_MOVE_TS, "BandRankOverallRankPlacement", "BandRankPreviewRequest", "subset"),
    (_PRIORITY_MOVE_TS, "BandRankHubOverallRankPlacement", "BandRankPreviewRequest", "subset"),
    # --- P18-T03: What-if planner (backend/schemas/whatif.py, ADR 0031) ---
    (_WHATIF_TS, "AddProjectIn", "AddProjectIn", "exact"),
    (_WHATIF_TS, "AddEngineerIn", "AddEngineerIn", "exact"),
    (_WHATIF_TS, "RemoveEngineerCountIn", "RemoveEngineerCountIn", "exact"),
    (_WHATIF_TS, "AddChamberIn", "AddChamberIn", "exact"),
    (_WHATIF_TS, "ChamberDowntimeIn", "ChamberDowntimeIn", "exact"),
    (_WHATIF_TS, "PriorityOverrideIn", "PriorityOverrideIn", "exact"),
    (_WHATIF_TS, "ChatScenario", "ChatScenario", "exact"),
    (_WHATIF_TS, "ScenarioRequest", "ScenarioRequest", "exact"),
    (_WHATIF_TS, "EstimateRequest", "EstimateRequest", "exact"),
    (_WHATIF_TS, "SimulateRequest", "SimulateRequest", "exact"),
    # P43-T04 (qa gate): `POST /whatif/export.xlsx` body (API_CONTRACT_P43 §3).
    (_WHATIF_TS, "SimulateExportRequest", "SimulateExportIn", "exact"),
    (_WHATIF_TS, "SolveRequest", "SolveRequest", "exact"),
    (_WHATIF_TS, "AskRequest", "AskRequest", "exact"),
    (_WHATIF_TS, "ScopeInfo", "ScopeInfo", "exact"),
    (_WHATIF_TS, "HubDesignRequirementOut", "HubDesignRequirementOut", "exact"),
    (_WHATIF_TS, "LabRegionRequirementOut", "LabRegionRequirementOut", "exact"),
    (_WHATIF_TS, "EstimateResponse", "EstimateResponse", "exact"),
    (_WHATIF_TS, "ProjectResultOut", "ProjectResultOut", "exact"),
    (_WHATIF_TS, "UtilizationRowOut", "UtilizationRowOut", "exact"),
    (_WHATIF_TS, "ProjectChangeOut", "ProjectChangeOut", "exact"),
    (_WHATIF_TS, "ScenarioDiffOut", "ScenarioDiffOut", "exact"),
    (_WHATIF_TS, "SimulateResponse", "SimulateResponse", "exact"),
    (_WHATIF_TS, "DesignerAdditionOut", "DesignerAdditionOut", "exact"),
    (_WHATIF_TS, "ChamberAdditionOut", "ChamberAdditionOut", "exact"),
    (_WHATIF_TS, "AdditionsOut", "AdditionsOut", "exact"),
    (_WHATIF_TS, "UnattainableProjectOut", "UnattainableProjectOut", "exact"),
    (_WHATIF_TS, "SolveResponse", "SolveResponse", "exact"),
    (_WHATIF_TS, "SnapshotChamberOut", "SnapshotChamberOut", "exact"),
    (_WHATIF_TS, "SnapshotHubOut", "SnapshotHubOut", "exact"),
    (_WHATIF_TS, "CapacitySnapshotResponse", "CapacitySnapshotResponse", "exact"),
    (_WHATIF_TS, "ToolRunOut", "ToolRunOut", "exact"),
    (_WHATIF_TS, "AskResponse", "AskResponse", "exact"),
]

_P15_MIRRORS = (
    ("EngineerWeekUtilization", "EngineerWeekUtilization"),
    ("EngineerUtilizationRow", "EngineerUtilizationRow"),
    ("EngineerUtilizationResponse", "EngineerUtilizationResponse"),
)
_capacity_ts_text = _CAPACITY_TS.read_text() if _CAPACITY_TS.exists() else ""
for _ts_name, _be_name in _P15_MIRRORS:
    if f"interface {_ts_name}" in _capacity_ts_text:
        CONTRACT_TABLE.append((_CAPACITY_TS, _ts_name, _be_name, "exact"))


@pytest.fixture(scope="module")
def openapi_schemas() -> dict[str, Any]:
    return _openapi_schemas()


@pytest.fixture(scope="module")
def ts_interfaces_by_file() -> dict[Path, dict[str, dict[str, Any]]]:
    files = {row[0] for row in CONTRACT_TABLE}
    return {f: _extract_ts_interfaces(f) for f in files}


def test_pending_frontend_fields_are_still_pending(
    ts_interfaces_by_file: dict[Path, dict[str, dict[str, Any]]],
) -> None:
    """Every `_PENDING_FRONTEND_FIELDS` entry is a real backend field that its
    exact TS mirror still lacks; once the frontend adds it, drop the entry."""

    exact = {(be, f): ts for f, ts, be, mode in CONTRACT_TABLE if mode == "exact"}
    for (schema, field), _reason in _PENDING_FRONTEND_FIELDS.items():
        backend_props, _ = _backend_fields(schema)
        assert field in backend_props, (schema, field)
        mirrors = [(f, ts) for (be, f), ts in exact.items() if be == schema]
        assert mirrors, f"{schema} has no exact TS mirror"
        for ts_file, ts_interface in mirrors:
            ts_fields = _resolve_ts_fields_with_imports(ts_file, ts_interface)
            assert field not in ts_fields, (
                f"{ts_interface}.{field} now exists in {ts_file.name}: remove it "
                "from _PENDING_FRONTEND_FIELDS"
            )


def test_pending_frontend_removals_are_still_pending(
    ts_interfaces_by_file: dict[Path, dict[str, dict[str, Any]]],
) -> None:
    """Every `_PENDING_FRONTEND_REMOVALS` entry is a field the backend schema
    no longer has but its exact TS mirror still declares; once the frontend
    drops it, drop the entry."""

    exact = {(be, f): ts for f, ts, be, mode in CONTRACT_TABLE if mode == "exact"}
    for (schema, field), _reason in _PENDING_FRONTEND_REMOVALS.items():
        backend_props, _ = _backend_fields(schema)
        assert field not in backend_props, (schema, field)
        mirrors = [(f, ts) for (be, f), ts in exact.items() if be == schema]
        assert mirrors, f"{schema} has no exact TS mirror"
        for ts_file, ts_interface in mirrors:
            ts_fields = _resolve_ts_fields_with_imports(ts_file, ts_interface)
            assert field in ts_fields, (
                f"{ts_interface}.{field} is gone from {ts_file.name}: remove it "
                "from _PENDING_FRONTEND_REMOVALS"
            )


class TestTsParserSelfTest:
    """The parser is load-bearing for every other test in this module — prove
    it actually extracts what it claims to on a real file before trusting it.
    """

    def test_parses_capacity_engineer_week_load_with_no_name_field(self) -> None:
        interfaces = _extract_ts_interfaces(_CAPACITY_TS)
        fields = _resolve_ts_fields(interfaces, "EngineerWeekLoad")
        assert set(fields.keys()) == {"engineer_id", "hub", "busy_weeks"}
        assert "name" not in fields

    def test_resolves_extends_chain(self) -> None:
        interfaces = _extract_ts_interfaces(_MATRIX_TS)
        fields = _resolve_ts_fields(interfaces, "PriorityScoreRead")
        # Own fields.
        assert "id" in fields
        assert "weighted_score" in fields
        # Inherited from `extends PriorityScoreUpdateRequest`. (P26-T01: the
        # 13 flat score fields left the backend shape; `hard_gates` is the
        # field both shapes inherit.)
        assert "hard_gates" in fields

    def test_resolves_extends_across_files(self) -> None:
        # P9-R04: `WorkspaceProject extends ProjectRead` (registration file).
        fields = _resolve_ts_fields_with_imports(_WORKSPACE_TS, "WorkspaceProject")
        assert {"hub", "leader_engineer_name"} <= set(fields)
        assert {"id", "name", "hub_id", "schedule_stale", "workflow_id"} <= set(fields)

    def test_nullable_type_detection(self) -> None:
        assert _ts_type_is_nullable("number | null")
        assert _ts_type_is_nullable("null | string")
        assert _ts_type_is_nullable("ProjectPriority | null")
        assert not _ts_type_is_nullable("number")
        assert not _ts_type_is_nullable("NullableThing")
        fields = _resolve_ts_fields_with_imports(_WORKSPACE_TS, "WorkspaceResponse")
        assert _ts_type_is_nullable(fields["progress_pct"]["type"])

    def test_backend_nullable_detection(self) -> None:
        assert "progress_pct" in _backend_nullable_fields("WorkspaceRead")
        assert "stages" not in _backend_nullable_fields("WorkspaceRead")
        assert {"weighted_score", "normalized_pct", "suggested_band"} <= (
            _backend_nullable_fields("WorkspacePriorityScore")
        )

    def test_optional_marker_detected(self) -> None:
        interfaces = _extract_ts_interfaces(_GANTT_TS)
        fields = _resolve_ts_fields(interfaces, "FreezeToggleRequest")
        assert fields["actual_start_week"]["optional"] is True
        assert fields["frozen"]["optional"] is False


class TestOpenApiFrontendContract:
    @pytest.mark.parametrize(
        "ts_file,ts_interface,backend_schema,mode",
        CONTRACT_TABLE,
        ids=[f"{row[2]}::{row[1]}" for row in CONTRACT_TABLE],
    )
    def test_field_sets_match(
        self,
        ts_file: Path,
        ts_interface: str,
        backend_schema: str,
        mode: str,
        openapi_schemas: dict[str, Any],
        ts_interfaces_by_file: dict[Path, dict[str, dict[str, Any]]],
    ) -> None:
        assert backend_schema in openapi_schemas, (
            f"OpenAPI schema has no component named {backend_schema!r} — "
            f"has the backend model been renamed or removed?"
        )
        backend_props, backend_required = _backend_fields(backend_schema)

        interfaces = ts_interfaces_by_file[ts_file]
        assert ts_interface in interfaces, (
            f"{ts_file} no longer declares `export interface {ts_interface}`"
        )
        ts_fields = _resolve_ts_fields_with_imports(ts_file, ts_interface)
        ts_names = set(ts_fields.keys())
        ts_required = {n for n, f in ts_fields.items() if not f["optional"]}

        if mode == "exact":
            extra_in_frontend = {
                n
                for n in ts_names - backend_props
                if (backend_schema, n) not in _PENDING_FRONTEND_REMOVALS
            }
            missing_in_frontend = {
                n
                for n in backend_props - ts_names
                if (backend_schema, n) not in _PENDING_FRONTEND_FIELDS
            }
            assert not extra_in_frontend and not missing_in_frontend, (
                f"{ts_file.relative_to(FRONTEND_SRC.parent.parent)} "
                f"`{ts_interface}` drifted from backend `{backend_schema}`: "
                f"fields only in frontend TS: {sorted(extra_in_frontend)}; "
                f"fields only in backend OpenAPI schema: "
                f"{sorted(missing_in_frontend)}"
            )
            # Required-ness: the direction that actually risks a runtime bug
            # is the backend requiring a field the frontend TS type marks
            # optional (`?`) — that shape lets frontend code compile while
            # treating a value that can be `undefined` as always-present.
            # The opposite direction (TS marks a field required that the
            # backend declares optional, e.g. because it has a Pydantic
            # `Field(default=...)`) is not a bug: a request body the
            # frontend always populates fully is a stricter, not incorrect,
            # TS contract; a response field the backend always happens to
            # populate today is likewise not unsafe to treat as required. So
            # only the backend-requires-but-TS-optional direction fails here.
            required_mismatch_frontend_optional = {
                n
                for n in backend_required - ts_required
                if (backend_schema, n) not in _PENDING_FRONTEND_FIELDS
            }
            assert not required_mismatch_frontend_optional, (
                f"{ts_interface}: backend requires "
                f"{sorted(required_mismatch_frontend_optional)} but the TS "
                f"interface marks them optional (`?`)"
            )
        elif mode == "subset":
            extra_in_frontend = ts_names - backend_props
            assert not extra_in_frontend, (
                f"{ts_file} `{ts_interface}` (declared as a deliberate "
                f"subset of `{backend_schema}`) declares field(s) the "
                f"backend schema does not have at all: "
                f"{sorted(extra_in_frontend)}"
            )
        else:  # pragma: no cover - guards against a typo in CONTRACT_TABLE
            raise AssertionError(f"unknown contract mode {mode!r}")

        # P9-R04 nullability: a response field the backend declares nullable
        # must admit `null` in the TS mirror, or frontend code compiles while
        # treating a possible `null` as always present (the P9-T05 finding:
        # `WorkspaceRead.progress_pct` rendered null as "0%"). Only this
        # direction fails. A TS type wider than the backend (`| null` on a
        # never-null field) is harmless, and request schemas are exempt.
        if not backend_schema.endswith("Request"):
            backend_nullable = _backend_nullable_fields(backend_schema)
            not_nullable_in_ts = {
                n
                for n in backend_nullable & ts_names
                if not _ts_type_is_nullable(ts_fields[n]["type"])
                and (backend_schema, n) not in _NULLABILITY_ALLOWLIST
            }
            assert not not_nullable_in_ts, (
                f"{ts_interface}: backend `{backend_schema}` declares "
                f"{sorted(not_nullable_in_ts)} nullable but the TS types do "
                f"not admit `null`"
            )

    def test_every_p4_surface_types_file_is_covered(
        self, ts_interfaces_by_file: dict[Path, dict[str, dict[str, Any]]]
    ) -> None:
        """Every interface declared in each surface's `api/types.ts` is
        either checked above against a backend schema, or is explicitly
        acknowledged here as frontend-only (no backend counterpart to
        compare against). This stops a *new* hand-authored interface from
        silently going unchecked by this contract test in the future.
        """
        checked_by_file: dict[Path, set[str]] = {}
        for ts_file, ts_interface, _, _ in CONTRACT_TABLE:
            checked_by_file.setdefault(ts_file, set()).add(ts_interface)

        # Interfaces with no backend Pydantic-model counterpart at all —
        # pure frontend view/derived types, or request-query-param shapes
        # FastAPI takes as individual function args rather than a component
        # schema. Adding a new interface to a surface's `api/types.ts`
        # requires either adding it to CONTRACT_TABLE above or to this
        # allowlist with a one-line reason.
        frontend_only = {
            _DASHBOARD_TS: {
                "ProjectFilterParams",
                # P13: declares its element types inline (`{ id; name }[]`,
                # `{ code; name }[]`), which this parser cannot read. The
                # backend side is pinned by
                # `tests/test_p13_region_filter.py::test_facets_shape`.
                "ProjectFacets",
            },
            _MATRIX_TS: {
                "DimensionMeta",
                # P47 (ADR 0059): the `base` object of `PriorityScoreUpdateRequest`
                # / `ScenarioPriorityScoreChange` (`{scores, hard_gates}`). `base`
                # is a free JSON object in OpenAPI (`EditBase`), so no component
                # schema; the backend side is pinned by
                # `tests/test_p47_endpoint_conflicts.py`.
                "PriorityScoreBase",
            },
            # P19-T04: UI state for the Resource load analytics filter bar
            # (combobox option, the six selected filters), never a response.
            _PLANNING_TS: {
                "FilterOption",
                "ResourceLoadFilters",
                # P19-T03: declare inline object types (`design: { hubs; total }`,
                # `engineers: { engineer_id; name; hub }[]`), which this parser
                # cannot read. The backend side is pinned by
                # `tests/test_p19_planning_capacity.py` (summary / options tests).
                "CapacitySummary",
                "ResourceLoadOptionsResponse",
                # P38-T04: inline object types (`{ before; after }`, the preview's
                # `engineer`, request rows, `warnings` / `run`). Pinned by
                # `tests/test_p38_engineer_deactivation.py::test_contract_shapes`.
                "DeactivationSupplyEffect",
                "DeactivationPreview",
                "DeactivateRequest",
                "DeactivateResponse",
            },
            _GANTT_TS: {
                # P13-T13: the Gantt's Leader / Step filter options, served by
                # `GET /dashboard/projects/facets` (backend `ProjectFacets`).
                # Inline element types this parser cannot read; same reason
                # and same pin as the dashboard `ProjectFacets` entry above.
                "GanttFacets",
            },
            _WORKFLOW_SETTINGS_TS: {
                # Wraps the PUT response body plus the X-Schedule-Stale-Count
                # header; no backend schema.
                "WorkflowSettingsSaveResult",
                # Declares its element type inline (`{ step_id; kind;
                # predecessor_ids }[]`), which this parser cannot read. The
                # backend side is pinned by
                # `test_steps_update_request_shape` below instead.
                "StepsUpdateRequest",
            },
            _WORKSPACE_TS: {
                # Multipart form input (a browser `File` plus form fields) for
                # `POST /projects/{id}/files`; FastAPI takes these as `Form`/
                # `UploadFile` args, so there is no component schema.
                "FileUploadInput",
            },
            _PRIORITY_MOVE_TS: {
                # Parsed from the PATCH response headers (contract §2:
                # X-Schedule-Recalc / -Run-Id / -Baseline-Run-Id); no body
                # schema.
                "PatchRecalcSignal",
            },
            _CHECKINS_TS: {
                # One element of the 422 `CHECKIN_INVALID` body's
                # `detail.errors` (error bodies are not OpenAPI components).
                # Backend side: `schemas.checkin.CheckInEntryError`, pinned by
                # `tests/test_p12_checkins.py` (`{index, code, message}`).
                "CheckInEntryError",
            },
            _REGISTER_EDITS_TS: {
                # One element of the 403 / 422 batch body's `detail.errors`
                # (error bodies are not OpenAPI components). Backend side:
                # `schemas.project.RegisterEditError`, pinned below.
                "RegisterEditError",
            },
            # P68-T05: a helper row being edited (typed text), never a response.
            _STEP_HELPERS_TS: {"StepHelperDraft"},
        }

        for ts_file, interfaces in ts_interfaces_by_file.items():
            expected_covered = checked_by_file.get(ts_file, set())
            expected_frontend_only = frontend_only.get(ts_file, set())
            all_declared = set(interfaces.keys())
            unaccounted = all_declared - expected_covered - expected_frontend_only
            assert not unaccounted, (
                f"{ts_file} declares interface(s) {sorted(unaccounted)} that "
                f"are neither in CONTRACT_TABLE nor the frontend_only "
                f"allowlist in this test — add one or the other so drift on "
                f"this new type is actually caught."
            )


def test_steps_update_request_shape() -> None:
    """P9-T03: `StepsUpdateRequest` (contract §3) cannot go through the TS
    parser (inline element type), so pin the backend shape directly against
    the contract: `{steps: [{step_id, kind, predecessor_ids}]}`.
    """

    props, required = _backend_fields("StepsUpdateRequest")
    # P58 (API_CONTRACT_P58 §1): plus the two optional chamber targets.
    assert props == {"steps", "add_to_chambers", "add_to_chambers_like"}
    assert required == {"steps"}
    props, required = _backend_fields("StepPrecedenceUpdate")
    # P47 (ADR 0059): plus the optional per-step `base`.
    assert props == {"step_id", "kind", "predecessor_ids", "base"}
    assert required == {"step_id", "kind", "predecessor_ids"}


def test_add_step_request_shape_p64() -> None:
    """P64-T03 (ADR 0073 R64-3): the add-step body and its 201 response."""

    props, required = _backend_fields("AddStepRequest")
    assert props == {
        "name", "code", "kind", "insert_after_step_id", "predecessor_ids",
        "successor_ids", "weeks_by_category", "lab_hold_weeks_by_category",
    }  # fmt: skip
    assert required == {"name", "kind", "insert_after_step_id"}
    props, required = _backend_fields("AddStepResponse")
    assert props == required == {"step_id", "projects_updated", "settings"}
    props, required = _backend_fields("WorkflowStepSetting")
    assert "added" in required


# P9-R04: §7 workspace response types, nullability pinned in both directions.
# The table test above fails only when the backend is nullable and TS is not.
# This one also catches TS widening to `| null` without a backend reason, so
# the §7 mirror stays exact. The single known wider-in-TS field is named.
_SECTION7_RESPONSE_TYPES = [
    ("WorkspaceProject", "WorkspaceProject"),
    ("WorkspaceSchedule", "WorkspaceSchedule"),
    ("WorkspaceStage", "WorkspaceStage"),
    ("WorkspacePriorityScore", "WorkspacePriorityScore"),
    ("FileRead", "FileRead"),
    ("StepLinkRead", "StepLinkRead"),
    ("CommentRead", "CommentRead"),
    ("WorkspaceResponse", "WorkspaceRead"),
    ("MentionCandidate", "MentionCandidate"),
    ("RecalculateResponse", "RecalculateResponse"),
]
_SECTION7_TS_WIDER_OK = {
    # Backend `int` (always derived); TS `number | null`. Harmless, noted in
    # P9-R03's entry.
    ("WorkspaceStage", "remaining_weeks"),
}


@pytest.mark.parametrize(
    "ts_interface,backend_schema",
    _SECTION7_RESPONSE_TYPES,
    ids=[row[1] for row in _SECTION7_RESPONSE_TYPES],
)
def test_section7_nullability_matches_exactly(ts_interface: str, backend_schema: str) -> None:
    ts_fields = _resolve_ts_fields_with_imports(_WORKSPACE_TS, ts_interface)
    ts_nullable = {n for n, f in ts_fields.items() if _ts_type_is_nullable(f["type"])}
    backend_nullable = _backend_nullable_fields(backend_schema)
    only_backend = {
        n
        for n in backend_nullable - ts_nullable
        if (backend_schema, n) not in _PENDING_FRONTEND_FIELDS
    }
    only_ts = {
        n
        for n in ts_nullable - backend_nullable
        if (backend_schema, n) not in _SECTION7_TS_WIDER_OK
    }
    assert not only_backend and not only_ts, (
        f"{ts_interface} vs {backend_schema}: nullable only in backend "
        f"{sorted(only_backend)}; nullable only in TS {sorted(only_ts)}"
    )


def test_activity_item_union_matches_backend() -> None:
    """`ActivityItem` is an inline TS union the parser cannot read. Pin both
    members against `ActivityComment` / `ActivityEvent`: same keys, `kind`
    discriminators, and `actor_name` nullable on both sides."""
    props, required = _backend_fields("ActivityComment")
    assert props == {"kind", "comment"} and required == {"comment"}
    props, required = _backend_fields("ActivityEvent")
    assert props == {"kind", "id", "occurred_at", "actor_name", "summary", "audit_entry_id"}
    assert _backend_nullable_fields("ActivityEvent") == {"actor_name"}
    schemas = _openapi_schemas()
    assert schemas["ActivityComment"]["properties"]["kind"].get("const") == "comment"
    assert schemas["ActivityEvent"]["properties"]["kind"].get("const") == "event"

    src = _strip_ts_comments(_WORKSPACE_TS.read_text())
    m = re.search(r"export type ActivityItem\s*=(.*?);\s*\n\s*export", src, flags=re.DOTALL)
    assert m, "ActivityItem union not found"
    union = m.group(1)
    assert re.search(r"kind:\s*'comment';\s*comment:\s*CommentRead", union)
    for field, ts_type in [
        ("kind", "'event'"),
        ("id", "Id"),
        ("occurred_at", "string"),
        ("actor_name", "string | null"),
        ("summary", "string"),
        ("audit_entry_id", "Id"),
    ]:
        assert re.search(rf"\b{field}:\s*{re.escape(ts_type)};", union), (field, ts_type)


def test_currency_rate_mirror_p21() -> None:
    """P21-T01 (docs/API_CONTRACT_P21.md §1): `lib/api/reference.ts`
    `CurrencyRate` mirrors `CurrencyRateRead` exactly, with `rate_to_eur`
    admitting `null`. Checked here rather than through CONTRACT_TABLE so the
    other `reference.ts` interfaces are not pulled into the coverage check.
    Red until frontend-builder (P21-T02) adds `name`, `configured` and
    `rate_to_eur: number | null`.
    """

    reference_ts = FRONTEND_SRC / "lib" / "api" / "reference.ts"
    backend_props, backend_required = _backend_fields("CurrencyRateRead")
    ts_fields = _resolve_ts_fields_with_imports(reference_ts, "CurrencyRate")
    assert set(ts_fields) == backend_props
    assert backend_required <= {n for n, f in ts_fields.items() if not f["optional"]}
    for name in _backend_nullable_fields("CurrencyRateRead"):
        assert _ts_type_is_nullable(ts_fields[name]["type"]), name


def test_register_edit_error_shape_p35() -> None:
    """P35-T02: `RegisterEditError` is not an OpenAPI component (it only
    appears inside error bodies), so pin the Pydantic model against the TS
    mirror in `surfaces/projects/api/register-edits.ts` directly."""

    from schemas.project import RegisterEditError

    assert set(RegisterEditError.model_fields) == {"project_id", "code", "message"}
    ts_fields = _resolve_ts_fields_with_imports(_REGISTER_EDITS_TS, "RegisterEditError")
    assert set(ts_fields) == {"project_id", "code", "message"}
    assert not any(f["optional"] for f in ts_fields.values())


def test_band_rank_request_union_p36_to_rank() -> None:
    """2026-11-17 (API_CONTRACT_P36 §6): the band-rank body is anchors OR
    `to_rank`. The two TS placement interfaces are disjoint and together
    declare exactly `BandRankPreviewRequest`'s fields; the confirm body is the
    preview body plus `preview_token` on both sides."""

    anchors = _resolve_ts_fields_with_imports(_PRIORITY_MOVE_TS, "BandRankAnchorPlacement")
    to_rank = _resolve_ts_fields_with_imports(_PRIORITY_MOVE_TS, "BandRankToRankPlacement")
    assert set(anchors) == {"before_project_id", "after_project_id"}
    assert set(to_rank) == {"to_rank"}
    # P60 (ADR 0068): or `hub_rank`.
    hub_rank = _resolve_ts_fields_with_imports(_PRIORITY_MOVE_TS, "BandRankHubRankPlacement")
    assert set(hub_rank) == {"hub_rank"}
    preview_props, preview_required = _backend_fields("BandRankPreviewRequest")
    # P67 (ADR 0076 R67-6): or `to_overall_rank` / `to_hub_overall_rank`.
    overall = _resolve_ts_fields_with_imports(_PRIORITY_MOVE_TS, "BandRankOverallRankPlacement")
    assert set(overall) == {"to_overall_rank"}
    hub_overall = _resolve_ts_fields_with_imports(
        _PRIORITY_MOVE_TS, "BandRankHubOverallRankPlacement"
    )
    assert set(hub_overall) == {"to_hub_overall_rank"}
    # P61 (ADR 0069): plus the request option `defer_recalc` (optional bool),
    # which the TS client adds centrally (`lib/api/defer-recalc.ts`), not in
    # the placement types.
    assert preview_props == (
        set(anchors) | set(to_rank) | set(hub_rank) | set(overall) | set(hub_overall)
        | {"defer_recalc"}
    )
    assert preview_required == set()
    move_props, move_required = _backend_fields("BandRankMoveRequest")
    assert move_props == preview_props | {"preview_token"}
    assert move_required == {"preview_token"}
    src = _strip_ts_comments(_PRIORITY_MOVE_TS.read_text())
    assert "BandRankMoveRequest = BandRankPreviewRequest & { preview_token: string }" in src


def test_priority_labels_mirror_p42() -> None:
    """P42-T04 (ADR 0056 R42-1, API_CONTRACT_P42 §1): the frontend's static
    `PRIORITY_LABELS` (`types/enums.ts`, read by every pill tooltip, select
    and board header so none waits on a fetch) equals the served
    `GET /reference/priorities` labels, `domain_constants.PRIORITY_LABELS`."""

    import domain_constants as dc

    src = _strip_ts_comments((FRONTEND_SRC / "types" / "enums.ts").read_text())
    m = re.search(r"export const PRIORITY_LABELS: Record<ProjectPriority, string> = \{([^}]*)\}", src)
    assert m, "PRIORITY_LABELS not found in types/enums.ts"
    ts_labels = dict(re.findall(r"(\w+):\s*'([^']*)'", m.group(1)))
    assert ts_labels == dict(dc.PRIORITY_LABELS)


def test_step_attachment_shapes_p70() -> None:
    """P70-T02 (ADR 0079 R70-6 / R70-7 / §10): the backend side of the step
    attachment contract, pinned independently of the TS mirror."""

    props, required = _backend_fields("StepLinkRead")
    assert props == required == {
        "id", "step_id", "url", "title", "created_by_name", "created_at",
    }  # fmt: skip
    assert _backend_nullable_fields("StepLinkRead") == {"created_by_name"}
    props, required = _backend_fields("StepLinkCreateRequest")
    assert props == {"step_id", "url", "title"} and required == {"step_id", "url"}
    schemas = _openapi_schemas()
    assert schemas["StepLinkCreateRequest"].get("additionalProperties") is False
    assert schemas["StepLinkCreateRequest"]["properties"]["step_id"]["pattern"] == (
        r"^((PDD|OEM)-[A-Z]|PS-[1-9][0-9]{0,6})$"
    )
    props, required = _backend_fields("FileRead")
    assert "step_id" in props and "step_id" in required
    assert "step_id" in _backend_nullable_fields("FileRead")
    props, required = _backend_fields("FileUpdateRequest")
    assert "step_id" in props and "step_id" not in required
    props, required = _backend_fields("WorkspaceRead")
    assert "step_links" in props and "step_links" in required
    props, required = _backend_fields("GanttStepRow")
    assert {"file_count", "link_count"} <= props
