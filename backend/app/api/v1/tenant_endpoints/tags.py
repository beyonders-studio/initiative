from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import Table, Text, cast, func, literal, or_, union_all
from sqlalchemy import update as sa_update
from sqlalchemy.orm import selectinload, undefer
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api import resource_access
from app.api.actor_route import ActorRoute
from app.api.deps import (
    ActorContext,
    ActorSessionDep,
    ActorUserDep,
    GuildContextDep,
    IncludeDeletedDep,
    RLSSessionDep,
    get_current_active_user,
    plugin_scope,
)
from app.api.refusals import (
    refuses,
)
from app.api.v1.tenant_endpoints.tool_lists import TOOL_LISTS, view_conditions
from app.core.messages import (
    CommonMessages,
    FolderMessages,
    GuildMessages,
    InitiativeMessages,
    KindMessages,
    PluginMessages,
    PropertyMessages,
    QueryMessages,
    TagMessages,
    ToolLayoutMessages,
)
from app.core.plugin_scopes import tool_resource
from app.core.tool_set import ToolSet
from app.core.tools import KINDS, TAG_TARGETS, Tool
from app.db import post_commit
from app.db.guild_standing import GuildContext, InstallContext, by_a_person
from app.db.initiative_rls import governing_path
from app.db.query import build_paginated_response, ids_in, paginated_query
from app.db.session import routed_tools
from app.db.tool_rows import joined_up, locate
from app.models.platform.user import User
from app.models.tenant._mixins import ArchiveMixin
from app.models.tenant.initiative import Initiative
from app.models.tenant.property import CHOICE_TYPES
from app.models.tenant.tag import Tag, TagUse
from app.schemas.kinds import require_kind
from app.schemas.query import ItemList
from app.schemas.tenant.tag import (
    TagBulkEditRequest,
    TagBulkEditResponse,
    TagCreate,
    TagEntityCountsResponse,
    TaggedEntitiesResponse,
    TaggedEntity,
    TagMerge,
    TagMovePreview,
    TagRead,
    TagSetRequest,
    TagSummary,
    TagUpdate,
    serialize_tag,
)
from app.services.content_sockets import sockets
from app.services.tenant import calendar_event_changes, required_fields
from app.services.tenant import search as search_service
from app.services.tenant import tags as tags_service
from app.services.tenant.archive import archive_filter_clause
from app.services.tenant.initiative_tools import tool_on_sql
from app.services.tenant.lifecycle_tree import set_columns
from app.services.tenant.soft_delete import trash

# A tag is the community's or one initiative's. A member of its place creates
# one there; only whoever sets the place up reshapes, moves, merges or trashes it: a
# community admin, and for an initiative's, its managers too. Anyone else may
# add options while picking a value. The database holds them to it
# (``guild_ddl._TAGS_SECTION``); the routes ask first, to say why.
router = APIRouter(route_class=ActorRoute)
#: The routes an installed plug-in may call, under the tags scopes.
TagsRead = Annotated[ActorContext, Depends(plugin_scope("tags:read"))]
TagsWrite = Annotated[ActorContext, Depends(plugin_scope("tags:write"))]


def _governing(
    spec: tags_service.TagLinkSpec,
) -> tuple[Tool, tuple[tuple[str, str], ...]]:
    """The tool whose sharing governs a taggable kind, and the join chain from
    the kind's table to it — ``()`` where the row is the tool itself. Read from
    the registry the kind's RLS policy is rendered from."""
    governed = governing_path(str(spec.entity.__tablename__))
    if governed is None:  # pragma: no cover - every tag target has a tool
        raise RuntimeError(f"no single tool governs {spec.entity.__tablename__!r}")
    return governed


def _require_install_tagging_scopes(actor: ActorContext, target: str) -> None:
    """Raise 403 unless an installed plug-in's standing also holds the write
    scope of the tool that governs the tagged thing, as setting a value
    there takes. A person passes."""
    if not isinstance(actor, InstallContext):
        return
    if not actor.holds(f"{tool_resource(KINDS[target].tool).value}:write"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=PluginMessages.SCOPE_REQUIRED,
        )


def _sets_up(context: ActorContext, initiative_id: int | None) -> bool:
    """Whether the caller sets up the tags of ``initiative_id``, or the
    community's for none."""
    return context.is_admin or initiative_id in context.manager_initiatives


