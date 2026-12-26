"""Contact endpoints — the address book tool.

Each contact is its own item with its own sharing, as a file is: creation is
gated at the initiative level (contacts_enabled + create_contacts), and
everything after that flows from the contact's resource grants
(``resource_grants`` + ``PUT /{id}/grants``).

A contact with no initiative is one of the **community's contacts**. It lives
inside the community contacts plug-in, whose install owns it, and is made by
holders of the ``community_contacts`` surface, or by an installed plug-in on a
token not narrowed to one initiative, acting as itself or for a member who
holds that surface. Members read it through the
share with everyone; a guest reads one only where it is shared with them by
name. Holders of the surface edit it, and so does anyone given write on it.
An initiative's content may link to one.
"""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlmodel import select

from app.api import resource_access
from app.api.actor_route import ActorRoute
from app.api.deps import (
    ActorContext,
    ActorSessionDep,
    ActorUserDep,
    GuildContextDep,
    RLSSessionDep,
    get_current_active_user,
    plugin_scope,
)
from app.api.refusals import (
    refuses,
)
from app.core.messages import (
    AttachmentMessages,
    CommonMessages,
    ContactMessages,
    FolderMessages,
    GuildMessages,
    InitiativeMessages,
    KindMessages,
    PluginMessages,
    PropertyMessages,
    SharingMessages,
    TagMessages,
)
from app.core.tools import Tool
from app.models.platform.user import User
from app.models.tenant.comment import Comment, said_on
from app.models.tenant.contact import DETAILS, Contact
from app.schemas.tenant.contact import ContactCreate, ContactRead, ContactUpdate
from app.schemas.tenant.resource_grant import initiative_readable
from app.schemas.tenant.tool import serialize_tool
from app.services.tenant import attachments as attachments_service
from app.services.tenant import contacts as contacts_service
from app.services.tenant import folders as folders_service
from app.services.tenant import metadata as metadata_service
from app.services.tenant import ownership as ownership_service
from app.services.tenant import tags as tags_service

router = APIRouter(route_class=ActorRoute)

CurrentUserDep = Annotated[User, Depends(get_current_active_user)]
#: The routes an installed plug-in may call, under the contacts scopes.
ContactsRead = Annotated[ActorContext, Depends(plugin_scope("contacts:read"))]
ContactsWrite = Annotated[ActorContext, Depends(plugin_scope("contacts:write"))]


@router.get(
    "/{contact_id}",
    response_model=ContactRead,
    responses=refuses(
        {
            403: [KindMessages.NO_ACCESS, KindMessages.TOOL_NOT_ENABLED],
            404: [KindMessages.NOT_FOUND],
        }
    ),
)
async def read_contact(
    contact_id: int,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: ContactsRead,
) -> ContactRead:
    """One contact."""
    contact = await resource_access.load_authorized(
        session, Tool.contact, contact_id, current_user, guild_context, hydrated=True
    )
    return serialize_tool(
        ContactRead, contact, user_id=guild_context.user_id, context=guild_context
    )


@router.post(
    "",
    response_model=ContactRead,
    status_code=status.HTTP_201_CREATED,
    responses=refuses(
        {
            400: [
                PropertyMessages.INVALID_VALUE_FOR_TYPE,
                PropertyMessages.OPTION_NOT_IN_DEFINITION,
                TagMessages.INVALID_TAG_IDS,
            ],
            403: [
                ContactMessages.PLUGIN_INITIATIVE_REQUIRED,
                GuildMessages.COMMUNITY_ADMIN_REQUIRED,
                KindMessages.COMMUNITY_PLUGIN_REQUIRED,
                KindMessages.CREATE_PERMISSION_REQUIRED,
                KindMessages.TOOL_NOT_ENABLED,
                PluginMessages.SHARING_NOT_AVAILABLE,
                PropertyMessages.SIGNER_ONLY,
            ],
            404: [
                FolderMessages.NOT_FOUND,
                InitiativeMessages.NOT_FOUND,
                KindMessages.NOT_FOUND,
                PropertyMessages.DEFINITION_NOT_FOUND,
            ],
            422: [
                CommonMessages.PERSON_CANNOT_READ,
                CommonMessages.RESERVED_SIGIL_IN_NAME,
                ContactMessages.PHONE_INVALID,
                ContactMessages.WEBSITE_INVALID,
                KindMessages.GRANTEE_LACKS_ACCESS,
                PluginMessages.REFERENCE_UNKNOWN,
                SharingMessages.PLUGIN_INSTALL_GRANT_NOT_SET_HERE,
            ],
        }
    ),
)
async def create_contact(
    contact_in: ContactCreate,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: ContactsWrite,
) -> ContactRead:
    """Create a contact.

    In an initiative it takes that initiative's contacts switched on and the
    ``create_contacts`` permission, or an administrator, and whoever makes it owns it.

    With ``initiative_id`` omitted it is one of the community's contacts: it takes the
    community contacts plug-in, which owns it, and the ``community_contacts``
    permission. An installed plug-in makes one with a token not narrowed to one
    initiative.
    """
    resource_access.refuse_plugin_sharing(guild_context, contact_in, "grants")
    initiative_id = contact_in.initiative_id
    holder: int | None = None
    if initiative_id is None:
        holder = await contacts_service.community_holder(session, guild_context)
    else:
        await resource_access.prepare_create(
            session, Tool.contact, initiative_id, current_user, guild_context
        )

    contact = Contact(
        initiative_id=initiative_id,
        **contact_in.model_dump(include={"name", "is_organization", *DETAILS}),
    )
    session.add(contact)
    await session.flush()

    if holder is None or current_user is None:
        # A plug-in's community contact was given to its holder by the
        # insert's trigger; only the sharing its create asked for is left.
        await resource_access.grant_initial_sharing(
            session,
            guild_context,
            Tool.contact,
            user=current_user,
            resource_id=contact.id,
            initiative_id=initiative_id,
            payload=contact_in,
            grants=contact_in.grants,
        )
    else:
        await ownership_service.give_to_install(
            session,
            Tool.contact,
            contact,
            install_id=holder,
            guild_id=guild_context.guild_id,
            grants=contact_in.grants,
            actor_user_id=current_user.id,
        )
    if contact_in.tag_ids:
        await tags_service.set_entity_tags(
            session,
            tags_service.TOOL_TAG_LINKS[Tool.contact],
            guild_id=guild_context.guild_id,
            entity_id=contact.id,
            tag_ids=contact_in.tag_ids,
        )
    await metadata_service.write_on_create(session, contact, contact_in.properties)
    await folders_service.write_on_create(session, contact, contact_in.folder_id)
    await session.commit()
    return await read_after_write(session, contact.id, current_user, guild_context)


