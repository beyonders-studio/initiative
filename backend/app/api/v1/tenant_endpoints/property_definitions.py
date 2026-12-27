"""CRUD endpoints for a tool's properties, on the items inside it
(``ToolSet.property_items``: a project's on its tasks, a calendar's on its
events, a tool plug-in's on its rows), and a collection's, on its files.

A tool's properties are made, changed and removed by whoever may write the
tool, and an installed plug-in does so with the tool's write scope. A
collection's are by whoever may change the collection
(``resource_access.require_may_change``), and an installed plug-in does so
with the files scope, since a collection is part of Files. A plug-in's own
properties are declared by its manifest, and never made here. What applies to a
whole initiative is a tag (``tags``), which a property can be made."""

from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import selectinload
from sqlmodel import col, delete, func, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api import resource_access
from app.api.actor_route import ActorRoute
from app.api.deps import (
    ActorContext,
    ActorSessionDep,
    ActorUserDep,
    CurrentUser,
    GuildContextDep,
    InstallContext,
    RLSSessionDep,
    plugin_scope_checked,
)
from app.api.refusals import refuses
from app.core.messages import (
    CommonMessages,
    InitiativeMessages,
    KindMessages,
    PluginMessages,
    PropertyMessages,
    TagMessages,
)
from app.core.plugin_scopes import tool_resource
from app.core.tool_set import BUILTIN_TOOLS, ToolSet
from app.core.tools import PROPERTY_OWNERS, Tool, kind_refusal
from app.db import post_commit, reference_targets
from app.db.authorization import standing_arg
from app.db.frozen import row_is_frozen
from app.db.query import ids_in
from app.db.session import routed_tools
from app.models.platform.user import User
from app.models.tenant.collection import Collection
from app.models.tenant.initiative import Initiative
from app.models.tenant.property import CHOICE_TYPES, PropertyDefinition, PropertyType
from app.schemas.query import ItemList
from app.schemas.tenant.property import (
    MAX_BULK_DEFINITIONS,
    PropertyDefinitionBulkDelete,
    PropertyDefinitionCreate,
    PropertyDefinitionGroup,
    PropertyDefinitionGroups,
    PropertyDefinitionPromote,
    PropertyDefinitionRead,
    PropertyDefinitionUpdate,
    PropertyDefinitionUpdateResponse,
    PropertyDeletePreview,
)
from app.schemas.tenant.tag import TagRead, serialize_tag
from app.services.tenant import plugin_tool_rows as rows_service
from app.services.tenant import properties as properties_service
from app.services.tenant import saved_filters
from app.services.tenant.names import ensure_name_free

router = APIRouter(route_class=ActorRoute)


#: An installed plug-in reads definitions with any tool's scope: a value is
#: set with the scope of the tool its item belongs to, and it is chosen from
#: these.
_DEFINITION_READ_SCOPES: tuple[str, ...] = tuple(
    f"{tool_resource(tool).value}:read" for tool in Tool
)
PropertyDefinitionsRead = Annotated[
    ActorContext, Depends(plugin_scope_checked(_DEFINITION_READ_SCOPES, per="tool"))
]
_TAGS_WRITE = "tags:write"


def _write_scope(owner: str, tools: ToolSet) -> str:
    """The scope an installed plug-in writes ``owner``'s properties with: its
    tool's (Files' for a collection)."""
    return f"{tools.tool_of[owner].scope}:write"


#: An installed plug-in writes a tool's properties with the tool's write scope
#: (``projects:write``, a tool plug-in's own), and a collection's with
#: ``files:write``.
PropertyDefinitionsWrite = Annotated[
    ActorContext,
    Depends(
        plugin_scope_checked(
            {_write_scope(owner, BUILTIN_TOOLS) for owner in PROPERTY_OWNERS},
            per="owner's scope",
        )
    ),
]


def _require_scope(guild_context: ActorContext, scope: str) -> None:
    """A 403 for an installed plug-in without ``scope``."""
    if isinstance(guild_context, InstallContext) and not guild_context.holds(scope):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=PluginMessages.SCOPE_REQUIRED,
        )