def _require_sets_up(context: ActorContext, initiative_id: int | None) -> None:
    """Raise 403 unless the caller sets up the tags of ``initiative_id``, or
    the community's for none."""
    if _sets_up(context, initiative_id):
        return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail=GuildMessages.COMMUNITY_ADMIN_REQUIRED
        if initiative_id is None
        else InitiativeMessages.MANAGER_REQUIRED,
    )


async def _authorize(
    session: AsyncSession,
    target: str,
    target_ids: list[int],
    current_user: User,
    guild_context: ActorContext,
) -> None:
    """Raise unless the caller may change every one of ``target_ids``, of
    kind ``target``: as it answers for itself, or as the tool it sits in does.
    A sub-resource's tool rows are marked changed."""
    tools = routed_tools(session)
    spec = tags_service.tag_links(tools)[target]
    if locate(tools, target) is not None or KINDS[target].standalone:
        # Answers for itself, by its own rule, or to its tool's sharing.
        for entity_id in target_ids:
            await resource_access.load_kind(
                session, target, entity_id, current_user, guild_context, access="write"
            )
        return
    tool, chain = _governing(spec)
    parent_ids = target_ids
    if chain:
        ((parent_fk, _parent_table),) = chain
        rows = (
            await session.exec(
                select(spec.entity.id, getattr(spec.entity, parent_fk)).where(
                    ids_in(spec.entity.id, target_ids)
                )
            )
        ).all()
        if len(rows) != len(target_ids):
            raise KINDS[target].not_found()
        parent_ids = list(dict.fromkeys(parent_id for _, parent_id in rows))
    # One load for every governing row, with what the decision reads: the
    # actions the database answered and the initiative's switches.
    parent = tags_service.TOOL_TAG_LINKS[tool].entity
    loaded = {
        row.id: row
        for row in (
            await session.exec(
                select(parent)
                .where(ids_in(parent.id, parent_ids))
                .options(selectinload(parent.initiative), undefer(parent.actions))
            )
        ).all()
    }
    for parent_id in parent_ids:
        row = loaded.get(parent_id)
        if row is None:
            # Out of sight: the single loader names the refusal — 404, or 403
            # to a reader in the initiative whom sharing refused.
            await resource_access.load_authorized(
                session,
                tool,
                parent_id,
                current_user,
                guild_context,
                access="write",
            )
        else:
            resource_access.authorize(
                tool, row, current_user, context=guild_context, access="write"
            )
    if chain:
        await session.exec(
            sa_update(parent)
            .where(ids_in(parent.id, parent_ids))
            .values(updated_at=datetime.now(UTC))
        )


@router.get("", response_model=ItemList[TagRead])
async def list_tags(
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: TagsRead,
    initiative_id: Annotated[
        int | None,
        Query(description="Only the tags that reach things in this initiative"),
    ] = None,
) -> ItemList[TagRead]:
    """The tags the caller sees: the community's and each initiative's, or
    with ``initiative_id`` those that reach things there, the community's and
    its own. Each says how many things carry it, which the ledger every
    reader reads keeps (``tag_uses``)."""
    stmt = (
        select(Tag, func.coalesce(TagUse.uses, 0))
        .outerjoin(TagUse, col(TagUse.tag_id) == Tag.id)
        .order_by(Tag.name.asc())
    )
    if initiative_id is not None:
        stmt = stmt.where(
            or_(Tag.initiative_id.is_(None), Tag.initiative_id == initiative_id)
        )
    result = await session.exec(stmt)
    return ItemList(
        items=[
            serialize_tag(tag, guild_id=guild_context.guild_id, uses=uses)
            for tag, uses in result.all()
        ]
    )


@router.post(
    "",
    response_model=TagRead,
    status_code=status.HTTP_201_CREATED,
    responses=refuses(
        {
            409: [TagMessages.NAME_ALREADY_EXISTS],
            422: [CommonMessages.RESERVED_SIGIL_IN_NAME],
        }
    ),
)
async def create_tag(
    tag_in: TagCreate,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: TagsWrite,
) -> TagRead:
    """Create a tag of the community, or of ``initiative_id``, which a member
    of it may. Its name is its place's alone: one already taken there is
    refused, whatever its case."""
    tag = Tag(
        **tag_in.model_dump(exclude={"options", "currency", "counter"}),
        options=[option.model_dump() for option in tag_in.options or ()],
        currency=tag_in.currency.value if tag_in.currency else None,
        counter=tag_in.counter.model_dump(mode="json") if tag_in.counter else None,
    )
    session.add(tag)
    await tags_service.flush_named(session)
    await session.commit()
    await session.refresh(tag)
    return serialize_tag(tag, guild_id=guild_context.guild_id)


