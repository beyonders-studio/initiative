"""Wiki endpoints — a body of linked pages in an initiative.

Creation is gated at the initiative level (wikis_enabled + create_wikis);
everything after that flows from the wiki's resource-grant DAC
(``resource_grants`` + ``PUT /{id}/grants``), like every other tool.

Three things here are the wiki's own rather than the generic tool shape:

* **Pages are content, not tools.** A page is added under its wiki —
  ``/wikis/{id}/pages`` — and addressed after that by its own id at
  ``/wiki-pages/{id}``. Adding, editing or moving one asks for **write** access
  on the wiki, the way editing a task asks for write on its project.
* **The tree comes back whole.** ``GET /{id}/pages`` returns every page of a
  wiki, flat and in reading order, because the navigation draws all of it at
  once. The rows carry no bodies, so the payload grows with the number of
  pages rather than with what has been written on them.
* **A page knows what points at it.** Saving a body records the ``[[ ]]``
  links it makes in ``relationships``, beside the connections people drew by
  hand, so ``GET /relationships?entity=wiki_page:{id}`` reads a page's links
  both ways — which is what makes a wiki a web rather than a folder.
"""

from copy import deepcopy
from typing import Annotated, Any

from fastapi import APIRouter, Depends, status
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api import resource_access, tool_copy
from app.api.actor_route import ActorRoute
from app.api.deps import (
    ActorContext,
    ActorSessionDep,
    ActorUserDep,
    AIRequestDep,
    GuildContext,
    GuildContextDep,
    RLSSessionDep,
    get_current_active_user,
    plugin_scope,
)
from app.api.refusals import (
    AI_PROVIDER_CODES,
    AI_SETUP_CODES,
    refuses,
)
from app.core.body_limit import max_document_body
from app.core.messages import (
    AIMessages,
    AttachmentMessages,
    CommonMessages,
    FolderMessages,
    InitiativeMessages,
    KindMessages,
    PluginMessages,
    PropertyMessages,
    SharingMessages,
    TagMessages,
    WikiMessages,
)
from app.core.relationships import RelationshipType
from app.core.search import SearchEntityType
from app.core.tools import KINDS, Tool
from app.db import post_commit
from app.models.platform.user import User
from app.models.tenant.wiki import Wiki, WikiPage
from app.schemas.ai_generation import AIStreamEvent
from app.schemas.tenant.share_request import HiddenFiles
from app.schemas.tenant.tool import serialize_tool
from app.schemas.tenant.wiki import (
    WikiCreate,
    WikiPageCreate,
    WikiPageMove,
    WikiPageRead,
    WikiPageTree,
    WikiPageUpdate,
    WikiRead,
    WikiUpdate,
    serialize_file_as_page,
    serialize_wiki_page,
    serialize_wiki_page_summary,
)
from app.services import ai_generation
from app.services.tenant import attachments as attachments_service
from app.services.tenant import content_references
from app.services.tenant import folders as folders_service
from app.services.tenant import metadata as metadata_service
from app.services.tenant import relationships as relationships_service
from app.services.tenant import share_requests as share_requests_service
from app.services.tenant import soft_delete as soft_delete_service
from app.services.tenant import tags as tags_service
from app.services.tenant import wikis as wikis_service
from app.services.tenant.collaboration import (
    current_content,
    versioned,
)

router = APIRouter(route_class=ActorRoute)
#: A page addressed by its own id, mounted at the guild root the way a counter
#: is. Only adding one names its wiki.
pages_router = APIRouter(route_class=ActorRoute)

CurrentUserDep = Annotated[User, Depends(get_current_active_user)]
#: The routes an installed plug-in may call, under the wikis scopes.
WikisRead = Annotated[ActorContext, Depends(plugin_scope("wikis:read"))]
WikisWrite = Annotated[ActorContext, Depends(plugin_scope("wikis:write"))]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def _serialized_page(
    session: AsyncSession, page: WikiPage, guild_context: ActorContext
) -> WikiPageRead:
    """A page as every page route answers with it: its tags and properties,
    and the body it reads as now with that body's version."""
    await tags_service.annotate_tags(session, [page])
    await metadata_service.annotate_properties(session, [page])
    return await versioned(
        serialize_wiki_page(page, context=guild_context),
        guild_context.guild_id,
        SearchEntityType.wiki_page.value,
    )