async def _require_owner_writable(
    session: AsyncSession,
    owner: str,
    owner_id: int,
    user: User,
    guild_context: ActorContext,
    *,
    own: bool = False,
) -> int:
    """Raise unless the request may define the properties of ``owner``
    ``owner_id``, or with ``own`` its own, with the scope that takes; answer
    its initiative. A tool is asked as writing it is (a tool plug-in's as
    editing its row), and a collection as changing it is. Every tool has its
    own; only one whose items carry them gives them properties. A tool that is
    the community's own holds none."""
    tools = routed_tools(session)
    owners = tools.property_owners if own else tools.item_property_owners
    if owner not in owners or (own and owner == "collection"):
        raise kind_refusal(owner, KindMessages.NOT_FOUND, 404)
    _require_scope(guild_context, _write_scope(owner, tools))
    if owner == "collection":
        row: Any = await resource_access.load_child(
            session, Collection, owner_id, access="write"
        )
    elif not tools.tool_of[owner].installed:
        row = await resource_access.load_authorized(
            session, Tool(owner), owner_id, user, guild_context, access="write"
        )
    else:
        located = rows_service.located_kind(tools, owner)
        row = await rows_service.load_authorized(
            session,
            guild_context,
            located,
            tools,
            owner_id,
            action=rows_service.writing(located),
        )
    if row.initiative_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=PropertyMessages.COMMUNITY_TOOL,
        )
    return row.initiative_id


async def _require_removable(
    session: AsyncSession,
    definitions: Sequence[PropertyDefinition],
    user: User,
    guild_context: ActorContext,
) -> None:
    """Raise unless the request may remove every one of ``definitions``, as
    removing each alone asks: its project or collection writable. Each owner
    is asked once."""
    asked: set[tuple[str | None, int | None, bool]] = set()
    for defn in definitions:
        owner = (defn.owner, defn.owner_id, defn.own)
        if owner in asked:
            continue
        asked.add(owner)
        await _require_owner_writable(
            session,
            str(defn.owner),
            int(defn.owner_id or 0),
            user,
            guild_context,
            own=defn.own,
        )


async def _editable_tools(
    session: AsyncSession, owner: str, ids: set[int]
) -> dict[int, str]:
    """The name of each of these ``owner`` tools whose properties the request
    may edit, by id: the ones it may write, as the definition's own policy
    asks (``entity_access``), in one statement."""
    tools = routed_tools(session)
    key = reference_targets.id_column(owner, tools=tools)
    rows = await session.exec(
        select(key, reference_targets.title_column(owner, tools=tools)).where(
            ids_in(key, ids),
            func.entity_access(owner, key, True, True, standing_arg()),
        )
    )
    return {int(row_id): name for row_id, name in rows.all()}


async def _editable_collections(
    session: AsyncSession, collection_ids: set[int], guild_context: ActorContext
) -> dict[int, str]:
    """The name of each of these collections whose properties the request may
    edit, by id: the collections it may change, as defining a collection's
    property asks (:func:`_changed_collection`). The answer is the
    initiative's and whether the collection is put away, so it is asked once
    for each."""
    if not collection_ids:
        return {}
    rows = await session.exec(
        select(Collection)
        .where(ids_in(col(Collection.id), collection_ids))
        .options(selectinload(Collection.initiative))
    )
    answers: dict[tuple[int, bool], bool] = {}
    editable: dict[int, str] = {}
    for collection in rows.all():
        key = (collection.initiative_id, row_is_frozen(collection))
        if key not in answers:
            answers[key] = await resource_access.may_change(
                session, collection, guild_context
            )
        if answers[key]:
            editable[int(collection.id or 0)] = collection.name
    return editable


async def _definitions_or_404(
    session: AsyncSession, initiative_id: int, ids: Sequence[int]
) -> list[PropertyDefinition]:
    """``ids``, each a property of one of the initiative's projects or
    collections, in the order named. One that is not answers 404 for them all.
    Read, not locked: a definition the request may read but not change is
    refused by name once asked (:func:`_require_removable`), and then locked
    (:func:`_lock`)."""
    stmt = select(PropertyDefinition).where(
        ids_in(col(PropertyDefinition.id), ids),
        PropertyDefinition.initiative_id == initiative_id,
        col(PropertyDefinition.install_id).is_(None),
    )
    found = {defn.id: defn for defn in (await session.exec(stmt)).all()}
    if set(found) != set(ids):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=PropertyMessages.DEFINITION_NOT_FOUND,
        )
    return [found[definition_id] for definition_id in dict.fromkeys(ids)]