#: What writing tags and their values on things refuses with.
_VALUES_REFUSED = refuses(
    {
        400: [
            PropertyMessages.INVALID_VALUE_FOR_TYPE,
            PropertyMessages.OPTION_NOT_IN_DEFINITION,
            TagMessages.INVALID_TAG_IDS,
            ToolLayoutMessages.REQUIRED_FIELDS_MISSING,
        ],
        403: [
            KindMessages.CREATE_PERMISSION_REQUIRED,
            KindMessages.NO_ACCESS,
            KindMessages.TOOL_NOT_ENABLED,
            KindMessages.WRITE_ACCESS_REQUIRED,
            PluginMessages.SCOPE_REQUIRED,
            PropertyMessages.SIGNER_ONLY,
        ],
        404: [InitiativeMessages.NOT_FOUND, KindMessages.NOT_FOUND],
        422: [CommonMessages.PERSON_CANNOT_READ],
    }
)


@router.post("/bulk", response_model=TagBulkEditResponse, responses=_VALUES_REFUSED)
async def bulk_edit_tags(
    payload: TagBulkEditRequest,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: TagsWrite,
) -> TagBulkEditResponse:
    """Put tags on and take tags off many things of one kind.

    Each needs write access to the tool it is or sits in. Nothing changes unless every
    one of them allows it, and a person may not empty a tag one's page requires.
    """
    tools = routed_tools(session)
    target = require_kind(tools, payload.target_type, TAG_TARGETS)
    _require_install_tagging_scopes(guild_context, target)
    target_ids = list(dict.fromkeys(payload.target_ids))
    await _authorize(session, target, target_ids, current_user, guild_context)
    spec = tags_service.tag_links(tools)[target]
    required = [
        await required_fields.required_of(
            session,
            guild_context,
            await tags_service.tagged_row(session, spec, entity_id),
        )
        for entity_id in (target_ids if by_a_person(guild_context) else ())
    ]
    await tags_service.bulk_edit_tags(
        session,
        spec,
        entity_ids=target_ids,
        add=payload.add_tags,
        remove_tag_ids=list(dict.fromkeys(payload.remove_tag_ids)),
        options=payload.options,
        steps=payload.steps,
    )
    if target == "calendar_event":
        await calendar_event_changes.written(session, target_ids, "tags")
    for before in required:
        await required_fields.refuse_emptied(session, before)
    await session.commit()

    return TagBulkEditResponse(updated_count=len(target_ids))


@router.put(
    "/values/{target}/{entity_id}",
    response_model=ItemList[TagSummary],
    responses=_VALUES_REFUSED,
)
async def set_tags(
    target: str,
    entity_id: int,
    tags_in: TagSetRequest,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: TagsWrite,
) -> ItemList[TagSummary]:
    """Give one thing of any kind exactly these tags, each with its value,
    and answer them. Takes what changing the thing takes; a person may not
    empty a tag its page requires."""
    tools = routed_tools(session)
    target = require_kind(tools, target, TAG_TARGETS)
    _require_install_tagging_scopes(guild_context, target)
    await _authorize(session, target, [entity_id], current_user, guild_context)
    spec = tags_service.tag_links(tools)[target]
    row = await tags_service.tagged_row(session, spec, entity_id)
    required = await required_fields.required_of(session, guild_context, row)
    await tags_service.set_entity_tags(
        session,
        spec,
        guild_id=guild_context.guild_id,
        entity_id=entity_id,
        tags=tags_in.tags,
        row=row,
    )
    if target == "calendar_event":
        await calendar_event_changes.written(session, [entity_id], "tags")
    if "updated_at" in spec.table.c:
        await set_columns(
            session, spec.table, [entity_id], {"updated_at": datetime.now(UTC)}
        )
    await required_fields.refuse_emptied(session, required)
    await session.commit()
    if target in tools.by_kind:
        sockets.signal(
            guild_context.guild_id, tools.by_kind[target], entity_id, "updated"
        )
    found = await tags_service.tags_for(session, spec, [entity_id])
    return ItemList(items=found[entity_id])


