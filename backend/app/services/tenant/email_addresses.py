"""The community's mail name and its addresses, as its settings change them.

What mail to them becomes is ``app.services.inbound_email``. Each function
runs on the caller's routed session, whose row security decides who may change
what; the caller has already checked the same, to answer with a reason.
"""

from __future__ import annotations

from sqlalchemy.exc import IntegrityError
from sqlmodel import col, delete, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.core.errors import CodedError
from app.core.messages import EmailMessages
from app.models.platform.mail_name import MailName
from app.models.tenant.email_address import EmailAddress
from app.schemas.tenant.email import CommunityEmailRead, EmailAddressRead
from app.services.platform import rules
from app.services.tenant import brand as brand_service


def receives_email() -> None:
    """Refuse when this deployment receives no email."""
    if not settings.INBOUND_EMAIL_DOMAIN:
        raise CodedError(EmailMessages.EMAIL_NOT_RECEIVED, 404)


async def read(session: AsyncSession, guild_id: int) -> CommunityEmailRead:
    """Whether and where the community receives email."""
    if not settings.INBOUND_EMAIL_DOMAIN:
        return CommunityEmailRead()
    row = await brand_service.settings_row(session)
    return CommunityEmailRead(
        domain=settings.INBOUND_EMAIL_DOMAIN,
        enabled=bool(await rules.community_value(session, guild_id, "email")),
        mail_name=row.mail_name,
    )


async def _require_email(session: AsyncSession, guild_id: int) -> None:
    receives_email()
    if not await rules.community_value(session, guild_id, "email"):
        raise CodedError(EmailMessages.EMAIL_NOT_ENTITLED, 403)


async def set_mail_name(session: AsyncSession, guild_id: int, name: str) -> None:
    """Give the community the mail name ``name``. A name it had before is its
    own still; one any other community has had is refused. The name it moves
    off takes no more mail. Commits."""
    await _require_email(session, guild_id)
    row = await brand_service.settings_row(session, lock=True)
    if row.mail_name == name:
        return
    # Its own rows are the only ones it reads.
    if (
        await session.exec(select(MailName.name).where(MailName.name == name))
    ).first() is None:
        try:
            async with session.begin_nested():
                session.add(MailName(name=name, guild_id=guild_id))
        except IntegrityError:
            raise CodedError(EmailMessages.MAIL_NAME_TAKEN, 409)
    row.mail_name = name
    session.add(row)
    await session.commit()


async def addresses(session: AsyncSession) -> list[EmailAddressRead]:
    """Every address in the community the reader can see."""
    rows = await session.exec(select(EmailAddress).order_by(col(EmailAddress.name)))
    return [EmailAddressRead.model_validate(row, from_attributes=True) for row in rows]


async def set_address(
    session: AsyncSession,
    guild_id: int,
    name: str | None,
    *,
    project_id: int | None = None,
    calendar_id: int | None = None,
    install_id: int | None = None,
) -> None:
    """Give one target the address ``name``, replacing the one it has, or take
    its address away with ``None``. Adding one asks for email and a mail name;
    taking one away asks for neither. Commits."""
    if name is not None:
        await _require_email(session, guild_id)
        if (await brand_service.settings_row(session)).mail_name is None:
            raise CodedError(EmailMessages.MAIL_NAME_REQUIRED, 409)
    target = {
        "project_id": project_id,
        "calendar_id": calendar_id,
        "install_id": install_id,
    }
    ((column, target_id),) = [(k, v) for k, v in target.items() if v is not None]
    await session.exec(
        delete(EmailAddress).where(getattr(EmailAddress, column) == target_id)  # type: ignore[arg-type]
    )
    if name is not None:
        try:
            async with session.begin_nested():
                session.add(EmailAddress(name=name, **{column: target_id}))
        except IntegrityError:
            raise CodedError(EmailMessages.EMAIL_ADDRESS_TAKEN, 409)
    await session.commit()