async def _lock(
    session: AsyncSession, definitions: Sequence[PropertyDefinition]
) -> None:
    """Lock ``definitions`` for the change, once the request may make it,
    reading each again as it now stands. Locking takes the write policy, so
    one gone or out of reach since it was read answers 404."""
    ids = [defn.id for defn in definitions]
    locked = await session.exec(
        select(PropertyDefinition.id)
        .where(ids_in(col(PropertyDefinition.id), ids))
        .with_for_update()
    )
    if set(locked.all()) != set(ids):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=PropertyMessages.DEFINITION_NOT_FOUND,
        )
    for defn in definitions:
        await session.refresh(defn)


def _same_scope(defn: PropertyDefinition | PropertyDefinitionCreate) -> list:
    """What a definition's name is unique among: its owner's properties, or
    its own."""
    return [properties_service.owned_by(defn.owner, defn.owner_id, defn.own)]


async def _get_definition_or_404(
    session: AsyncSession, definition_id: int
) -> PropertyDefinition:
    """Fetch a definition by id, relying on RLS for scope enforcement.

    MUST be called with a routed session (``ActorSessionDep``). Under
    schema-per-guild, ``property_definitions`` lives only in the active
    guild's schema, and definition ids are unique per-guild — the routing is
    what decides which guild's row an id resolves to.
    """
    stmt = select(PropertyDefinition).where(
        PropertyDefinition.id == definition_id,
        col(PropertyDefinition.install_id).is_(None),
        col(PropertyDefinition.form_version_id).is_(None),
    )
    result = await session.exec(stmt)
    defn = result.one_or_none()
    if defn is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=PropertyMessages.DEFINITION_NOT_FOUND,
        )
    return defn


async def _ensure_initiative_member(
    session: AsyncSession,
    guild_context: ActorContext,
    initiative_id: int,
) -> None:
    """Raise 403 unless the caller is in the initiative, or administers the
    community.

    The initiative must exist in this community's schema first, so a foreign or
    deleted id answers ``NOT_INITIATIVE_MEMBER`` rather than a foreign-key
    error on insert. A person is in the initiatives they are a member of, and
    an installed plug-in in the ones it is placed in; the standing holds both.
    """
    init_stmt = select(Initiative.id).where(Initiative.id == initiative_id)
    if (await session.exec(init_stmt)).one_or_none() is None or not (
        guild_context.is_admin or initiative_id in guild_context.member_initiatives
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=PropertyMessages.NOT_INITIATIVE_MEMBER,
        )


def _serialize_options(options: list | None) -> list[dict] | None:
    """Coerce PropertyOption models into plain dicts for JSONB storage."""
    if options is None:
        return None
    serialized: list[dict] = []
    for opt in options:
        if hasattr(opt, "model_dump"):
            serialized.append(opt.model_dump(exclude_none=True))
        elif isinstance(opt, dict):
            serialized.append(opt)
    return serialized


@router.get("", response_model=ItemList[PropertyDefinitionRead])
async def list_property_definitions(
    session: ActorSessionDep,
    guild_context: PropertyDefinitionsRead,
    initiative_id: int | None = Query(default=None),
    owner: str | None = Query(
        default=None,
        max_length=64,
        description="With ``owner_id``, list this tool's or collection's"
        " properties alone: its kind (``project``, ``collection``).",
    ),
    owner_id: int | None = Query(
        default=None, description="The id of the tool or collection ``owner`` names"
    ),
    own: bool = Query(
        default=False,
        description="List the tools' own properties, each on its tool, in place of"
        " the ones on the items inside them.",
    ),
) -> ItemList[Any]:
    """List the properties of the tools and collections the caller can open,
    in one initiative with ``initiative_id``, or with ``owner`` and
    ``owner_id`` that one's alone: those on the items inside them, or with
    ``own`` the tools' own."""
    if isinstance(guild_context, InstallContext) and not any(
        guild_context.holds(scope) for scope in _DEFINITION_READ_SCOPES
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=PluginMessages.SCOPE_REQUIRED,
        )
    stmt = select(PropertyDefinition).where(
        col(PropertyDefinition.install_id).is_(None),
        col(PropertyDefinition.form_version_id).is_(None),
        col(PropertyDefinition.own).is_(own),
    )
    if initiative_id is not None:
        stmt = stmt.where(PropertyDefinition.initiative_id == initiative_id)
    if owner is not None or owner_id is not None:
        stmt = stmt.where(properties_service.owned_by(owner, owner_id, own))
    stmt = stmt.order_by(
        PropertyDefinition.position.asc(), PropertyDefinition.name.asc()
    )
    result = await session.exec(stmt)
    return ItemList(items=result.all())