# ---------------------------------------------------------------------------
# Wikis
# ---------------------------------------------------------------------------


@router.get(
    "/{wiki_id}",
    response_model=WikiRead,
    responses=refuses(
        {
            403: [KindMessages.NO_ACCESS, KindMessages.TOOL_NOT_ENABLED],
            404: [KindMessages.NOT_FOUND],
        }
    ),
)
async def read_wiki(
    wiki_id: int,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: WikisRead,
) -> WikiRead:
    """One wiki, with how many of its files the reader can't open."""
    wiki = await resource_access.load_authorized(
        session, Tool.wiki, wiki_id, current_user, guild_context, hydrated=True
    )
    read = serialize_tool(
        WikiRead, wiki, user_id=guild_context.user_id, context=guild_context
    )
    # A plug-in knows of nothing it can't read, so it is asked nothing.
    if isinstance(guild_context, GuildContext):
        hidden, requested = (
            await share_requests_service.hidden_file_counts(
                session, user_id=guild_context.user_id, wiki_ids=[wiki_id]
            )
        ).get(wiki_id, (0, 0))
        read.hidden_files = HiddenFiles(count=hidden, requested=requested)
    return read


@router.post(
    "",
    response_model=WikiRead,
    status_code=status.HTTP_201_CREATED,
    responses=refuses(
        {
            400: [
                PropertyMessages.INVALID_VALUE_FOR_TYPE,
                PropertyMessages.OPTION_NOT_IN_DEFINITION,
                TagMessages.INVALID_TAG_IDS,
            ],
            403: [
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
                KindMessages.GRANTEE_LACKS_ACCESS,
                PluginMessages.REFERENCE_UNKNOWN,
                SharingMessages.PLUGIN_INSTALL_GRANT_NOT_SET_HERE,
            ],
            507: [
                AttachmentMessages.POOL_STORAGE_FULL,
                AttachmentMessages.STORAGE_QUOTA_EXCEEDED,
            ],
        }
    ),
)
async def create_wiki(
    wiki_in: WikiCreate,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: WikisWrite,
) -> WikiRead:
    """Create a wiki.

    It takes the initiative's permission to make wikis, or an administrator. Whoever
    makes it owns it.
    """
    resource_access.refuse_plugin_sharing(guild_context, wiki_in, "grants")
    initiative = await resource_access.prepare_create(
        session, Tool.wiki, wiki_in.initiative_id, current_user, guild_context
    )

    wiki = Wiki(
        initiative_id=initiative.id,
        name=wiki_in.name.strip(),
        description=(wiki_in.description or "").strip() or None,
    )
    session.add(wiki)
    await session.flush()

    await resource_access.grant_initial_sharing(
        session,
        guild_context,
        Tool.wiki,
        user=current_user,
        resource_id=wiki.id,
        initiative_id=initiative.id,
        payload=wiki_in,
        grants=wiki_in.grants,
    )
    if wiki_in.tag_ids:
        await tags_service.set_entity_tags(
            session,
            tags_service.TOOL_TAG_LINKS[Tool.wiki],
            guild_id=guild_context.guild_id,
            entity_id=wiki.id,
            tag_ids=wiki_in.tag_ids,
        )
    await attachments_service.claim_uploads(session, wiki)
    await metadata_service.write_on_create(session, wiki, wiki_in.properties)
    await folders_service.write_on_create(session, wiki, wiki_in.folder_id)
    await session.commit()
    return await read_after_write(session, wiki.id, current_user, guild_context)


