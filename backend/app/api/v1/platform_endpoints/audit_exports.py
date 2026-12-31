"""Asking for the audit log's entries about a community.

The app records the request and says how it is going. The exporter
(``app.audit_export``) checks it, answers it and mails the link; none of what
it reads or writes passes through here.
"""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlmodel import col, select

from app.api.deps import (
    CommunityIdPath,
    SeatSessionDep,
    SeatWriteSessionDep,
    get_current_active_user,
)
from app.api.refusals import refuses
from app.core.audit_events import AuditEventType
from app.core.config import settings
from app.core.messages import AuditExportMessages, GuildMessages
from app.db.session import require_guild_context
from app.models.platform.audit_export import AuditExport
from app.models.platform.guild import Guild
from app.models.platform.user import User
from app.schemas.platform.audit_export import (
    AuditExportCreate,
    AuditExportRead,
    AuditExportState,
)
from app.services import audit as audit_service
from app.services.platform import rules

router = APIRouter()

CurrentUserDep = Annotated[User, Depends(get_current_active_user)]


@router.get("/{community_id}/audit-export", response_model=AuditExportState)
async def read_audit_export(
    guild_id: CommunityIdPath, session: SeatSessionDep
) -> AuditExportState:
    """Whether the community can export its audit log, and how its last export
    went. For its superadmins."""
    latest = (
        await session.exec(
            select(AuditExport)
            .where(AuditExport.guild_id == guild_id)
            .order_by(col(AuditExport.created_at).desc())
            .limit(1)
        )
    ).first()
    return AuditExportState(
        offered=settings.AUDIT_EXPORT_ENABLED,
        included=await rules.community_value(session, guild_id, "audit_export"),
        latest=AuditExportRead.model_validate(latest) if latest else None,
    )


@router.post(
    "/{community_id}/audit-export",
    response_model=AuditExportRead,
    status_code=status.HTTP_201_CREATED,
    responses=refuses(
        {
            403: [
                AuditExportMessages.AUDIT_EXPORT_NOT_IN_PLAN,
                GuildMessages.COMMUNITY_SUPERADMIN_REQUIRED,
            ],
            404: [AuditExportMessages.AUDIT_EXPORT_NOT_OFFERED],
            409: [AuditExportMessages.AUDIT_EXPORT_IN_PROGRESS],
            422: [AuditExportMessages.AUDIT_EXPORT_RANGE_INVALID],
        }
    ),
)
async def request_audit_export(
    guild_id: CommunityIdPath,
    payload: AuditExportCreate,
    session: SeatWriteSessionDep,
    current_user: CurrentUserDep,
) -> AuditExportRead:
    """Ask for the audit log's entries about the community between two times.

    It can take a while. Whoever asks gets an email with a link when the file is
    ready, and only they can download it. A community has one export at a time."""
    if not settings.AUDIT_EXPORT_ENABLED:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=AuditExportMessages.AUDIT_EXPORT_NOT_OFFERED,
        )
    # A seat lent by a settings grant reads this and asks for nothing.
    if not require_guild_context(session).is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=GuildMessages.COMMUNITY_SUPERADMIN_REQUIRED,
        )
    if not await rules.community_value(session, guild_id, "audit_export"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=AuditExportMessages.AUDIT_EXPORT_NOT_IN_PLAN,
        )
    # The log holds nothing about a community from before it was made, nor from
    # after now.
    created = (
        await session.exec(select(Guild.created_at).where(Guild.id == guild_id))
    ).one()
    starts_at = max(payload.starts_at, created)
    ends_at = min(payload.ends_at, datetime.now(UTC))
    if ends_at <= starts_at:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=AuditExportMessages.AUDIT_EXPORT_RANGE_INVALID,
        )
    export = AuditExport(
        guild_id=guild_id,
        requested_by_id=current_user.id,
        starts_at=starts_at,
        ends_at=ends_at,
        format=payload.format.value,
    )
    session.add(export)
    try:
        await session.flush()
    except IntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=AuditExportMessages.AUDIT_EXPORT_IN_PROGRESS,
        ) from exc
    read = AuditExportRead.model_validate(export)
    await audit_service.record(
        session,
        event_type=AuditEventType.AUDIT_EXPORT_REQUESTED,
        actor_user_id=current_user.id,
        guild_id=guild_id,
        detail={
            "export_id": str(read.id),
            "starts_at": starts_at.isoformat(),
            "ends_at": ends_at.isoformat(),
            "format": read.format.value,
        },
    )
    await session.commit()
    return read
