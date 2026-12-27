"""Files and links per project step (ADR 0079, DOMAIN_RULES R70-6 … R70-10, I75).

Nothing here is scheduler input: no function in this module reads or writes
anything the engine consumes, and none sets `schedule_stale` (I75).

- `live_step_ids`: the project's live steps (its workflow's steps plus its
  live project-only steps, ADR 0078), the R70-8 write check's set.
- `require_live_step`: 422 `STEP_NOT_IN_PROJECT` for any other id.
- `validate_link_url`: the R70-7 URL rules, 422 `BAD_URL`.
- `step_link_read` / `live_step_links`: the read model (live links only).
- `attachment_counts`: the Gantt's "N files, M links" (ADR 0079 §10), one
  grouped query per Gantt read.
- `link_audit_state`: the audit payload. Host and title length only, never
  the URL (a URL may carry tokens, R70-10).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import func, literal, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from api.errors import HTTP_422, CodedHTTPException
from core.principal import Principal
from models.project import Project
from models.workflow import WorkflowStepTemplate, project_templates_filter
from models.workspace import ProjectFile, ProjectStepLink
from schemas.workspace import STEP_LINK_URL_MAX, StepLinkRead

#: R70-7: at most this many live links per (project, step).
MAX_LINKS_PER_STEP = 50
_ALLOWED_SCHEMES = frozenset({"http", "https"})


async def live_step_ids(db: AsyncSession, project: Project) -> set[str]:
    """R70-8: the workflow's steps plus the project's live project-only steps."""

    rows = await db.execute(
        select(WorkflowStepTemplate.id).where(
            WorkflowStepTemplate.workflow_id == project.workflow_id,
            project_templates_filter(project.id),
        )
    )
    return set(rows.scalars().all())


async def require_live_step(db: AsyncSession, project: Project, step_id: str) -> None:
    if step_id not in await live_step_ids(db, project):
        raise CodedHTTPException(
            HTTP_422,
            "STEP_NOT_IN_PROJECT",
            f"Step {step_id} is not a step of this project.",
        )


def _bad_url(reason: str) -> CodedHTTPException:
    return CodedHTTPException(HTTP_422, "BAD_URL", f"The link is not allowed: {reason}.")


def _has_forbidden_char(value: str) -> bool:
    """Whitespace, C0/C1 control characters, DEL, and the Unicode format /
    separator characters a browser might hide (bidi overrides, zero-width)."""

    for ch in value:
        code = ord(ch)
        if code < 32 or 127 <= code < 160 or ch.isspace():
            return True
        if 0x200B <= code <= 0x200F or 0x202A <= code <= 0x202E or 0x2060 <= code <= 0x206F:
            return True
        if code in (0xFEFF, 0x2028, 0x2029):
            return True
    return False


def validate_link_url(raw: str) -> tuple[str, str]:
    """R70-7. Returns `(url, host)`: the trimmed URL to store and its
    lower-case host. Raises 422 `BAD_URL` for anything else."""

    url = raw.strip()
    if not url:
        raise _bad_url("it is empty")
    if len(url) > STEP_LINK_URL_MAX:
        raise _bad_url(f"it is longer than {STEP_LINK_URL_MAX} characters")
    if _has_forbidden_char(url) or "\\" in url:
        raise _bad_url("it contains spaces, control characters or backslashes")
    try:
        parts = urlsplit(url)
        port = parts.port  # noqa: F841 - raises ValueError on a malformed port
        host = parts.hostname
    except ValueError as exc:
        raise _bad_url("it is not a valid web address") from exc
    if parts.scheme.lower() not in _ALLOWED_SCHEMES:
        raise _bad_url("only http and https links are accepted")
    if "@" in parts.netloc or parts.username is not None or parts.password is not None:
        raise _bad_url("it must not contain a user name or password")
    if not host:
        raise _bad_url("it has no host")
    return url, host.lower()


def link_host(url: str) -> str:
    """The stored URL's host (already validated on write)."""

    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:  # pragma: no cover - stored URLs were validated
        return ""


def link_audit_state(project: Project, link: ProjectStepLink, **extra: Any) -> dict[str, Any]:
    """R70-10: `{project_id, step_id, host, title_length}`. Never the URL."""

    return {
        "project_id": str(project.id),
        "step_id": link.step_id,
        "host": link_host(link.url),
        "title_length": len(link.title),
        **extra,
    }


def step_link_read(
    link: ProjectStepLink, principal: Principal, names: dict[uuid.UUID, str] | None = None
) -> StepLinkRead:
    from services.workspace import _name_if_self

    return StepLinkRead(
        id=link.id,
        step_id=link.step_id,
        url=link.url,
        title=link.title,
        created_by_name=_name_if_self(principal, link.created_by_user_id, names),
        created_at=link.created_at,
    )


async def live_step_links(db: AsyncSession, project_id: uuid.UUID) -> list[ProjectStepLink]:
    rows = await db.execute(
        select(ProjectStepLink)
        .where(ProjectStepLink.project_id == project_id, ProjectStepLink.removed_at.is_(None))
        .order_by(ProjectStepLink.step_id, ProjectStepLink.created_at, ProjectStepLink.id)
    )
    return list(rows.scalars().all())


async def count_live_links(db: AsyncSession, project_id: uuid.UUID, step_id: str) -> int:
    return (
        await db.execute(
            select(func.count())
            .select_from(ProjectStepLink)
            .where(
                ProjectStepLink.project_id == project_id,
                ProjectStepLink.step_id == step_id,
                ProjectStepLink.removed_at.is_(None),
            )
        )
    ).scalar_one()


async def attachment_counts(
    db: AsyncSession, project_ids: Iterable[uuid.UUID]
) -> dict[tuple[uuid.UUID, str], tuple[int, int]]:
    """ADR 0079 §10: `{(project_id, step_id): (files, links)}` for the given
    projects, in ONE grouped query: one file per (project, display_name) at the
    step of its highest version (P70-R01, as the card), plus live links.
    Pairs with neither are absent."""

    ids = list(set(project_ids))
    if not ids:
        return {}
    # P70-R01: one file per (project, display_name), placed at the step of
    # its highest `version` -- the same rule as the card's `attachmentsByStep`
    # (`groupFiles` by exact display name, newest version first). Older
    # versions never count, and a newest version with no step counts nowhere.
    ranked = (
        select(
            ProjectFile.project_id.label("project_id"),
            ProjectFile.step_id.label("step_id"),
            func.row_number()
            .over(
                partition_by=(ProjectFile.project_id, ProjectFile.display_name),
                order_by=ProjectFile.version.desc(),
            )
            .label("rn"),
        )
        .where(ProjectFile.project_id.in_(ids))
        .subquery()
    )
    files = select(
        ranked.c.project_id.label("project_id"),
        ranked.c.step_id.label("step_id"),
        literal(1).label("is_file"),
    ).where(ranked.c.rn == 1, ranked.c.step_id.is_not(None))
    links = select(
        ProjectStepLink.project_id.label("project_id"),
        ProjectStepLink.step_id.label("step_id"),
        literal(0).label("is_file"),
    ).where(ProjectStepLink.project_id.in_(ids), ProjectStepLink.removed_at.is_(None))
    both = union_all(files, links).subquery()
    stmt = select(
        both.c.project_id,
        both.c.step_id,
        func.sum(both.c.is_file),
        func.count() - func.sum(both.c.is_file),
    ).group_by(both.c.project_id, both.c.step_id)
    return {
        (pid, sid): (int(n_files), int(n_links))
        for pid, sid, n_files, n_links in (await db.execute(stmt)).all()
    }