@router.get(
    "/by-owner",
    response_model=PropertyDefinitionGroups,
    responses=refuses({403: [PropertyMessages.NOT_INITIATIVE_MEMBER]}),
)
async def list_property_definitions_by_owner(
    session: ActorSessionDep,
    guild_context: PropertyDefinitionsRead,
    initiative_id: int = Query(),
) -> PropertyDefinitionGroups:
    """The properties of each of the initiative's tools and each of its
    collections, under the owner's name.

    They are listed only to whoever may edit them, as making, changing and
    removing one asks; a role that reaches every project and collection (the
    community's admin, a live grant) is listed them all.
    """
    if isinstance(guild_context, InstallContext) and not any(
        guild_context.holds(scope) for scope in _DEFINITION_READ_SCOPES
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=PluginMessages.SCOPE_REQUIRED,
        )
    await _ensure_initiative_member(session, guild_context, initiative_id)
    definitions = (
        await session.exec(
            select(PropertyDefinition)
            .where(
                PropertyDefinition.initiative_id == initiative_id,
                col(PropertyDefinition.install_id).is_(None),
            )
            .order_by(PropertyDefinition.position.asc(), PropertyDefinition.name.asc())
        )
    ).all()
    owned: dict[str, set[int]] = defaultdict(set)
    for defn in definitions:
        owned[str(defn.owner)].add(int(defn.owner_id or 0))
    groups: list[PropertyDefinitionGroup] = []
    for owner in routed_tools(session).property_owners:
        if not (ids := owned.get(owner)):
            continue
        names = (
            await _editable_collections(session, ids, guild_context)
            if owner == "collection"
            else await _editable_tools(session, owner, ids)
        )
        for owner_id, name in sorted(
            names.items(), key=lambda item: (item[1].casefold(), item[0])
        ):
            for own in (False, True):
                if listed := [
                    PropertyDefinitionRead.model_validate(defn)
                    for defn in definitions
                    if (defn.owner, defn.owner_id, defn.own) == (owner, owner_id, own)
                ]:
                    groups.append(
                        PropertyDefinitionGroup(
                            owner=owner,
                            owner_id=owner_id,
                            own=own,
                            name=name,
                            definitions=listed,
                        )
                    )
    return PropertyDefinitionGroups(groups=groups)


@router.post(
    "/bulk-delete",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=refuses(
        {
            403: [
                InitiativeMessages.MANAGER_REQUIRED,
                KindMessages.CREATE_PERMISSION_REQUIRED,
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
                PluginMessages.SCOPE_REQUIRED,
            ],
            404: [KindMessages.NOT_FOUND, PropertyMessages.DEFINITION_NOT_FOUND],
        }
    ),
)
async def delete_property_definitions(
    payload: PropertyDefinitionBulkDelete,
    session: RLSSessionDep,
    current_user: CurrentUser,
    guild_context: GuildContextDep,
) -> None:
    """Delete several of the initiative's definitions at once, with every
    value of each and every saved filter's conditions on each: all of them,
    or, when any may not be removed as deleting it alone asks, none. A
    person's to do, as deleting one is."""
    definitions = await _definitions_or_404(session, payload.initiative_id, payload.ids)
    await _require_removable(session, definitions, current_user, guild_context)
    await _lock(session, definitions)
    await session.exec(
        delete(PropertyDefinition).where(
            ids_in(col(PropertyDefinition.id), payload.ids)
        )
    )
    await saved_filters.follow(
        session, payload.initiative_id, dict.fromkeys(payload.ids)
    )
    await session.commit()
    await post_commit.settle(session)


