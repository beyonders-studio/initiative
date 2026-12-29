"""The project loaders the generic resource-access registry uses, and the
write a project's update makes.

A grant loader (just enough eager-loading for the authorization engine + the
write-holder diff) and the hydrated loader a serialized ``ProjectRead`` reads.
Kept in the service layer so the project endpoints and
``resource_access`` share one implementation (and to avoid an
endpoint↔resource_access import cycle).
"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import HTTPException, status
from sqlalchemy.orm import selectinload, undefer
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.messages import InitiativeMessages
from app.core.tools import Tool
from app.db.guild_standing import ActorContext
from app.models.platform.user import User
from app.models.tenant.project import Project
from app.models.tenant.resource_grant import ResourceGrant
from app.schemas.tenant.project import ProjectUpdate
from app.services.tenant import attachments as attachments_service
from app.services.tenant import pins as pins_service


async def get_project(session: AsyncSession, project_id: int) -> Project | None:
    """Load a project with just what the grant flow needs — its ``grants``
    (owner resolution) and the level the request holds on it. RLS scopes the
    row to the request's guild."""
    stmt = (
        select(Project)
        .where(Project.id == project_id)
        .options(
            selectinload(Project.grants),
            selectinload(Project.initiative),
            undefer(Project.actions),
        )
    )
    return (await session.exec(stmt)).one_or_none()


async def get_project_hydrated(
    session: AsyncSession, project_id: int, *, populate_existing: bool = False
) -> Project | None:
    """Load a project with everything a serialized ``ProjectRead`` reads.

    The grant loader above carries what the access decision needs; this carries
    that plus what the response does — the grant holders by name and the
    project's task statuses. RLS scopes the row to the request's guild.

    ``populate_existing=True`` refreshes a project already in the session's
    identity map, for a re-read after a commit (``expire_on_commit=False``
    otherwise keeps the collections as they were before the write).
    """
    stmt = (
        select(Project)
        .where(Project.id == project_id)
        .options(
            selectinload(Project.grants).selectinload(ResourceGrant.user),
            selectinload(Project.initiative),
            undefer(Project.actions),
            undefer(Project.folder_id),
            selectinload(Project.task_statuses),
            selectinload(Project.task_types),
        )
    )
    if populate_existing:
        stmt = stmt.execution_options(populate_existing=True)
    return (await session.exec(stmt)).one_or_none()


async def update_project(
    session: AsyncSession,
    project: Project,
    changes: ProjectUpdate,
    *,
    user: User | None,
    context: ActorContext,
) -> Project:
    """Write ``changes`` to ``project``, which the caller commits."""
    update_data = changes.model_dump(exclude_unset=True)
    # Pinning lists the project in its initiative's sidebar, which is the
    # initiative's to arrange: it needs whoever manages the initiative, where
    # plain write access is enough for the rest of the payload.
    if "pinned" in update_data:
        pinned = update_data.pop("pinned")
        if not pins_service.manages(context, project.initiative_id):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=InitiativeMessages.MANAGER_REQUIRED,
            )
        if pinned:
            await pins_service.pin(
                session,
                initiative_id=project.initiative_id,
                kind=Tool.project.value,
                entity_id=project.id,
            )
        else:
            await pins_service.unpin(
                session, kind=Tool.project.value, entity_id=project.id
            )

    for field, value in update_data.items():
        setattr(project, field, value)
    project.updated_at = datetime.now(UTC)

    session.add(project)
    await attachments_service.claim_uploads(session, project)
    return project
