from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from models.enums import ScheduleRunStatus, SolverType

if TYPE_CHECKING:
    from models.chamber import Chamber
    from models.engineer import Engineer
    from models.project import Project


#: P53 (ADR 0063 R53-7): `ScheduleRun.rules_epoch` of every run created from
#: P53 on. NULL = a run computed under the earlier rules (78-week search,
#: queued P3 not counted); such a run is history and is never recomputed (I62).
RULES_EPOCH_P53 = "p53"
PRE_P53_RULES_LABEL = "Computed under the earlier rules (78-week search; queued P3 not counted)"


class ScheduleRun(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One full run of the scheduler (greedy SGS or CP-SAT) over the whole
    portfolio, per docs/PROJECT_AND_STACK.md §2's "every schedule run ... is
    versioned; historical versions are browsable and comparable" and
    Invariant I8 (determinism).

    Dispatch: CP-SAT runs always go through a Celery task in `solver-worker`
    (CLAUDE.md non-negotiable) — `celery_task_id` links this row to that job for
    SSE progress relay (docs/PROJECT_AND_STACK.md §4). This model has no
    scheduling logic of its own; it is a record of inputs/status/results around
    a call into `scheduling/` (algorithm-engineer's package), never a
    reimplementation of it.

    Only one ScheduleRun is `is_active` (the currently committed/live schedule)
    at a time — the source every Dashboard/Capacity/Matrix/Gantt figure must
    read from, per Invariant I9 ("within_year count ... no independent
    calculation anywhere"). Enforced by a partial unique index in the P1-T02
    migration (`WHERE is_active`).
    """

    __tablename__ = "schedule_runs"

    version: Mapped[int] = mapped_column(Integer, nullable=False, unique=True)
    solver_type: Mapped[SolverType] = mapped_column(
        Enum(
            SolverType,
            name="solver_type",
            values_callable=lambda enum_cls: [e.value for e in enum_cls],
        ),
        nullable=False,
    )
    status: Mapped[ScheduleRunStatus] = mapped_column(
        Enum(
            ScheduleRunStatus,
            name="schedule_run_status",
            values_callable=lambda enum_cls: [e.value for e in enum_cls],
        ),
        nullable=False,
        default=ScheduleRunStatus.QUEUED,
    )
    celery_task_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    #: Snapshotted per run rather than read live from domain_constants, so a
    #: historical run remains reproducible/interpretable even if these
    #: constants are ever revised (docs/DOMAIN_RULES.md "Horizon constants").
    horizon_weeks: Mapped[int] = mapped_column(Integer, nullable=False, default=78)
    current_week: Mapped[int] = mapped_column(Integer, nullable=False, default=31)

    #: CP-SAT's objective value. Null for greedy runs (no objective function).
    objective_value: Mapped[float | None] = mapped_column(Numeric(14, 4), nullable=True)

    triggered_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id"), nullable=True
    )
    #: e.g. "apply_priorities", "manual_recalc", "capacity_change" — free text,
    #: not an enum, since the set of trigger reasons is expected to grow in P3/P5.
    trigger_reason: Mapped[str | None] = mapped_column(String(100), nullable=True)

    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    #: The workflow settings in force when this run was created (ADR 0009,
    #: Invariant I15), so a historical run stays explainable after a
    #: Workflow Settings edit:
    #:   {"workflows": [{"id", "steps": [{"step_id", "code", "name", "kind",
    #:                                    "sequence_order", "predecessor_ids"}]}],
    #:    "lead_times": [{"workflow_id", "category", "step_id", "weeks"}]}
    #: Nullable only for runs that pre-date P9-T01.
    workflow_snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    #: DOMAIN_RULES "Gate remediation rulings" 6 (P9-R02): the solver's own
    #: verdict for this run, e.g. "OPTIMAL" / "FEASIBLE" for CP-SAT. NULL when
    #: unknown (runs before migration c41f7e9a2b58, or a solver that reports
    #: none).
    solver_status: Mapped[str | None] = mapped_column(String(50), nullable=True)
    #: P53 (R53-7, migration p53a_week_line): `'p53'` for every run created
    #: from P53 on, NULL for older runs ("computed under the earlier rules").
    rules_epoch: Mapped[str | None] = mapped_column(String(16), nullable=True)

    project_steps: Mapped[list[ScheduleRunProjectStep]] = relationship(
        back_populates="schedule_run"
    )
    project_outcomes: Mapped[list[ScheduleRunProjectOutcome]] = relationship(
        back_populates="schedule_run"
    )

    def __repr__(self) -> str:  # pragma: no cover - debug convenience only
        return f"<ScheduleRun v{self.version} {self.solver_type} {self.status}>"


class ScheduleRunProjectStep(Base):
    """Immutable per-run snapshot of one project-step's computed schedule
    (planned, undelayed per ADR 0004). Same shape as
    `ProjectWorkflowStep` (backend/models/workflow.py) but tied to a specific
    ScheduleRun instead of being the mutable "live" record — this is what
    Versions & History (P5) diffs across runs.

    `eng_conflict` / `chamber_overlap` correspond to Invariants I1/I2's
    ENG_CONFLICT / OVERLAP outcomes, raised only when the responsible project is
    frozen (docs/DOMAIN_RULES.md booking rules).
    """

    __tablename__ = "schedule_run_project_steps"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    schedule_run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("schedule_runs.id"), nullable=False
    )
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), nullable=False)
    step_template_id: Mapped[str] = mapped_column(
        ForeignKey("workflow_step_templates.id"), nullable=False
    )
    sequence_order: Mapped[int] = mapped_column(Integer, nullable=False)
    duration_weeks: Mapped[int] = mapped_column(Integer, nullable=False)

    start_week: Mapped[int] = mapped_column(Integer, nullable=False)
    end_week: Mapped[int] = mapped_column(Integer, nullable=False)

    assigned_engineer_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("engineers.id"), nullable=True
    )
    assigned_chamber_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("chambers.id"), nullable=True
    )

    eng_conflict: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    chamber_overlap: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    #: ADR 0032 (P20-T02): the leader FTE this run used to stretch the step to
    #: `ceil(duration_weeks / fte)` elapsed weeks, copied from the run's own
    #: input at persist time. NULL when the step was not stretched (lab,
    #: elapsed, skipped or Done steps, frozen projects, no leader) and on rows
    #: written before migration p20a_run_step_span_fte. Personal data (OQ #8):
    #: served only to callers who may edit step timing (`GanttStepRow.span_fte`).
    span_fte: Mapped[float | None] = mapped_column(Numeric(3, 2), nullable=True)
    #: ADR 0007: `duration_weeks == 0` for this category, or a lab step when the
    #: project's `certification_testing_required` is false. Occupies nothing;
    #: `start_week == end_week == max(predecessor end)` (Invariant I5).
    skipped: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    #: P40 (ADR 0054 R40-12, I45): the step sat on a manual pin in this run
    #: (its effective window, R40-5). `span_fte` is NULL on such a row: the pin
    #: replaces the FTE span (R40-3). Migration `p40a_step_pins`.
    pinned: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    #: P40 (R40-7, I47 (a)): the pinned row starts before its release allows
    #: (`a < release + 1 − o`). A warning only.
    manual_overlap: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    #: P62 (ADR 0071 R62-0 / I64, migration `p71a`): the room weeks this lab
    #: row booked, `h` (the last `h` weeks of `start_week..end_week` hold the
    #: chamber). The engine's `StepSchedule.lab_hold_weeks`, stored as-is:
    #: NULL on non-lab rows, on full-hold lab rows and on rows written before
    #: p71a, all read as `duration_weeks` (`services.lab_hold.run_row_lab_weeks`).
    #: Bounded by the booked span, not `duration_weeks` (a tail / Done span /
    #: pin can be longer than the step's `eff`, P62-T03 note 4).
    lab_hold_weeks: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: P63 (ADR 0072 R63-2 / I68, migration `p72a`): a Not Started step the
    #: project has already moved beyond. Books nothing: `duration_weeks = 0`,
    #: start = end = the marker week, no engineer / chamber / hold. The
    #: engine's `StepSchedule.passed`, stored as-is; false on older rows.
    passed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    #: P65 (ADR 0074 R65-8, I70, migration `p74a`; retired by ADR 0075, kept
    #: for runs stored before p75a, I14): when a design row's span
    #: crosses a leader handover, the leader per segment,
    #: `[{"engineer_id": str, "from_week": int, "to_week": int}]` (absolute
    #: weeks, inclusive). NULL otherwise (one leader for the whole span, the
    #: row's `assigned_engineer_id`) and on rows written before p74a.
    #: `none_as_null`: no segments is SQL NULL, never JSON `null`.
    leader_segments: Mapped[list[dict[str, Any]] | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    #: P65 (R65-9, migration `p74a`): the engine's `StepSchedule.no_leader`, a
    #: design row (frozen span / fixed placement) that occupies a week no
    #: leader-schedule row covers; that week books nobody. False on older rows.
    no_leader: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    #: P66 (ADR 0075 R66-8, I71, migration `p75a`): on a design row of a
    #: project with a leader team (2+ members), the members booked for every
    #: week of the span and their FTE at run time,
    #: `[{"engineer_id": str, "fte": float}]`, main leader first. NULL for a
    #: single leader (the row's `assigned_engineer_id`) and on rows written
    #: before p75a (`leader_segments` then still applies to old ADR 0074
    #: rows, I14). `none_as_null`: no team is SQL NULL, never JSON `null`.
    leader_team: Mapped[list[dict[str, Any]] | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    #: P68 (ADR 0077 R68-9 as ruled, migration `p76a`): the helpers the
    #: engine booked on this design row, in helper order,
    #: `[{"engineer_id", "fte", "from_week", "weeks_booked", "effort"}]`.
    #: NULL when none (and on every older row, I14).
    helpers: Mapped[list[dict[str, Any]] | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    #: P68 (R68-4 / R68-7 as ruled): `[{"engineer_id", "code"}]` for the
    #: helpers the engine did not use, NULL when none.
    helper_warnings: Mapped[list[dict[str, Any]] | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )

    schedule_run: Mapped[ScheduleRun] = relationship(back_populates="project_steps")
    project: Mapped[Project] = relationship(back_populates="schedule_run_steps")
    assigned_engineer: Mapped[Engineer | None] = relationship(back_populates="scheduled_run_steps")
    assigned_chamber: Mapped[Chamber | None] = relationship(back_populates="scheduled_run_steps")

    __table_args__ = (
        UniqueConstraint(
            "schedule_run_id", "project_id", "step_template_id", name="uq_run_project_step"
        ),
        # P62 (ADR 0071 I65 as amended at T04: bounded by the booked span).
        CheckConstraint(
            "lab_hold_weeks IS NULL OR "
            "(lab_hold_weeks >= 0 AND lab_hold_weeks <= end_week - start_week + 1)",
            name="lab_hold_weeks_range",
        ),
    )


class ScheduleRunProjectOutcome(Base):
    """Immutable per-run, per-project outcome record: LEFT_OUT, CAT_NOT_ALLOWED,
    SPILLOVER and the within-year determination, per docs/DOMAIN_RULES.md
    booking rules and Invariants I5/I9. `delay_weeks_applied` is a copy of
    `Project.delay_weeks` taken at run time (per ADR 0004's terminal-adjustment
    model) so this snapshot stays reproducible even if the live project's
    `delay_weeks` value is edited later.
    """

    __tablename__ = "schedule_run_project_outcomes"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    schedule_run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("schedule_runs.id"), nullable=False
    )
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), nullable=False)

    left_out: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    cat_not_allowed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    spillover: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    #: `!left_out AND (last_step_end + delay <= WITHIN_YEAR_WEEK)`, per
    #: DOMAIN_RULES.md "Completing within year" — this is the single value
    #: Invariant I9 says the Dashboard's within_year count must be derived from.
    within_year: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    last_step_end_week: Mapped[int | None] = mapped_column(Integer, nullable=True)
    delay_weeks_applied: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # --- docs/DOMAIN_RULES.md "Expected vs projected completion" (I16) ------
    #: Earliest finish assuming unlimited engineers and chambers (pure
    #: by-product of the scheduler).
    unconstrained_end_week: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: `project.target_end_week` if set, else `unconstrained_end_week`.
    expected_end_week: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: `end_week + delay_weeks_applied`; null when left out / excluded.
    projected_end_week: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: A Blocked stage held the project at its frontier (DOMAIN_RULES.md
    #: "How progress feeds a schedule run").
    blocked: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    #: Duration-weighted roll-up (Invariant I12), as computed by the run.
    progress_pct: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: Non-null when the run rejected the project as a data error (e.g. an
    #: In-Progress stage missing `actual_start_week`) instead of scheduling it.
    data_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: P40 (R40-7): OR of the project's rows' `manual_overlap`. Warning only.
    manual_overlap: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    #: P40 (R40-5, I45): some applied pin's start had passed, so the step was
    #: placed at `current_week .. current_week + L − 1` instead.
    pin_lapsed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    #: P42 (ADR 0056 R42-4, I50): R42-4 evaluated by the scheduler on the run
    #: input. False for a queued P3 (In Queue) and for every P4/Q project in a
    #: schedulable status. Every within-year / spillover / left-out KPI counts
    #: only rows where this is true (R42-6, I53). Served from this row only.
    counts_toward_year: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    #: P42 (R42-3, I49): a non-frozen P4/Q project in a schedulable status,
    #: never scheduled ("Not scheduled (P4)").
    not_scheduled_priority: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    #: P53 (R53-3, migration p53a_week_line): the priority band in the run
    #: input ("P1".."P4", "Q" or NULL). NULL on every pre-P53 row; the
    #: delivery table is then not served (`pre_p53_run`), never filled from
    #: the live band.
    priority_at_run: Mapped[str | None] = mapped_column(String(8), nullable=True)
    #: P53 (R53-2, migration p53a_week_line): `no_leader` / `no_chamber` /
    #: `data_error` / `beyond_horizon` as the scheduler's diagnostics gave it
    #: (`scheduling.delivery.outcome_left_out_reason`); NULL when placed and on
    #: every pre-P53 row.
    left_out_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
    #: P68 (ADR 0077 R68-8 as ruled, migration `p76a`): the engine's
    #: `ProjectScheduleOutcome.multi_resource` (scheduling key 2). False on
    #: every older row.
    multi_resource: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )

    schedule_run: Mapped[ScheduleRun] = relationship(back_populates="project_outcomes")
    project: Mapped[Project] = relationship(back_populates="schedule_run_outcomes")

    __table_args__ = (
        UniqueConstraint("schedule_run_id", "project_id", name="uq_run_project_outcome"),
    )