@router.get(
    "/delete-preview",
    response_model=PropertyDeletePreview,
    responses=refuses(
        {
            403: [
                InitiativeMessages.MANAGER_REQUIRED,
                KindMessages.CREATE_PERMISSION_REQUIRED,
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
                PluginMessages.SCOPE_REQUIRED,
            ],
            404: [KindMessages.NOT_FOUND, PropertyMessages.DEFINITION_NOT_FOUND],
            409: [CommonMessages.CONTENT_IS_FROZEN],
        }
    ),
)
async def preview_property_deletion(
    session: RLSSessionDep,
    current_user: CurrentUser,
    guild_context: GuildContextDep,
    initiative_id: Annotated[int, Query()],
    ids: Annotated[list[int], Query(min_length=1, max_length=MAX_BULK_DEFINITIONS)],
) -> PropertyDeletePreview:
    """What deleting these definitions of the initiative would change beyond
    their values: how many saved views filter on them. Asked as deleting them
    is, so only whoever may delete them is told; it counts other people's
    views of the community's lists, and names none of them."""
    definitions = await _definitions_or_404(session, initiative_id, ids)
    await _require_removable(session, definitions, current_user, guild_context)
    return PropertyDeletePreview(
        saved_views=await saved_filters.count_filtering(session, initiative_id, ids)
    )


@router.post(
    "/promote",
    response_model=TagRead,
    responses=refuses(
        {
            400: [PropertyMessages.PROMOTE_TYPES_DIFFER],
            403: [
                InitiativeMessages.MANAGER_REQUIRED,
                KindMessages.CREATE_PERMISSION_REQUIRED,
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
                PropertyMessages.NOT_INITIATIVE_MEMBER,
                PropertyMessages.PROMOTE_VALUE_NOT_EDITABLE,
            ],
            404: [KindMessages.NOT_FOUND, PropertyMessages.DEFINITION_NOT_FOUND],
            409: [TagMessages.NAME_ALREADY_EXISTS],
        }
    ),
)
async def promote_property_definitions(
    payload: PropertyDefinitionPromote,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: PropertyDefinitionsWrite,
) -> TagRead:
    """Make properties of one type, from the initiative's projects and
    collections, one of its tags named ``name``, and answer it.

    It is the initiative's tag of that name and type if there is one, or a new one. Its
    options gain theirs, their values move to it, every layout and saved filter that
    names one of them names it instead, and they are deleted.

    It takes what deleting each of them takes, and what adding a tag to the initiative
    does. An installed plug-in also needs ``tags:write``.
    """
    sources = await _definitions_or_404(session, payload.initiative_id, payload.ids)
    await _require_removable(session, sources, current_user, guild_context)
    _require_scope(guild_context, _TAGS_WRITE)
    await _ensure_initiative_member(session, guild_context, payload.initiative_id)
    await _lock(session, sources)
    target = await properties_service.promote(session, sources, name=payload.name)
    await session.commit()
    await post_commit.settle(session)
    await session.refresh(target)
    return serialize_tag(target, guild_id=guild_context.guild_id)


@router.post(
    "",
    response_model=PropertyDefinitionRead,
    status_code=status.HTTP_201_CREATED,
    responses=refuses(
        {
            400: [PropertyMessages.COMMUNITY_TOOL],
            403: [
                KindMessages.CREATE_PERMISSION_REQUIRED,
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
                PropertyMessages.NOT_INITIATIVE_MEMBER,
            ],
            404: [KindMessages.NOT_FOUND],
            409: [PropertyMessages.NAME_ALREADY_EXISTS],
            422: [
                PropertyMessages.COUNTER_MIN_GREATER_THAN_MAX,
                PropertyMessages.CURRENCY_REQUIRED,
                PropertyMessages.DUPLICATE_OPTION_VALUE,
                PropertyMessages.OPTIONS_REQUIRED,
            ],
        }
    ),
)
async def create_property_definition(
    payload: PropertyDefinitionCreate,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: PropertyDefinitionsWrite,
) -> PropertyDefinition:
    """Create a property of a tool, on the items inside it or with ``own`` on
    the tool itself, or of a collection, on its files (``owner`` and
    ``owner_id``).

    A tool's requires the right to write the tool (and its write scope of a plug-in);
    a collection's the right to change the collection (and ``files:write`` of a
    plug-in).
    """
    initiative_id = await _require_owner_writable(
        session,
        payload.owner,
        payload.owner_id,
        current_user,
        guild_context,
        own=payload.own,
    )
    await ensure_name_free(
        session,
        PropertyDefinition.name,
        payload.name,
        *_same_scope(payload),
        detail=PropertyMessages.NAME_ALREADY_EXISTS,
    )

    defn = PropertyDefinition(
        initiative_id=initiative_id,
        owner=payload.owner,
        owner_id=payload.owner_id,
        own=payload.own,
        name=payload.name.strip(),
        type=payload.type,
        position=payload.position,
        color=payload.color,
        options=_serialize_options(payload.options),
        currency=payload.currency.value if payload.currency else None,
        counter=payload.counter.model_dump(mode="json") if payload.counter else None,
    )
    session.add(defn)
    await session.commit()
    await session.refresh(defn)
    return defn


