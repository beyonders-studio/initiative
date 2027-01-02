"""Changing and deleting many things of one kind at once.

``POST /edit/{entity_type}/bulk`` makes one change to every thing named, and
``POST /delete/{entity_type}/bulk`` puts every thing named in the trash. Each
is the kind's single route many times over: every row is loaded and checked as
that route loads and checks it, then written by the service call that route
makes, so a row it would refuse refuses the request and nothing changes. The
rows are written in one transaction, and each records its own event.

``changes`` is the kind's own update, held to the payload its single
``PATCH`` takes, so one body serves every kind. The kinds are the built-in
ones and those of the community's tool plug-ins, which answer to their tool
as a task answers to its project.

An installed plug-in edits as its single routes let it; it deletes nothing,
and archives instead.
"""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ValidationError
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api import resource_access
from app.api.actor_route import ActorRoute
from app.api.deps import (
    ActorContext,
    ActorSessionDep,
    ActorUserDep,
    CurrentUser,
    GuildContextDep,
    RLSSessionDep,
    SessionDep,
    plugin_scope_by,
)
from app.api.refusals import (
    LINK_CODES,
    WIDGET_CODES,
    refuses,
    refusing,
)
from app.api.v1.tenant_endpoints.tool_lifecycle import delete_tool
from app.core.messages import (
    AttachmentMessages,
    CalendarEventMessages,
    ChecklistMessages,
    CollectionMessages,
    CommonMessages,
    DashboardMessages,
    FileMessages,
    FormMessages,
    InitiativeMessages,
    KindMessages,
    PluginMessages,
    PostMessages,
    PropertyMessages,
    QueryMessages,
    RelationshipMessages,
    TagMessages,
    TaskMessages,
    ToolLayoutMessages,
    ToolPluginMessages,
    WikiMessages,
)
from app.core.plugin_scopes import PluginScopeAccess, scope_name, tool_resource
from app.core.tools import KINDS, Tool
from app.db import post_commit
from app.db.session import routed_tools
from app.db.tool_rows import Located, locate
from app.models.platform.user import User
from app.schemas.kinds import (
    BulkDeleteRequest,
    BulkEditRequest,
    BulkResponse,
    require_kind,
)
from app.schemas.tenant.calendar import CalendarUpdate
from app.schemas.tenant.calendar_event import CalendarEventUpdate
from app.schemas.tenant.collection import CollectionUpdate
from app.schemas.tenant.contact import ContactUpdate
from app.schemas.tenant.dashboard import DashboardUpdate
from app.schemas.tenant.file import FileUpdate
from app.schemas.tenant.form import FormResponseWrite, FormUpdate
from app.schemas.tenant.plugin_tool import PluginToolRowUpdate
from app.schemas.tenant.post import PostUpdate
from app.schemas.tenant.project import ProjectUpdate
from app.schemas.tenant.tag import TagUpdate
from app.schemas.tenant.task import TaskUpdate
from app.schemas.tenant.wiki import WikiPageUpdate, WikiUpdate
from app.services.permissions import Action
from app.services.tenant import calendar_event_changes as event_changes
from app.services.tenant import calendars as calendars_service
from app.services.tenant import collections as collections_service
from app.services.tenant import contacts as contacts_service
from app.services.tenant import dashboards as dashboards_service
from app.services.tenant import files as files_service
from app.services.tenant import forms as forms_service
from app.services.tenant import plugin_tool_rows as rows_service
from app.services.tenant import post_publication, project_grants
from app.services.tenant import tags as tags_service
from app.services.tenant import tasks as tasks_service
from app.services.tenant import wikis as wikis_service
from app.services.tenant.soft_delete import trash

router = APIRouter(route_class=ActorRoute)


@dataclass(frozen=True, kw_only=True)
class KindWrite:
    """How a kind's single route loads a row and writes it: the check it
    loads the row with, and its service call, ``write(session, row, …,
    user=, context=)``."""

    write: Callable[..., Awaitable[object]]
    access: str = "write"
    action: Action | None = None