@router.get(
    "/{tag_id}",
    response_model=TagRead,
    responses=refuses({404: [KindMessages.NOT_FOUND]}),
)
async def get_tag(
    tag_id: int,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
    include_deleted: IncludeDeletedDep = False,
) -> TagRead:
    """Get a specific tag by ID."""
    tag = await tags_service.get_tag(session, tag_id)
    return serialize_tag(tag, guild_id=guild_context.guild_id)


@router.patch(
    "/{tag_id}",
    response_model=TagRead,
    responses=refuses(
        {
            403: [
                GuildMessages.COMMUNITY_ADMIN_REQUIRED,
                InitiativeMessages.MANAGER_REQUIRED,
            ],
            404: [KindMessages.NOT_FOUND],
            409: [TagMessages.NAME_ALREADY_EXISTS],
            422: [CommonMessages.RESERVED_SIGIL_IN_NAME],
        }
    ),
)
async def update_tag(
    tag_id: int,
    tag_in: TagUpdate,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
) -> TagRead:
    """Change a tag: its name, color, place, position and what its type
    takes, which whoever sets up its place may, and at both ends of a move.
    Anyone else who sees it may add options to a select or multi-select and
    nothing else; the ones sent that are new join the list as it stands. Its
    type never changes."""
    tag = await tags_service.get_tag(session, tag_id)
    if (
        not _sets_up(guild_context, tag.initiative_id)
        and tag_in.model_fields_set == {"options"}
        and tag.type in CHOICE_TYPES
    ):
        # Locked and read again, so two people adding at once both land.
        await session.refresh(tag, with_for_update=True)
        have = {option.get("value") for option in tag.options or ()}
        tag.options = [
            *(tag.options or ()),
            *(o.model_dump() for o in tag_in.options or () if o.value not in have),
        ]
        tag.updated_at = datetime.now(UTC)
        session.add(tag)
    else:
        _require_sets_up(guild_context, tag.initiative_id)
        _require_sets_up(guild_context, tags_service.place_of(tag, tag_in))
        await tags_service.update_tag(session, tag, tag_in)
    await session.commit()
    await session.refresh(tag)
    return serialize_tag(tag, guild_id=guild_context.guild_id)


@router.get(
    "/{tag_id}/move-preview",
    response_model=TagMovePreview,
    responses=refuses(
        {
            403: [
                GuildMessages.COMMUNITY_ADMIN_REQUIRED,
                InitiativeMessages.MANAGER_REQUIRED,
            ],
            404: [KindMessages.NOT_FOUND],
        }
    ),
)
async def preview_tag_move(
    tag_id: int,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
    initiative_id: Annotated[int, Query(description="The initiative to move it to")],
) -> TagMovePreview:
    """How many things moving the tag to ``initiative_id`` takes it off,
    being outside it. Asked as the move is, so only whoever may make it is
    told; moving to the community takes it off nothing."""
    tag = await tags_service.get_tag(session, tag_id)
    _require_sets_up(guild_context, tag.initiative_id)
    _require_sets_up(guild_context, initiative_id)
    return TagMovePreview(
        leaving=await tags_service.leaving_count(session, tag, initiative_id)
    )


@router.post(
    "/{tag_id}/merge",
    response_model=TagRead,
    responses=refuses(
        {
            400: [TagMessages.MERGE_INTO_ITSELF, TagMessages.MERGE_TYPES_DIFFER],
            403: [
                GuildMessages.COMMUNITY_ADMIN_REQUIRED,
                InitiativeMessages.MANAGER_REQUIRED,
                TagMessages.MERGE_VALUE_NOT_EDITABLE,
            ],
            404: [KindMessages.NOT_FOUND],
        }
    ),
)
async def merge_tag(
    tag_id: int,
    merge_in: TagMerge,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
) -> TagRead:
    """Merge a tag into another, which whoever sets up both their places may:
    the other takes its options, its values on what it reaches and every
    saved filter and layout naming it, and it goes to the trash. What it
    would come off is what moving it to the other's place would take it off
    (``/move-preview``). The other tag is answered."""
    source = await tags_service.get_tag(session, tag_id)
    target = await tags_service.get_tag(session, merge_in.tag_id)
    _require_sets_up(guild_context, source.initiative_id)
    _require_sets_up(guild_context, target.initiative_id)
    await tags_service.merge(session, source, target)
    await trash(session, source, deleted_by_user_id=current_user.id)
    await session.commit()
    await post_commit.settle(session)
    await session.refresh(target)
    return serialize_tag(target, guild_id=guild_context.guild_id)