@router.patch(
    "/{definition_id}",
    response_model=PropertyDefinitionUpdateResponse,
    responses=refuses(
        {
            403: [
                InitiativeMessages.MANAGER_REQUIRED,
                KindMessages.CREATE_PERMISSION_REQUIRED,
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
                PropertyMessages.NOT_INITIATIVE_MEMBER,
            ],
            404: [KindMessages.NOT_FOUND, PropertyMessages.DEFINITION_NOT_FOUND],
            409: [PropertyMessages.NAME_ALREADY_EXISTS],
            422: [
                PropertyMessages.COUNTER_MIN_GREATER_THAN_MAX,
                PropertyMessages.DUPLICATE_OPTION_VALUE,
                PropertyMessages.OPTIONS_REQUIRED,
            ],
        }
    ),
)
async def update_property_definition(
    definition_id: int,
    payload: PropertyDefinitionUpdate,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: PropertyDefinitionsWrite,
) -> PropertyDefinitionUpdateResponse:
    """Change a property. Its type can't change.

    Taking an option off a select or multi-select leaves the values that hold it:
    ``orphaned_value_count`` says how many. A property is changed by whoever may
    define it.
    """
    defn = await _get_definition_or_404(session, definition_id)
    data = payload.model_dump(exclude_unset=True)
    await _require_owner_writable(
        session,
        str(defn.owner),
        int(defn.owner_id or 0),
        current_user,
        guild_context,
        own=defn.own,
    )
    await _lock(session, [defn])

    if "name" in data and data["name"] is not None:
        await ensure_name_free(
            session,
            PropertyDefinition.name,
            data["name"],
            *_same_scope(defn),
            PropertyDefinition.id != defn.id,
            detail=PropertyMessages.NAME_ALREADY_EXISTS,
        )
        defn.name = data["name"].strip()

    if "position" in data and data["position"] is not None:
        defn.position = data["position"]

    if "color" in data:
        defn.color = data["color"]

    if payload.currency is not None and defn.type is PropertyType.currency:
        defn.currency = payload.currency.value

    if payload.counter is not None and defn.type is PropertyType.counter:
        defn.counter = payload.counter.model_dump(mode="json")

    orphaned_value_count = 0
    if "options" in data:
        if defn.type not in CHOICE_TYPES:
            # Silently ignore options for non-select types to stay consistent
            # with the create-side behavior.
            defn.options = None
        else:
            options_payload = payload.options or []
            if not options_payload:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=PropertyMessages.OPTIONS_REQUIRED,
                )
            new_slugs = {opt.value for opt in options_payload}
            orphaned_value_count = await properties_service.count_orphaned_values(
                session, defn.id, new_slugs
            )
            defn.options = _serialize_options(options_payload)

    defn.updated_at = datetime.now(UTC)
    session.add(defn)
    await session.commit()
    await session.refresh(defn)
    return PropertyDefinitionUpdateResponse(
        definition=PropertyDefinitionRead.model_validate(defn),
        orphaned_value_count=orphaned_value_count,
    )


@router.delete(
    "/{definition_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=refuses(
        {
            403: [
                InitiativeMessages.MANAGER_REQUIRED,
                KindMessages.CREATE_PERMISSION_REQUIRED,
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
                PluginMessages.SCOPE_REQUIRED,
            ],
            404: [KindMessages.NOT_FOUND, PropertyMessages.DEFINITION_NOT_FOUND],
        }
    ),
)
async def delete_property_definition(
    definition_id: int,
    session: RLSSessionDep,
    current_user: CurrentUser,
    guild_context: GuildContextDep,
) -> None:
    """Delete a property. Cascades to remove all attached values, and every
    saved filter's conditions on it go with it (``saved_filters.follow``). It
    is removed by whoever may define it. A person's to do: an installed
    plug-in deletes nothing."""
    defn = await _get_definition_or_404(session, definition_id)
    await _require_removable(session, [defn], current_user, guild_context)
    initiative_id = int(defn.initiative_id or 0)
    await session.delete(defn)
    await session.flush()
    await saved_filters.follow(session, initiative_id, {definition_id: None})
    await session.commit()
    await post_commit.settle(session)
