"""SQLAlchemy 2.0 async data model for the RPD Web Application.

Import everything here so that (a) `Base.metadata` has every table registered
before Alembic autogenerates against it (P1-T02: `from models import Base;
target_metadata = Base.metadata`), and (b) callers can do
`from models import Project, Engineer, ...` without knowing the internal module
layout.

Deliberately excludes anything under `scheduling/` — that package is
algorithm-engineer's, is not part of the persistence model, and per P2-T01 will
be pure dataclasses with no DB dependency at all.
"""

from models.audit import AuditLogEntry
from models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from models.category import Category
from models.chamber import Chamber
from models.checkin import ScheduleRunFollowUp, StageCheckin
from models.currency import CurrencyRate
from models.engineer import Engineer, EngineerInactivePeriod, ProjectLeaderHistory
from models.export import ExportJob
from models.hub import Hub, HubWorkCalendar
from models.import_scenario import ImportFormatSettings, WhatifImportScenario
from models.notification import Notification
from models.plan_week_rollover import PlanWeekRollover
from models.priority import (
    PriorityApplicationResult,
    PriorityApplicationRun,
    PriorityScore,
)
from models.project import Project
from models.project_access import ProjectAccessGrant
from models.project_leader import ProjectLeader
from models.project_step_helper import ProjectStepHelper
from models.scenario import ScenarioApplyChange, ScenarioApplyRun
from models.schedule import ScheduleRun, ScheduleRunProjectOutcome, ScheduleRunProjectStep
from models.scheduling_settings import SchedulingSettings
from models.scoring_rubric import PriorityDimensionScore, RubricVersion, ScoringDimension
from models.user import Role, User, UserHubScope, UserRole
from models.vip import VipItem, vip_item_projects
from models.workflow import (
    ProjectWorkflowStep,
    TemplateChange,
    Workflow,
    WorkflowLeadTime,
    WorkflowStepTemplate,
)
from models.workspace import ProjectComment, ProjectFile, ProjectStepLink

__all__ = [
    "Base",
    "TimestampMixin",
    "UUIDPrimaryKeyMixin",
    "Category",
    "Hub",
    "HubWorkCalendar",
    "Engineer",
    "EngineerInactivePeriod",
    "ProjectLeaderHistory",
    "ProjectLeader",
    "ProjectStepHelper",
    "Chamber",
    "CurrencyRate",
    "Workflow",
    "WorkflowStepTemplate",
    "WorkflowLeadTime",
    "ProjectWorkflowStep",
    "TemplateChange",
    "Project",
    "ProjectAccessGrant",
    "ProjectFile",
    "ProjectComment",
    "ProjectStepLink",
    "StageCheckin",
    "ScheduleRunFollowUp",
    "PriorityScore",
    "PriorityApplicationRun",
    "PriorityApplicationResult",
    "ScoringDimension",
    "RubricVersion",
    "PriorityDimensionScore",
    "PlanWeekRollover",
    "ScheduleRun",
    "SchedulingSettings",
    "ScheduleRunProjectStep",
    "ScheduleRunProjectOutcome",
    "AuditLogEntry",
    "ScenarioApplyRun",
    "ScenarioApplyChange",
    "ExportJob",
    "Notification",
    "User",
    "Role",
    "UserRole",
    "UserHubScope",
    "VipItem",
    "vip_item_projects",
    "ImportFormatSettings",
    "WhatifImportScenario",
]