@router.delete(
    "/{tag_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=refuses(
        {
            403: [
                GuildMessages.COMMUNITY_ADMIN_REQUIRED,
                InitiativeMessages.MANAGER_REQUIRED,
            ],
            404: [KindMessages.NOT_FOUND],
        }
    ),
)
async def delete_tag(
    tag_id: int,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
) -> None:
    """Put a tag in the community's trash, which whoever sets up its place
    may. Its values stay in place, hidden while it is there, and go when it
    is purged."""
    tag = await tags_service.get_tag(session, tag_id)
    _require_sets_up(guild_context, tag.initiative_id)
    await trash(
        session,
        tag,
        deleted_by_user_id=current_user.id,
    )
    await session.commit()


def _live_up(table: Table, hops: tuple[tuple[str, str], ...], tools: ToolSet) -> list:
    """The rows of ``table`` neither archived nor in the trash, in a tool's
    row up ``hops`` that is neither either."""
    conditions = [table.c.deleted_at.is_(None), table.c.archived_at.is_(None)]
    if hops:
        (column, parent), *rest = hops
        up = tools.tables[parent]
        conditions.append(
            table.c[column].in_(
                select(up.c.id).where(*_live_up(up, tuple(rest), tools))
            )
        )
    return conditions


async def _tagged_conditions(
    kind: str,
    tag_id: int,
    session: AsyncSession,
    current_user: User,
    guild_context: GuildContext,
    choice: str | None,
) -> list:
    """The WHERE for the things of one kind carrying ``tag_id``, or with
    ``choice`` a value holding that option, as the tag's page lists them.

    A tool's row is narrowed exactly as the tool's own community-wide list
    narrows its ``active`` view, so a tab's count and the table under it agree.
    A sub-resource is shared as part of its tool, so it is listed only when its
    parent passes that same list, and leaves out its own archive where it has
    one. A tool plug-in's row is listed where its policies let the reader
    read it, and neither it nor its tool's row is archived or in the trash.
    """
    spec = tags_service.tag_links(guild_context.tools)[kind]
    carrying = spec.table.c.id.in_(
        tags_service.tagged_entity_ids(spec, [tag_id], choice)
    )
    located = locate(guild_context.tools, kind)
    if located is not None:
        return [carrying, *_live_up(located.table, located.hops, guild_context.tools)]
    model = spec.entity
    if KINDS[kind].standalone:
        # No tool row to pass a list: the reader's policies on the row decide
        # whether it is listed, beside its tool's switch.
        tool = KINDS[kind].tool
        return [
            carrying,
            archive_filter_clause(model, None),
            model.initiative_id.in_(select(Initiative.id).where(tool_on_sql(tool))),
        ]
    tool, chain = _governing(spec)
    tool_list = TOOL_LISTS[tool]
    if not chain:
        return [
            carrying,
            *await view_conditions(
                tool_list,
                session,
                current_user,
                guild_context,
                **tool_list.views["active"],
            ),
        ]
    parents = select(tool_list.model.id).where(
        *await view_conditions(
            tool_list,
            session,
            current_user,
            guild_context,
            **tool_list.views["active"],
        )
    )
    conditions = [carrying, getattr(model, chain[0][0]).in_(parents)]
    if issubclass(model, ArchiveMixin):
        conditions.append(archive_filter_clause(model, None))
    return conditions