@router.patch(
    "/{wiki_id}",
    response_model=WikiRead,
    responses=refuses(
        {
            400: [WikiMessages.HOME_NOT_IN_WIKI, WikiMessages.TEMPLATE_NOT_IN_WIKI],
            403: [
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [KindMessages.NOT_FOUND],
            422: [
                CommonMessages.RESERVED_SIGIL_IN_NAME,
                PluginMessages.REFERENCE_UNKNOWN,
            ],
            507: [
                AttachmentMessages.POOL_STORAGE_FULL,
                AttachmentMessages.STORAGE_QUOTA_EXCEEDED,
            ],
        }
    ),
)
async def update_wiki(
    wiki_id: int,
    wiki_in: WikiUpdate,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: WikisWrite,
) -> WikiRead:
    """Change a wiki. A field left out stays as it is. Requires write access."""
    wiki = await resource_access.load_authorized(
        session, Tool.wiki, wiki_id, current_user, guild_context, access="write"
    )
    await wikis_service.update_wiki(
        session, wiki, wiki_in, user=current_user, context=guild_context
    )
    await session.commit()
    return await read_after_write(session, wiki.id, current_user, guild_context)


async def read_after_write(
    session: RLSSessionDep,
    wiki_id: int,
    user: User | None,
    guild_context: ActorContext,
) -> WikiRead:
    """The wiki a write answers with: re-read after the commit, serialized.

    Registered in ``tool_lists.TOOL_LISTS`` so the shared sharing route
    (``tool_grants.py``) answers in this tool's own shape.
    """
    hydrated = await wikis_service.get_wiki_hydrated(
        session, wiki_id, populate_existing=True
    )
    if hydrated is None:
        raise Tool.wiki.not_found()
    return serialize_tool(
        WikiRead, hydrated, user_id=guild_context.user_id, context=guild_context
    )


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------


@router.get(
    "/{wiki_id}/pages",
    response_model=WikiPageTree,
    responses=refuses(
        {
            403: [KindMessages.NO_ACCESS, KindMessages.TOOL_NOT_ENABLED],
            404: [KindMessages.NOT_FOUND],
        }
    ),
)
async def list_wiki_pages(
    wiki_id: int,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: WikisRead,
) -> WikiPageTree:
    """Every page of a wiki, in reading order, the pages of other wikis that are part
    of this one among them.

    The whole list in one response: the navigation draws all of it, and these
    rows carry no bodies.
    """
    wiki = await resource_access.load_authorized(
        session, Tool.wiki, wiki_id, current_user, guild_context
    )
    rows = await wikis_service.load_list(session, wiki)
    pages = [row for row, _ in rows if isinstance(row, WikiPage)]
    await tags_service.annotate_tags(session, pages)
    await metadata_service.annotate_properties(session, pages)
    # The position a borrowed row is SERVED with is its place in the list as
    # drawn: what the wiki keeps of it is not what a client counts with.
    known = {page.id for page in pages if page.wiki_id == wiki.id}

    def placed(row: Any, spot: int) -> dict[str, int | None]:
        if wikis_service.is_own_page(wiki, row):
            return {}
        parent = wikis_service.visible_parent(wiki, row, known)
        return {"parent_page_id": parent, "position": spot}

    items = [
        serialize_wiki_page_summary(
            row, context=guild_context, heading_nodes=nodes, **placed(row, spot)
        )
        if isinstance(row, WikiPage)
        else serialize_file_as_page(
            row,
            wiki_id=wiki.id,
            heading_nodes=nodes,
            context=guild_context,
            **placed(row, spot),
        )
        for spot, (row, nodes) in enumerate(rows)
    ]
    return WikiPageTree(items=items)


@router.put(
    "/{wiki_id}/files/{file_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=refuses(
        {
            403: [
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [KindMessages.NOT_FOUND],
        }
    ),
)
async def add_file_to_wiki(
    wiki_id: int,
    file_id: int,
    session: RLSSessionDep,
    current_user: CurrentUserDep,
    guild_context: GuildContextDep,
) -> None:
    """Put an existing file in this wiki.

    Two gates, because two things are involved: write on the wiki, because the
    wiki is what gains a page, and read on the file, because you cannot put
    something in front of people that you cannot see yourself.

    The file is not moved or copied. It joins by an edge — ``file
    part_of wiki`` — so it keeps its address, its sharing and its history, and
    goes on belonging to whatever else it already belonged to.
    """
    wiki = await resource_access.load_authorized(
        session, Tool.wiki, wiki_id, current_user, guild_context, access="write"
    )
    file = await resource_access.load_authorized(
        session, Tool.file, file_id, current_user, guild_context
    )

    await relationships_service.create(
        session,
        source=relationships_service.Endpoint(SearchEntityType.file, file.id),
        relationship_type=RelationshipType.part_of,
        target=relationships_service.Endpoint(SearchEntityType.wiki, wiki.id),
    )
    await session.commit()


@router.post(
    "/{wiki_id}/files/{file_id}/move",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=refuses(
        {
            403: [
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [KindMessages.NOT_FOUND],
        }
    ),
)
async def move_wiki_file(
    wiki_id: int,
    file_id: int,
    move: WikiPageMove,
    session: RLSSessionDep,
    current_user: CurrentUserDep,
    guild_context: GuildContextDep,
) -> None:
    """File a borrowed file under a page of this wiki, or at its top, and
    put it in order there.

    Where it sits is recorded on the wiki, not on the file: the same
    file can sit somewhere else entirely in another wiki.

    Write on the wiki is the whole gate, and read on the file is implied by
    it already being in a wiki this person may write: where it sits is a
    decision about the wiki, not a change to the file — which is why the
    file itself is never written.
    """
    wiki = await resource_access.load_authorized(
        session, Tool.wiki, wiki_id, current_user, guild_context, access="write"
    )
    files = await wikis_service.linked_files(session, wiki.id)
    file = next((d for d in files if d.id == file_id), None)
    if file is None:
        raise KINDS["wiki_page"].not_found()

    if move.parent_page_id is not None and (
        await wikis_service.get_page(session, move.parent_page_id, wiki_id=wiki.id)
        is None
    ):
        raise KINDS["wiki_page"].not_found()
    await wikis_service.place_in_list(
        session, wiki, file, move.position, move.parent_page_id
    )
    await session.commit()


@router.delete(
    "/{wiki_id}/files/{file_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=refuses(
        {
            403: [
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [KindMessages.NOT_FOUND],
        }
    ),
)
async def remove_file_from_wiki(
    wiki_id: int,
    file_id: int,
    session: RLSSessionDep,
    current_user: CurrentUserDep,
    guild_context: GuildContextDep,
) -> None:
    """Take a file back out of this wiki.

    The wiki loses a page; the file loses nothing. Write on the wiki is the
    only gate — this is a decision about what the wiki contains.
    """
    wiki = await resource_access.load_authorized(
        session, Tool.wiki, wiki_id, current_user, guild_context, access="write"
    )
    edge = await relationships_service.find(
        session,
        source=relationships_service.Endpoint(SearchEntityType.file, file_id),
        relationship_type=RelationshipType.part_of,
        target=relationships_service.Endpoint(SearchEntityType.wiki, wiki.id),
    )
    if edge is not None:
        await relationships_service.remove(session, edge, removed_by=current_user.id)
        wikis_service.forget_file_placement(wiki, file_id)
        session.add(wiki)
        await session.commit()


@router.post(
    "/{wiki_id}/pages",
    response_model=WikiPageRead,
    status_code=status.HTTP_201_CREATED,
    responses=refuses(
        {
            400: [
                PropertyMessages.INVALID_VALUE_FOR_TYPE,
                PropertyMessages.OPTION_NOT_IN_DEFINITION,
                TagMessages.INVALID_TAG_IDS,
            ],
            403: [
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
                PropertyMessages.SIGNER_ONLY,
            ],
            404: [KindMessages.NOT_FOUND, PropertyMessages.DEFINITION_NOT_FOUND],
            422: [
                CommonMessages.PERSON_CANNOT_READ,
                CommonMessages.RESERVED_SIGIL_IN_NAME,
                PluginMessages.REFERENCE_UNKNOWN,
            ],
            507: [
                AttachmentMessages.POOL_STORAGE_FULL,
                AttachmentMessages.STORAGE_QUOTA_EXCEEDED,
            ],
        }
    ),
)
@max_document_body
async def create_wiki_page(
    wiki_id: int,
    page_in: WikiPageCreate,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: WikisWrite,
) -> WikiPageRead:
    """Add a page. Write access on the wiki is the whole gate — a page is the
    wiki's content.

    It arrives as a draft unless the request says otherwise: for as long as it
    takes to write one, a new page is empty and unnamed, and the people who
    only read this wiki have no use for that.
    """
    wiki = await resource_access.load_authorized(
        session, Tool.wiki, wiki_id, current_user, guild_context, access="write"
    )
    title = (page_in.title or "").strip()

    if page_in.parent_page_id is not None:
        parent = await wikis_service.get_page(
            session, page_in.parent_page_id, wiki_id=wiki.id
        )
        if parent is None:
            raise KINDS["wiki_page"].not_found()

    # A new page starts as a copy of the wiki's template, where it has one and
    # the request did not bring a body of its own. That is what keeps two
    # hundred character pages the same shape without anybody policing it.
    content = page_in.content
    if content is None and wiki.template_page_id is not None:
        template = await wikis_service.get_page(
            session, wiki.template_page_id, wiki_id=wiki.id
        )
        if template is not None:
            content = deepcopy(template.content or {})

    page = WikiPage(
        wiki_id=wiki.id,
        parent_page_id=page_in.parent_page_id,
        position=await wikis_service.next_position(
            session, wiki, page_in.parent_page_id
        ),
        is_draft=page_in.is_draft,
        title=title,
        slug=await wikis_service.unique_page_slug(session, wiki.id, title),
        content=content or {},
    )
    session.add(page)
    await session.flush()

    if page_in.tag_ids:
        await tags_service.set_entity_tags(
            session,
            tags_service.TAG_LINKS["wiki_page"],
            guild_id=guild_context.guild_id,
            entity_id=page.id,
            tag_ids=page_in.tag_ids,
        )

    # What the body names becomes `references` edges, the same way a file's
    # does — which is what makes the backlinks below say anything.
    await content_references.sync_for_entity(
        session,
        relationships_service.Endpoint(SearchEntityType.wiki_page, page.id),
        body=page.content,
        author_id=guild_context.user_id,
    )
    await attachments_service.claim_uploads(session, page)
    await metadata_service.write_on_create(session, page, page_in.properties)
    await session.commit()
    hydrated = await resource_access.reload_child(session, WikiPage, page.id)
    return await _serialized_page(session, hydrated, guild_context)


@pages_router.get(
    "/wiki-pages/{page_id}",
    response_model=WikiPageRead,
    responses=refuses(
        {403: [KindMessages.TOOL_NOT_ENABLED], 404: [KindMessages.NOT_FOUND]}
    ),
)
async def read_wiki_page(
    page_id: int,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: WikisRead,
) -> WikiPageRead:
    """One page by its own id, which is all a link to it, a mention or a
    stored notification names."""
    page = await resource_access.load_child(session, WikiPage, page_id)
    return await _serialized_page(session, page, guild_context)


@pages_router.post(
    "/wiki-pages/{page_id}/ai/summary",
    response_class=ai_generation.AIStreamResponse,
    dependencies=[AIRequestDep],
    responses={
        200: {"model": AIStreamEvent},
        **refuses(
            {
                400: [*AI_SETUP_CODES, AIMessages.DOCUMENT_EMPTY],
                402: [AIMessages.NO_CREDITS],
                403: [KindMessages.TOOL_NOT_ENABLED],
                404: [KindMessages.NOT_FOUND],
                429: [AIMessages.BUSY],
                502: AI_PROVIDER_CODES,
            }
        ),
    },
)
async def summarize_wiki_page(
    page_id: int,
    session: RLSSessionDep,
    current_user: CurrentUserDep,
    guild_context: GuildContextDep,
    fresh: ai_generation.FreshDep,
) -> ai_generation.AIStreamResponse:
    """A summary of a page, streamed as it is written. Requires read access
    to the page."""
    page = await resource_access.load_child(session, WikiPage, page_id)
    content = await current_content(
        guild_context.guild_id, SearchEntityType.wiki_page.value, page.id, page.content
    )
    return ai_generation.AIStreamResponse(
        await ai_generation.summarize(
            session,
            current_user,
            guild_context.guild_id,
            title=page.title,
            content=content,
            target_type="wiki_page",
            target_id=page.id,
            initiative_id=page.wiki.initiative_id,
            fresh=fresh,
        )
    )


@pages_router.post(
    "/wiki-pages/{page_id}/duplicate",
    response_model=WikiPageRead,
    status_code=status.HTTP_201_CREATED,
    responses=refuses(
        {
            403: [KindMessages.TOOL_NOT_ENABLED, KindMessages.WRITE_ACCESS_REQUIRED],
            404: [KindMessages.NOT_FOUND],
            507: [
                AttachmentMessages.POOL_STORAGE_FULL,
                AttachmentMessages.STORAGE_QUOTA_EXCEEDED,
            ],
        }
    ),
)
async def duplicate_wiki_page(
    page_id: int,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: WikisWrite,
) -> WikiPageRead:
    """Copy the page, without the pages under it, to the end of where it is
    filed, as "<title> (Copy)", with its tags, links and properties."""
    page = await resource_access.load_child(session, WikiPage, page_id, access="write")
    wiki = page.wiki
    copy = await tool_copy.duplicate_child(
        session,
        page,
        parent_page_id=page.parent_page_id,
        position=await wikis_service.next_position(session, wiki, page.parent_page_id),
        slug=await wikis_service.unique_page_slug(
            session, wiki.id, tool_copy.copied_name(page)
        ),
    )
    await session.commit()
    hydrated = await resource_access.reload_child(session, WikiPage, copy.id)
    return await _serialized_page(session, hydrated, guild_context)


@pages_router.patch(
    "/wiki-pages/{page_id}",
    response_model=WikiPageRead,
    responses=refuses(
        {
            400: [
                PropertyMessages.INVALID_VALUE_FOR_TYPE,
                PropertyMessages.OPTION_NOT_IN_DEFINITION,
                TagMessages.INVALID_TAG_IDS,
            ],
            403: [
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
                PropertyMessages.SIGNER_ONLY,
            ],
            404: [KindMessages.NOT_FOUND, PropertyMessages.DEFINITION_NOT_FOUND],
            409: [
                CommonMessages.CONTENT_CHANGED,
                CommonMessages.LIVE_SESSION_OWNS_CONTENT,
            ],
            422: [
                CommonMessages.PERSON_CANNOT_READ,
                CommonMessages.RESERVED_SIGIL_IN_NAME,
                PluginMessages.REFERENCE_UNKNOWN,
            ],
            507: [
                AttachmentMessages.POOL_STORAGE_FULL,
                AttachmentMessages.STORAGE_QUOTA_EXCEEDED,
            ],
        }
    ),
)
@max_document_body
async def update_wiki_page(
    page_id: int,
    page_in: WikiPageUpdate,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: WikisWrite,
) -> WikiPageRead:
    """Change a wiki page. A field left out stays as it is. Requires write access
    to the wiki."""
    page = await resource_access.load_child(session, WikiPage, page_id, access="write")
    await wikis_service.update_page(
        session, page, page_in, user=current_user, context=guild_context
    )
    await session.commit()
    await post_commit.settle(session)
    hydrated = await resource_access.reload_child(session, WikiPage, page.id)
    return await _serialized_page(session, hydrated, guild_context)


@pages_router.post(
    "/wiki-pages/{page_id}/move",
    response_model=WikiPageRead,
    responses=refuses(
        {
            400: [WikiMessages.PAGE_PARENT_DESCENDANT, WikiMessages.PAGE_PARENT_ITSELF],
            403: [
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [KindMessages.NOT_FOUND],
        }
    ),
)
async def move_wiki_page(
    page_id: int,
    move: WikiPageMove,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: WikisWrite,
) -> WikiPageRead:
    """File a page and place it there in one request — what a drag is.

    Only the page's new neighbours are renumbered: a position means something
    among the pages filed together and nothing across the wiki.

    With ``wiki_id``, where it sits in another wiki it is part of, which takes
    write access to that wiki and changes nothing in its own.
    """
    page = await resource_access.load_child(session, WikiPage, page_id)
    wiki = await resource_access.load_authorized(
        session,
        Tool.wiki,
        move.wiki_id or page.wiki_id,
        current_user,
        guild_context,
        access="write",
    )
    await wikis_service.validate_reparent(session, wiki, page, move.parent_page_id)
    await wikis_service.place_in_list(
        session, wiki, page, move.position, move.parent_page_id
    )
    await session.commit()
    hydrated = await resource_access.reload_child(session, WikiPage, page.id)
    return await _serialized_page(session, hydrated, guild_context)


@pages_router.delete(
    "/wiki-pages/{page_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=refuses(
        {
            403: [KindMessages.TOOL_NOT_ENABLED, KindMessages.WRITE_ACCESS_REQUIRED],
            404: [KindMessages.NOT_FOUND],
        }
    ),
)
async def delete_wiki_page(
    page_id: int,
    session: RLSSessionDep,
    current_user: CurrentUserDep,
    guild_context: GuildContextDep,
) -> None:
    """Send a page to the trash. Its children go with it — a section is put
    away whole."""
    page = await resource_access.load_child(session, WikiPage, page_id, access="write")
    # Sub-pages go with it through CASCADE_CHILDREN, the same way a comment
    # thread follows its root.
    await soft_delete_service.trash(
        session,
        page,
        deleted_by_user_id=guild_context.user_id,
    )
    await session.commit()