@dataclass(frozen=True, kw_only=True)
class KindEdit(KindWrite):
    """A kind's single ``PATCH``, with the body it takes."""

    changes: type[BaseModel]
    #: Whether an installed plug-in reaches the single ``PATCH``, under the
    #: write scope of the tool that governs the kind.
    plugins: bool = True
    #: What only the single route writes: a body a live collaboration room
    #: saves through a session of its own, which this request's transaction
    #: could not take back.
    single_only: frozenset[str] = frozenset()


async def _trash(
    session: AsyncSession, row: Any, *, user: User | None, context: ActorContext
) -> None:
    """A kind whose single delete is the trash and nothing more."""
    await trash(session, row, deleted_by_user_id=context.user_id)


EDITS: dict[str, KindEdit] = {
    "project": KindEdit(changes=ProjectUpdate, write=project_grants.update_project),
    "file": KindEdit(
        changes=FileUpdate,
        write=files_service.update_file,
        single_only=frozenset({"content"}),
    ),
    "calendar": KindEdit(
        changes=CalendarUpdate, write=calendars_service.update_calendar
    ),
    "dashboard": KindEdit(
        changes=DashboardUpdate,
        write=dashboards_service.update_dashboard,
        plugins=False,
    ),
    "post": KindEdit(changes=PostUpdate, write=post_publication.update_post),
    "wiki": KindEdit(changes=WikiUpdate, write=wikis_service.update_wiki),
    "contact": KindEdit(changes=ContactUpdate, write=contacts_service.update_contact),
    "form": KindEdit(changes=FormUpdate, write=forms_service.update_form),
    "task": KindEdit(changes=TaskUpdate, write=tasks_service.update_task),
    "calendar_event": KindEdit(
        changes=CalendarEventUpdate,
        write=event_changes.update_event,
        action=Action.contribute,
    ),
    "wiki_page": KindEdit(
        changes=WikiPageUpdate,
        write=wikis_service.update_page,
        single_only=frozenset({"content"}),
    ),
    "collection": KindEdit(
        changes=CollectionUpdate, write=collections_service.update_collection
    ),
    # Loaded to be read: what a response lets its reader change is the
    # service's to say.
    "form_response": KindEdit(
        changes=FormResponseWrite, write=forms_service.update_response, access="read"
    ),
    "tag": KindEdit(changes=TagUpdate, write=tags_service.update_tag, plugins=False),
}
if EDITS.keys() != KINDS.keys():  # pragma: no cover — a registry mistake
    raise RuntimeError(f"bulk edit does not cover {set(KINDS) ^ set(EDITS)}")

#: A response has no delete of its own.
DELETES: dict[str, KindWrite] = {
    **{
        tool.value: KindWrite(write=delete_tool, action=Action.delete)
        for tool in resource_access.RESOURCE_ACCESS
    },
    "task": KindWrite(write=tasks_service.delete_task),
    "calendar_event": KindWrite(
        write=event_changes.delete_event, action=Action.contribute
    ),
    "wiki_page": KindWrite(write=_trash),
    "collection": KindWrite(write=_trash),
    "tag": KindWrite(write=_trash),
}


#: What an installed plug-in needs to edit each kind it may: the write scope
#: of the tool whose sharing governs it, as for archiving.
_EDIT_SCOPES: dict[str, str] = {
    kind: scope_name(
        tool_resource(KINDS[kind].parent or Tool(kind)), PluginScopeAccess.write
    )
    for kind, edit in EDITS.items()
    if edit.plugins
}

#: A tool plug-in's rows are edited under their tool's write scope, as its
#: single ``PATCH`` takes them.
EditWrite = Annotated[
    ActorContext,
    Depends(
        plugin_scope_by("entity_type", _EDIT_SCOPES, tools=PluginScopeAccess.write)
    ),
]