@router.get(
    "/{tag_id}/counts",
    response_model=TagEntityCountsResponse,
    responses=refuses(
        {
            400: [QueryMessages.INVALID_CONDITIONS],
            404: [FolderMessages.NOT_FOUND, KindMessages.NOT_FOUND],
            422: [PluginMessages.REFERENCE_UNKNOWN],
        }
    ),
)
async def get_tag_counts(
    tag_id: int,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
    choice: Annotated[
        str | None, Query(description="Only the things whose value holds this option")
    ] = None,
) -> TagEntityCountsResponse:
    """How many things of each taggable kind carry this tag, in one statement.

    A tag reaches across every initiative in the community, so this counts
    what has been shared with the reader — the same rule the community-wide
    tool lists and the ``/me/*`` views follow. A community admin's authority over
    any one initiative is unchanged; it is asked about by opening that
    initiative, not by opening a tag. Each figure is the ``total_count`` of
    the list the tag's page shows for that kind.
    """
    tag = await tags_service.get_tag(session, tag_id)
    selects = [
        select(literal(kind), func.count())
        .select_from(spec.table)
        .where(
            *await _tagged_conditions(
                kind, tag.id, session, current_user, guild_context, choice
            )
        )
        for kind, spec in tags_service.tag_links(guild_context.tools).items()
    ]
    rows = (await session.exec(union_all(*selects))).all()
    return TagEntityCountsResponse(
        counts={kind: count for kind, count in rows if count}
    )


@router.get(
    "/{tag_id}/entities",
    response_model=TaggedEntitiesResponse,
    responses=refuses(
        {
            400: [QueryMessages.INVALID_CONDITIONS],
            404: [FolderMessages.NOT_FOUND, KindMessages.NOT_FOUND],
            422: [PluginMessages.REFERENCE_UNKNOWN],
        }
    ),
)
async def get_tag_entities(
    tag_id: int,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
    kind: Annotated[str, Query(description="The taggable kind to list")],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    choice: Annotated[
        str | None, Query(description="Only the things whose value holds this option")
    ] = None,
) -> TaggedEntitiesResponse:
    """One page of the things of one kind carrying this tag, by name.

    Shared with the reader on the same rule as ``GET /tags/{id}/counts``, whose
    figure for ``kind`` is this list's ``total_count``. Each row names itself
    and the tool it lives in, the way a search hit does, which is everything a
    client needs to address it.
    """
    tools = guild_context.tools
    require_kind(tools, kind, TAG_TARGETS)
    tag = await tags_service.get_tag(session, tag_id)
    spec = tags_service.tag_links(tools)[kind]
    conditions = await _tagged_conditions(
        kind, tag.id, session, current_user, guild_context, choice
    )
    located = locate(tools, kind)
    if located is not None:
        # Named and addressed by its tool's row, as a built-in tool's item is.
        table = located.table
        joined, top = joined_up(table, located.hops, tools)
        tool: str | None = located.tool.kind
        statement = (
            select(
                table.c.id,
                table.c.name,
                top.c.initiative_id,
                top.c.id,
                top.c.name,
                table.c.updated_at,
            )
            .select_from(joined)
            .where(*conditions)
            .order_by(func.lower(table.c.name), table.c.id)
        )
    else:
        model = spec.entity
        # As the trash reads it: a response is called by its id.
        label = cast(getattr(model, model.display_field()), Text).label("title")
        if KINDS[kind].standalone:
            # In no one instance of a tool: it names none.
            tool, chain, parent = None, (), model
            tool_id, parent_label = literal(None), literal("")
        else:
            tool, chain = _governing(spec)
            parent = tags_service.TOOL_TAG_LINKS[tool].entity
            tool_id = getattr(model, chain[0][0]) if chain else model.id
            parent_label = getattr(parent, parent.display_field())
        updated_at = getattr(model, "updated_at", None)
        statement = (
            select(
                model.id,
                label,
                parent.initiative_id,
                tool_id,
                parent_label,
                updated_at if updated_at is not None else literal(None),
            )
            .select_from(model)
            .where(*conditions)
            .order_by(func.lower(label), model.id)
        )
        if chain:
            statement = statement.join(parent, parent.id == tool_id)
    count_statement = select(func.count()).select_from(spec.table).where(*conditions)
    rows, total_count, page = await paginated_query(
        session, statement, count_statement, page, page_size
    )
    items = [
        TaggedEntity(
            entity_type=spec.kind,
            entity_id=entity_id,
            title=title or "",
            initiative_id=initiative_id,
            tool=tool,
            tool_id=parent_id,
            tool_title=parent_title or "",
            updated_at=changed_at,
        )
        for entity_id, title, initiative_id, parent_id, parent_title, changed_at in rows
    ]
    await search_service.in_folders(session, items)
    return TaggedEntitiesResponse(
        **build_paginated_response(items, total_count, page, page_size)
    )
