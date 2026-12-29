"""Custom property values on any tool or sub-tool — the one write route.

Every target in ``PROPERTY_TARGETS``, and every kind of the community's tool
plug-ins, is written here and nowhere else; each target's read carries its
values as ``properties``. Which tool governs a built-in target and how a row
reaches it come from the properties seam (``properties_service.PROPERTY_LINKS``),
so a new tool is writable here the moment it exists; a tool plug-in's row is
loaded as its own routes load it (``resource_access.load_kind``).
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api import resource_access
from app.api.actor_route import ActorRoute
from app.api.deps import (
    ActorContext,
    ActorSessionDep,
    ActorUserDep,
    plugin_scope_by,
)
from app.api.refusals import refuses
from app.core.errors import CodedError
from app.core.messages import (
    CommonMessages,
    InitiativeMessages,
    KindMessages,
    PluginMessages,
    PropertyMessages,
    ToolLayoutMessages,
)
from app.core.plugin_scopes import PluginScopeAccess, tool_resource
from app.core.tools import KINDS, PROPERTY_TARGETS
from app.db.session import routed_tools
from app.models.platform.user import User
from app.schemas.kinds import BulkResponse, require_kind
from app.schemas.query import ItemList
from app.schemas.tenant.property import (
    PropertySummary,
    PropertyValuesBulkSetRequest,
    PropertyValuesSetRequest,
)
from app.services.tenant import calendar_event_changes, required_fields
from app.services.tenant import properties as properties_service

router = APIRouter(route_class=ActorRoute)

#: An installed plug-in writes a target's values with the write scope of the tool
#: that governs it — a task's with ``projects:write``, and a tool plug-in's
#: row's with that tool's.
PropertiesWrite = Annotated[
    ActorContext,
    Depends(
        plugin_scope_by(
            "target",
            {
                target: f"{tool_resource(spec.tool).value}:write"
                for target, spec in properties_service.PROPERTY_LINKS.items()
            },
            tools=PluginScopeAccess.write,
        )
    ),
]


async def _load(
    session: AsyncSession,
    target: str,
    entity_id: int,
    current_user: User | None,
    guild_context: ActorContext,
) -> tuple[Any, int | None]:
    """The row whose values are written, once the request may write them, and
    the initiative its values' definitions belong to."""
    spec = properties_service.PROPERTY_LINKS.get(target)
    row: Any
    if spec is None:
        row = await resource_access.load_kind(
            session, target, entity_id, current_user, guild_context, access="write"
        )
        initiative_id = row.tool["initiative_id"]
    elif not spec.shared:
        row = await resource_access.load_child(
            session, spec.model, entity_id, access="write"
        )
        initiative_id = row.initiative_id
    elif spec.via is None:
        row = await resource_access.load_authorized(
            session, spec.tool, entity_id, current_user, guild_context, access="write"
        )
        initiative_id = row.initiative_id
    else:
        row = (
            await session.exec(select(spec.model).where(spec.model.id == entity_id))
        ).one_or_none()
        if row is None:
            raise KINDS[target].not_found()
        governing = await resource_access.load_authorized(
            session,
            spec.tool,
            spec.governing_id(row),
            current_user,
            guild_context,
            access="write",
        )
        initiative_id = governing.initiative_id
    return row, initiative_id


async def _write(
    session: AsyncSession,
    target: str,
    entity_ids: list[int],
    payload: PropertyValuesSetRequest,
    current_user: User | None,
    guild_context: ActorContext,
) -> None:
    """Write ``payload`` to each row named and commit, or roll every one back
    when any one is refused."""
    require_kind(routed_tools(session), target, PROPERTY_TARGETS)
    try:
        for entity_id in dict.fromkeys(entity_ids):
            row, initiative_id = await _load(
                session, target, entity_id, current_user, guild_context
            )
            required = await required_fields.required_of(session, guild_context, row)
            await properties_service.set_values(
                session,
                row,
                payload.values,
                initiative_id=initiative_id,
                removed=payload.removed if payload.merge else None,
                options=payload.options,
                steps=payload.steps,
            )
            if target == "calendar_event":
                await calendar_event_changes.written(session, [entity_id], "properties")
            await required_fields.refuse_emptied(session, required)
    except HTTPException, CodedError:
        await session.rollback()
        raise
    await session.commit()


# Before the single form, whose last segment would otherwise take ``bulk`` as
# an id.
@router.put(
    "/{target}/bulk",
    response_model=BulkResponse,
    responses=refuses(
        {
            400: [
                PropertyMessages.INVALID_VALUE_FOR_TYPE,
                PropertyMessages.OPTION_NOT_IN_DEFINITION,
                ToolLayoutMessages.REQUIRED_FIELDS_MISSING,
            ],
            403: [
                KindMessages.CREATE_PERMISSION_REQUIRED,
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
                PropertyMessages.SIGNER_ONLY,
            ],
            404: [
                InitiativeMessages.NOT_FOUND,
                KindMessages.NOT_FOUND,
                PropertyMessages.DEFINITION_NOT_FOUND,
            ],
            422: [CommonMessages.PERSON_CANNOT_READ, PluginMessages.REFERENCE_UNKNOWN],
        }
    ),
)
async def set_properties_in_bulk(
    target: str,
    payload: PropertyValuesBulkSetRequest,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: PropertiesWrite,
) -> BulkResponse:
    """What ``PUT /properties/{target}/{entity_id}`` does, to each of many
    things of one kind: every one of them, or none when any one is refused.
    With ``merge``, each keeps the values the request does not name."""
    await _write(
        session, target, payload.entity_ids, payload, current_user, guild_context
    )
    return BulkResponse(updated_count=len(set(payload.entity_ids)))


@router.put(
    "/{target}/{entity_id}",
    response_model=ItemList[PropertySummary],
    responses=refuses(
        {
            400: [
                PropertyMessages.INVALID_VALUE_FOR_TYPE,
                PropertyMessages.OPTION_NOT_IN_DEFINITION,
                ToolLayoutMessages.REQUIRED_FIELDS_MISSING,
            ],
            403: [
                KindMessages.CREATE_PERMISSION_REQUIRED,
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
                PropertyMessages.SIGNER_ONLY,
            ],
            404: [
                InitiativeMessages.NOT_FOUND,
                KindMessages.NOT_FOUND,
                PropertyMessages.DEFINITION_NOT_FOUND,
            ],
            422: [CommonMessages.PERSON_CANNOT_READ, PluginMessages.REFERENCE_UNKNOWN],
        }
    ),
)
async def set_properties(
    target: str,
    entity_id: int,
    payload: PropertyValuesSetRequest,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: PropertiesWrite,
) -> ItemList[PropertySummary]:
    """Replace the custom property values on one tool or sub-tool, or with
    ``merge`` write only the ones named and leave the rest, change options of
    multi-select values and step counters against what each holds.

    Requires write on the tool that governs it: a tool itself, or the tool a
    sub-tool sits in (a task's project, an event's calendar). Each value's
    definition must belong to the same initiative, so a row that belongs to no
    initiative carries none. Values are validated against each definition's
    type and options. An installed plug-in names the person a person-valued
    property holds by its reference for them. An empty list clears them all.
    """
    await _write(session, target, [entity_id], payload, current_user, guild_context)
    summaries = await properties_service.summaries_by_id(session, target, [entity_id])
    return ItemList(items=summaries.get(entity_id, []))