@refusing({400: [CommonMessages.CONTENT_ONE_AT_A_TIME], 404: [KindMessages.NOT_FOUND]})
async def _changes(
    entity_type: str,
    payload: BulkEditRequest,
    session: SessionDep,
    guild_context: EditWrite,
) -> BaseModel:
    """``payload.changes`` held to the body the kind's single ``PATCH`` takes,
    and refused as that body would be. Read with the request's body, so the
    people it names are read as the caller names them."""
    kind = require_kind(routed_tools(session), entity_type, EDITS)
    model = EDITS[kind].changes if kind in EDITS else PluginToolRowUpdate
    try:
        changes = model.model_validate(payload.changes)
    except ValidationError as error:
        raise RequestValidationError(
            [
                {**each, "loc": ("body", "changes", *each["loc"])}
                for each in error.errors()
            ]
        ) from None
    if kind in EDITS and EDITS[kind].single_only & changes.model_fields_set:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=CommonMessages.CONTENT_ONE_AT_A_TIME,
        )
    return changes


async def _rows(
    session: AsyncSession,
    entity_type: str,
    entity_ids: list[int],
    user: User | None,
    context: ActorContext,
    kinds: Mapping[str, KindWrite],
    row_action: Callable[[Located], Action],
) -> tuple[Located | None, list[Any]]:
    """Every row named, once, each loaded and checked as the kind's single
    route loads it, and where a tool plug-in's kind keeps them. A row it
    refuses refuses them all."""
    tools = routed_tools(session)
    require_kind(tools, entity_type, kinds)
    ids = list(dict.fromkeys(entity_ids))
    located = locate(tools, entity_type)
    if located is not None:
        action = row_action(located)
        return located, [
            await rows_service.load_authorized(
                session, context, located, tools, entity_id, action=action
            )
            for entity_id in ids
        ]
    if entity_type == "tag":
        # Any member of the community may change its tags.
        return None, [await tags_service.get_tag(session, i) for i in ids]
    written = kinds[entity_type]
    return None, [
        await resource_access.load_kind(
            session,
            entity_type,
            entity_id,
            user,
            context,
            access=written.access,
            action=written.action,
        )
        for entity_id in ids
    ]


async def _committed(session: AsyncSession, rows: list[Any]) -> BulkResponse:
    await session.commit()
    await post_commit.settle(session)
    return BulkResponse(updated_count=len(rows))