@router.patch(
    "/{contact_id}",
    response_model=ContactRead,
    responses=refuses(
        {
            403: [
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [KindMessages.NOT_FOUND],
            422: [
                CommonMessages.FIELD_CANNOT_BE_NULL,
                CommonMessages.RESERVED_SIGIL_IN_NAME,
                ContactMessages.PHONE_INVALID,
                ContactMessages.WEBSITE_INVALID,
            ],
        }
    ),
)
async def update_contact(
    contact_id: int,
    contact_in: ContactUpdate,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: ContactsWrite,
) -> ContactRead:
    """Change a contact. A list sent replaces the one there."""
    contact = await resource_access.load_authorized(
        session,
        Tool.contact,
        contact_id,
        current_user,
        guild_context,
        access="write",
    )
    await contacts_service.update_contact(
        session, contact, contact_in, user=current_user, context=guild_context
    )
    await session.commit()
    return await read_after_write(session, contact_id, current_user, guild_context)


@router.post(
    "/{contact_id}/move",
    response_model=ContactRead,
    responses=refuses(
        {
            400: [ContactMessages.ALREADY_IN_COMMUNITY],
            403: [
                ContactMessages.PLUGIN_INITIATIVE_REQUIRED,
                GuildMessages.COMMUNITY_ADMIN_REQUIRED,
                InitiativeMessages.CONTENT_KEPT_IN,
                KindMessages.COMMUNITY_PLUGIN_REQUIRED,
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [KindMessages.NOT_FOUND],
            422: [SharingMessages.PLUGIN_INSTALL_GRANT_NOT_SET_HERE],
            507: [
                AttachmentMessages.POOL_STORAGE_FULL,
                AttachmentMessages.STORAGE_QUOTA_EXCEEDED,
            ],
        }
    ),
)
async def move_contact(
    contact_id: int,
    session: RLSSessionDep,
    current_user: CurrentUserDep,
    guild_context: GuildContextDep,
) -> ContactRead:
    """Move an initiative's contact into the community's contacts.

    It needs write on the contact, the ``community_contacts`` surface and the
    community contacts plug-in, and is refused when its initiative keeps its
    content in. It is then the community's as a new one is: owned by the
    plug-in's install and shared with every member. Its initiative's property
    values are dropped, since their definitions are the initiative's, and the
    files its comments show are kept for the community. Its links stay,
    now running from the initiative's side to the community's.
    """
    contact = await resource_access.load_authorized(
        session,
        Tool.contact,
        contact_id,
        current_user,
        guild_context,
        access="write",
    )
    if contact.initiative_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=ContactMessages.ALREADY_IN_COMMUNITY,
        )
    holder = await contacts_service.community_holder(session, guild_context)
    await resource_access.require_stays_in(session, contact.initiative_id, None)

    await metadata_service.drop_values(
        session, Tool.contact.value, [contact.id], moved=True
    )
    # The community's contacts are in no folder.
    await folders_service.purge_for_entities(session, Tool.contact.value, [contact.id])
    contact.initiative = None
    contact.initiative_id = None
    contact.updated_at = datetime.now(UTC)
    session.add(contact)
    await session.flush()
    await ownership_service.give_to_install(
        session,
        Tool.contact,
        contact,
        install_id=holder,
        guild_id=guild_context.guild_id,
        grants=initiative_readable(),
        actor_user_id=current_user.id,
    )
    comments = await session.exec(select(Comment).where(said_on("contact", contact.id)))
    await attachments_service.claim_uploads(session, *comments.all(), carried=True)
    await session.commit()
    return await read_after_write(session, contact_id, current_user, guild_context)


async def read_after_write(
    session: RLSSessionDep,
    contact_id: int,
    user: User | None,
    guild_context: ActorContext,
) -> ContactRead:
    """The contact a write answers with: re-read after the commit, serialized.

    Registered in ``tool_lists.TOOL_LISTS`` so the shared sharing route
    (``tool_grants.py``) answers in this tool's own shape.
    """
    contact = await contacts_service.get_contact_hydrated(
        session, contact_id, populate_existing=True
    )
    if contact is None:
        raise Tool.contact.not_found()
    return serialize_tool(
        ContactRead, contact, user_id=guild_context.user_id, context=guild_context
    )
