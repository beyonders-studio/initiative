"""The community's mail name and its addresses (``app.services.inbound_email``).

Every member reads whether and where the community receives email, and the
addresses of what they can reach. Holders of the ``profile`` surface pick the
mail name, beside the community's name, where its plan includes email.
Whoever may change a project or a calendar names its address; an install's is
the seat's (``guild_plugins``).
"""

from typing import Annotated

from fastapi import APIRouter, Depends, status

from app.api import resource_access
from app.api.deps import (
    CurrentUser,
    GuildContextDep,
    RLSSessionDep,
    SettingsContextDep,
    SettingsRLSSessionDep,
    require_surface,
)
from app.api.refusals import refuses
from app.core.messages import EmailMessages, KindMessages
from app.core.tools import Tool
from app.db.guild_standing import GuildContext
from app.models.platform.guild import AdminSurface
from app.schemas.query import ItemList
from app.schemas.tenant.email import (
    CommunityEmailRead,
    EmailAddressRead,
    EmailAddressWrite,
    MailNameWrite,
)
from app.services.permissions import Action
from app.services.tenant import email_addresses

router = APIRouter()

ProfileWrite = Annotated[
    GuildContext,
    Depends(require_surface(AdminSurface.profile, settings=True, write=True)),
]


@router.get("", response_model=CommunityEmailRead)
async def read_community_email(
    session: SettingsRLSSessionDep, guild_context: SettingsContextDep
) -> CommunityEmailRead:
    """Whether this deployment receives email, under which domain, whether the
    community's plan includes it, and the community's mail name."""
    return await email_addresses.read(session, guild_context.guild_id)


@router.put(
    "",
    response_model=CommunityEmailRead,
    responses=refuses(
        {
            403: [EmailMessages.EMAIL_NOT_ENTITLED],
            404: [EmailMessages.EMAIL_NOT_RECEIVED],
            409: [EmailMessages.MAIL_NAME_TAKEN],
            422: [EmailMessages.MAIL_LABEL_INVALID],
        }
    ),
)
async def set_community_mail_name(
    body: MailNameWrite, session: SettingsRLSSessionDep, guild_context: ProfileWrite
) -> CommunityEmailRead:
    """Pick the community's mail name, which its addresses sit under. A name
    another community has had is refused (409); the name it moves off takes no
    more mail."""
    await email_addresses.set_mail_name(session, guild_context.guild_id, body.mail_name)
    return await email_addresses.read(session, guild_context.guild_id)


@router.get("/addresses", response_model=ItemList[EmailAddressRead])
async def list_email_addresses(
    session: RLSSessionDep, guild_context: GuildContextDep
) -> ItemList[EmailAddressRead]:
    """The community's addresses, of what the reader can reach."""
    return ItemList(items=await email_addresses.addresses(session))


@router.put(
    "/addresses",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=refuses(
        {
            403: [
                EmailMessages.EMAIL_NOT_ENTITLED,
                KindMessages.NOT_FOUND,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [EmailMessages.EMAIL_NOT_RECEIVED, KindMessages.NOT_FOUND],
            409: [EmailMessages.EMAIL_ADDRESS_TAKEN, EmailMessages.MAIL_NAME_REQUIRED],
            422: [
                EmailMessages.EMAIL_ADDRESS_ONE_TARGET,
                EmailMessages.MAIL_LABEL_INVALID,
            ],
        }
    ),
)
async def set_email_address(
    body: EmailAddressWrite,
    session: RLSSessionDep,
    current_user: CurrentUser,
    guild_context: GuildContextDep,
) -> None:
    """Give a project or a calendar its address, replacing the one it has, or
    take it away (``name`` null). Asks to edit it."""
    kind, target_id = (
        (Tool.project, body.project_id)
        if body.project_id is not None
        else (Tool.calendar, body.calendar_id)
    )
    assert target_id is not None
    await resource_access.load_authorized(
        session, kind, target_id, current_user, guild_context, action=Action.edit
    )
    await email_addresses.set_address(
        session,
        guild_context.guild_id,
        body.name,
        project_id=body.project_id,
        calendar_id=body.calendar_id,
    )