@router.post(
    "/edit/{entity_type}/bulk",
    response_model=BulkResponse,
    responses=refuses(
        {
            400: [
                *LINK_CODES,
                CalendarEventMessages.CANNOT_CROSS_SCOPE,
                CalendarEventMessages.ENDS_BEFORE_START,
                CalendarEventMessages.OCCURRENCE_FOLLOWS_SERIES,
                ChecklistMessages.DUPLICATE_ITEM_ID,
                ChecklistMessages.TEXT_EMPTY,
                ChecklistMessages.TOO_LONG,
                FileMessages.NAME_REQUIRED,
                FileMessages.NOT_AN_UPLOADED_FILE,
                FileMessages.SMART_LINK_URL_INVALID,
                FileMessages.SMART_LINK_URL_REQUIRED,
                FileMessages.SPREADSHEET_INVALID_PAYLOAD,
                PropertyMessages.INVALID_VALUE_FOR_TYPE,
                PropertyMessages.OPTION_NOT_IN_DEFINITION,
                TagMessages.INVALID_TAG_IDS,
                TaskMessages.PARENT_IS_PART,
                TaskMessages.STATUS_NOT_FOUND,
                TaskMessages.TYPE_NOT_FOUND,
                ToolLayoutMessages.REQUIRED_FIELDS_MISSING,
                WikiMessages.HOME_NOT_IN_WIKI,
                WikiMessages.TEMPLATE_NOT_IN_WIKI,
            ],
            403: [
                DashboardMessages.VIEW_MODE_EDIT_NOT_ALLOWED,
                FormMessages.RESPONDENT_ONLY,
                InitiativeMessages.CONTENT_KEPT_IN,
                InitiativeMessages.MANAGER_REQUIRED,
                KindMessages.CREATE_PERMISSION_REQUIRED,
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
                PropertyMessages.SIGNER_ONLY,
                RelationshipMessages.ITEM_NOT_WRITABLE,
                RelationshipMessages.SOURCE_NOT_WRITABLE,
            ],
            404: [
                CommonMessages.VERSION_NOT_FOUND,
                FormMessages.VERSION_NOT_FOUND,
                InitiativeMessages.NOT_FOUND,
                PropertyMessages.DEFINITION_NOT_FOUND,
                RelationshipMessages.ENDPOINT_NOT_FOUND,
            ],
            409: [
                CommonMessages.CONTENT_CHANGED,
                CommonMessages.DESCRIPTION_CHANGED,
                CommonMessages.LIVE_SESSION_OWNS_CONTENT,
                FileMessages.NAME_ALREADY_EXISTS,
                FormMessages.SUBMITTED,
                PostMessages.ALREADY_PUBLISHED,
                TagMessages.NAME_ALREADY_EXISTS,
                TaskMessages.AWAITING_APPROVAL,
                TaskMessages.STATUS_AT_LIMIT,
            ],
            422: [
                *WIDGET_CODES,
                CalendarEventMessages.NOT_AN_OCCURRENCE,
                CalendarEventMessages.OCCURRENCE_REQUIRED,
                CalendarEventMessages.RECURRENCE_INVALID,
                CollectionMessages.COVER_NOT_IN_COLLECTION,
                CommonMessages.PERSON_CANNOT_READ,
                DashboardMessages.CONFIG_INVALID,
                FormMessages.REQUIRED_UNANSWERED,
                PluginMessages.REFERENCE_UNKNOWN,
                PostMessages.BODY_TOO_LONG,
                QueryMessages.SHEET_UNREADABLE,
                TaskMessages.INVALID_RECURRENCE_LIMIT,
                ToolPluginMessages.FIELD_INVALID,
            ],
            507: [
                AttachmentMessages.POOL_STORAGE_FULL,
                AttachmentMessages.STORAGE_QUOTA_EXCEEDED,
            ],
        }
    ),
)
async def edit_entities(
    entity_type: str,
    payload: BulkEditRequest,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: EditWrite,
    changes: Annotated[BaseModel, Depends(_changes)],
) -> BulkResponse:
    """Make one change to many things of one kind: ``changes`` is the kind's
    own update, the body its single ``PATCH`` takes, and each thing is checked
    and changed as that route changes one. Every one of them changes, or none
    does when any one may not."""
    located, rows = await _rows(
        session,
        entity_type,
        payload.entity_ids,
        current_user,
        guild_context,
        EDITS,
        rows_service.writing,
    )
    for row in rows:
        if located is not None:
            await rows_service.update_row(
                session,
                located,
                row,
                cast(PluginToolRowUpdate, changes),
                user=current_user,
                context=guild_context,
            )
        else:
            await EDITS[entity_type].write(
                session, row, changes, user=current_user, context=guild_context
            )
    return await _committed(session, rows)


@router.post(
    "/delete/{entity_type}/bulk",
    response_model=BulkResponse,
    responses=refuses(
        {
            403: [
                KindMessages.CREATE_PERMISSION_REQUIRED,
                KindMessages.NO_ACCESS,
                KindMessages.OWNER_REQUIRED,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [InitiativeMessages.NOT_FOUND, KindMessages.NOT_FOUND],
            422: [
                CalendarEventMessages.NOT_AN_OCCURRENCE,
                CalendarEventMessages.OCCURRENCE_REQUIRED,
            ],
        }
    ),
)
async def delete_entities(
    entity_type: str,
    payload: BulkDeleteRequest,
    session: RLSSessionDep,
    current_user: CurrentUser,
    guild_context: GuildContextDep,
) -> BulkResponse:
    """Put many things of one kind in the trash, each as its single delete
    does, with what is inside it: every one of them, or none when any one may
    not be. A person's to do: an installed plug-in archives instead."""
    located, rows = await _rows(
        session,
        entity_type,
        payload.entity_ids,
        current_user,
        guild_context,
        DELETES,
        rows_service.deleting,
    )
    for row in rows:
        if located is not None:
            await rows_service.delete_row(
                session, located, row, user=current_user, context=guild_context
            )
        else:
            await DELETES[entity_type].write(
                session, row, user=current_user, context=guild_context
            )
    return await _committed(session, rows)
