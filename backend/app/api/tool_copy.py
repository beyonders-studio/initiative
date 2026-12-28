"""Duplicating a tool: one set of steps for every tool.

A copy is a create whose values come from another row. Every tool's copy takes
the same steps in the same order here: who may copy, where the copy may go,
what it is called, which columns come along, who it is shared with, and the
tags, properties and files it carries. What differs from tool to tool is what
lives inside it, and that is all ``TOOL_COPIERS`` holds. A tool plug-in's tool
is copied the same way, with the items under it.

``tool_lifecycle.py`` mounts ``POST /{tool}/{id}/duplicate`` for every tool
here, ``plugin_tools.py`` for every tool plug-in's, and a project made from a
template is a copy as well (``create_project``).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, cast

from fastapi import HTTPException, status
from sqlalchemy import or_
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api import resource_access
from app.core.messages import CommonMessages, FileMessages
from app.core.tool_set import ToolRecord
from app.core.tools import FOLDER_TOOLS, Tool
from app.db.guild_standing import ActorContext, InstallContext
from app.db.query import ids_in
from app.db.session import require_actor_context, routed_tools
from app.db.tool_rows import Located, ToolRow, table_of, text_columns
from app.models.platform.user import User
from app.models.tenant._mixins import (
    ArchiveMixin,
    CreatedByMixin,
    ListingProvenanceMixin,
    SoftDeleteMixin,
)
from app.models.tenant.calendar import Calendar
from app.models.tenant.calendar_event import CalendarEvent, CalendarEventAttendee
from app.models.tenant.file import File
from app.models.tenant.form import Form, FormResponse, FormVersion
from app.models.tenant.post import Post
from app.models.tenant.post_poll import PostPoll, PostPollOption
from app.models.tenant.project import Project
from app.models.tenant.task import Task
from app.models.tenant.wiki import Wiki, WikiPage
from app.schemas.base import RESERVED_SIGILS
from app.schemas.tenant.resource_grant import ResourceGrantSchema
from app.services import notifications as notifications_service
from app.services.permissions import grants_of
from app.services.tenant import attachments as attachments_service
from app.services.tenant import calendar_occurrences as occurrences_service
from app.services.tenant import (
    content_references,
    named_people,
    plugin_tool_rows,
    project_grants,
    relationships,
    task_creation,
)
from app.services.tenant import files as files_service
from app.services.tenant import folders as folders_service
from app.services.tenant import forms as forms_service
from app.services.tenant import guild_plugins as guild_plugins_service
from app.services.tenant import ownership as ownership_service
from app.services.tenant import properties as properties_service
from app.services.tenant import tags as tags_service
from app.services.tenant import task_statuses as task_statuses_service
from app.services.tenant import task_types as task_types_service
from app.services.tenant import tool_layouts as tool_layouts_service
from app.services.tenant import wikis as wikis_service
from app.services.tenant.names import copy_name, ensure_name_free
from app.services.tenant.relationships import Endpoint

#: async (session, source, copy, actor) -> the rows made inside ``copy``
Contents = Callable[[AsyncSession, Any, Any, ActorContext], Awaitable[Sequence[Any]]]


@dataclass(frozen=True)
class ToolCopier:
    """What a copy of one tool does beyond the shared steps."""

    #: The tables inside the tool that ``contents`` fills.
    copies: frozenset[type] = frozenset()
    #: The tables filed under it (``lifecycle_tree.CASCADE_CHILDREN``) that stay
    #: with the source, as its comments do. ``tool_lifecycle_test`` holds every
    #: other one to ``copies``.
    leaves: frozenset[type] = frozenset()
    contents: Contents | None = None
    #: Columns a copy starts afresh rather than carries.
    reset: Mapping[str, Any] = field(default_factory=dict)
    #: The refusal when a file already has the name where the copy goes;
    #: ``None`` for a tool whose names may repeat.
    name_taken: str | None = None
    #: Whether a name may carry the reserved sigils, as a file's may: it
    #: starts life as a filename.
    name_takes_sigils: bool = False
    #: async (session, copy_id, user): tell people about the copy, once it is
    #: committed.
    announce: Callable[[AsyncSession, int, User], Awaitable[None]] | None = None


#: What a row says about its own lifecycle and origin rather than its content.
_NOT_CARRIED = frozenset(
    {
        *SoftDeleteMixin.model_fields,
        *ArchiveMixin.model_fields,
        *CreatedByMixin.model_fields,
        *ListingProvenanceMixin.model_fields,
        "created_at",
        "updated_at",
    }
)


def _carried(table: Any, skip: Collection[str] = ()) -> list[str]:
    """The columns a copy takes from its source's ``table``: everything the
    row says about itself, but not its identity, its lifecycle, the rows it
    points at, which are the copy's own, or ``skip``."""
    return [
        column.name
        for column in table.columns
        if not column.primary_key
        and not column.foreign_keys
        and column.name not in _NOT_CARRIED
        and column.name not in skip
    ]


def _clone(source: Any, reset: Mapping[str, Any] | None = None, **values: Any) -> Any:
    """A new row of ``source``'s model carrying its columns (:func:`_carried`),
    with ``reset`` and ``values`` set on top. ``source`` is loaded."""
    reset = reset or {}
    model = type(source)
    carried = {
        c: deepcopy(getattr(source, c)) for c in _carried(model.__table__, reset)
    }
    return model(**{**carried, **reset, **values})


async def _made(session: AsyncSession, source: Any, columns: Mapping[str, Any]) -> Any:
    """A new row of ``source``'s table holding ``columns``, written: a model's
    instance, or a tool plug-in's row."""
    if isinstance(source, ToolRow):
        row_id = await plugin_tool_rows.insert(session, source.table, columns)
        return ToolRow(source.table, {**columns, "id": row_id})
    copy = type(source)(**columns)
    session.add(copy)
    await session.flush()
    return copy


async def _record_references(session: AsyncSession, rows: Sequence[Any]) -> None:
    """Record what the copies' own text points at: a model's body
    (``content_references.BODY_COLUMNS``), or a tool plug-in's row's text
    fields."""
    if not rows:
        return
    tools = routed_tools(session)
    if isinstance(rows[0], ToolRow):
        kind = tools.table_kinds[rows[0].table.name]
        texts = [column.name for column in text_columns(rows[0].table)]

        def body(row: Any) -> Any:
            return content_references.texts_body(row.values[t] for t in texts)

    else:
        found = next(
            (
                (kind, column)
                for kind, (model, column) in content_references.BODY_COLUMNS.items()
                if type(rows[0]) is model
            ),
            None,
        )
        if found is None:
            return
        kind, column = found

        def body(row: Any) -> Any:
            return getattr(row, column)

    author_id = require_actor_context(session).user_id
    for row in rows:
        if text := body(row):
            await content_references.sync_for_entity(
                session,
                Endpoint.of(tools, kind, row.id),
                body=text,
                author_id=author_id,
            )


async def _copy_extras(
    session: AsyncSession, pairs: Sequence[tuple[Any, Any]], *, beside: bool
) -> None:
    """The tags, links and text references of rows copied, of one table at a
    time, and their property values when the copy stays in its initiative."""
    if not pairs:
        return
    source = pairs[0][0]
    tools = routed_tools(session)
    kind = tools.table_kinds.get(table_of(source).name)
    copies = {source.id: copy.id for source, copy in pairs}
    spec = tags_service.tag_links(tools).get(kind or "")
    if spec is not None:
        await tags_service.copy_entity_tags(session, spec, copies, beside=beside)
        await relationships.copy_links(session, spec.kind, copies)
    await _record_references(session, [copy for _, copy in pairs])
    # Definitions belong to an initiative, so values only go where they apply.
    if beside and (
        isinstance(source, ToolRow)
        or type(source) in properties_service.PROPERTY_LINKS_BY_MODEL
    ):
        await properties_service.copy_values(session, source, copies)


async def _copy_children(
    session: AsyncSession,
    sources: Sequence[Any],
    *,
    beside: bool,
    values: Callable[[Any], Mapping[str, Any]],
    reset: Mapping[str, Any] | None = None,
) -> list[tuple[Any, Any]]:
    """Clone ``sources``, rows inside a tool, with ``values(source)`` set on
    each, then copy their tags and properties; returns the pairs."""
    if sources and type(sources[0]) in resource_access.SUB_TOOLS:
        resets = resource_access.SUB_TOOLS[type(sources[0])].copy_resets
        reset = {**resets, **(reset or {})}
    pairs = [(source, _clone(source, reset, **values(source))) for source in sources]
    session.add_all(clone for _, clone in pairs)
    await session.flush()
    await _copy_extras(session, pairs, beside=beside)
    return pairs


async def load_source(
    session: AsyncSession,
    tool: Tool,
    source_id: int,
    user: User | None,
    actor: ActorContext,
) -> Any:
    """The row to copy, once the caller may copy it. Read is enough for a
    template, which is made to be copied; anything else asks for write, so a
    copy is never a quiet fork of somebody else's work."""
    source = await resource_access.load_authorized(
        session, tool, source_id, user, actor
    )
    if not getattr(source, "is_template", False):
        resource_access.authorize(tool, source, user, access="write", context=actor)
    return source


def _named(source: Any, name: str | None, *, beside: bool, sigils: bool) -> str:
    """What a copy of ``source`` is called: ``name`` where given, beside its
    source "<name> (Copy)", and elsewhere its source's name. A name carrying
    the reserved sigils is refused unless the tool's names may (``sigils``)."""
    name = (name or "").strip() or (
        copy_name(source.name, _length(table_of(source), "name"))
        if beside
        else source.name
    )
    if not sigils and RESERVED_SIGILS.intersection(name):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=CommonMessages.RESERVED_SIGIL_IN_NAME,
        )
    return name


async def duplicate(
    session: AsyncSession,
    tool: Tool | ToolRecord,
    source: Any,
    *,
    initiative_id: int | None,
    name: str | None,
    user: User | None,
    actor: ActorContext,
    payload: Any,
    values: Mapping[str, Any] | None = None,
    grants: list[ResourceGrantSchema] | None = None,
    in_its_folder: bool = True,
) -> Any:
    """Copy ``source`` into ``initiative_id`` (its own when ``None``), held to
    what a create there is held to. A row of the whole community copied
    beside itself stays in the community: the tool's community job makes it,
    and the plug-in that holds them owns it. Beside its source the copy is
    called "<name> (Copy)" unless ``name`` is given; elsewhere it keeps the
    name, unless the source's initiative keeps its content in, which refuses
    it.
    ``source`` is a tool's model instance, or a tool plug-in's tool's row.

    ``values`` overrides carried columns (a project made from a template takes
    its own dates), ``grants`` replaces the source's sharing, and a copy beside
    its source goes in its folder unless ``in_its_folder`` is false. Raises
    ``StorageQuotaExceededError`` when its files do not fit. The caller
    commits.
    """
    copier = TOOL_COPIERS.get(tool, _INSTALLED)
    table = table_of(source)
    initiative_id = initiative_id or source.initiative_id
    beside = initiative_id == source.initiative_id
    await resource_access.require_stays_in(session, source.initiative_id, initiative_id)
    holder: int | None = None
    if initiative_id is None and not isinstance(actor, InstallContext):
        # The job and a plug-in to hold it, as a create asks; the copy goes to
        # the install that holds its source.
        mounting = await guild_plugins_service.community_holder(session, actor, tool)
        owner = await ownership_service.current_owner(
            session, tool=tool, resource_id=source.id
        )
        holder = (
            owner.plugin_install_id
            if owner is not None and owner.plugin_install_id is not None
            else mounting.id
        )
    else:
        await resource_access.prepare_create(session, tool, initiative_id, user, actor)
    name = _named(source, name, beside=beside, sigils=copier.name_takes_sigils)
    # A copy goes in the folder its source is in, and nowhere else's.
    folder_id = (
        await folders_service.folder_of(session, tool, source.id)
        if in_its_folder and beside and tool in FOLDER_TOOLS
        else None
    )
    if copier.name_taken is not None:
        await ensure_name_free(
            session,
            File.name,
            name,
            *folders_service.beside(initiative_id, folder_id),
            detail=copier.name_taken,
        )

    columns = _carried(table, copier.reset)
    if not isinstance(source, ToolRow):
        # Deferred columns (a file's body) are read too.
        await session.refresh(source, columns)
    copy = await _made(
        session,
        source,
        {
            **{column: deepcopy(getattr(source, column)) for column in columns},
            **copier.reset,
            **(values or {}),
            "name": name,
            "initiative_id": initiative_id,
        },
    )
    if grants is None:
        held = await grants_of(session, tool.value, [source.id])
        grants = resource_access.duplicate_sharing(
            held.get(source.id, []), beside=beside
        )
    if holder is None:
        await resource_access.grant_initial_sharing(
            session,
            actor,
            tool,
            user=user,
            resource_id=copy.id,
            initiative_id=initiative_id,
            payload=payload,
            grants=grants,
        )
    else:
        await ownership_service.give_to_install(
            session,
            tool,
            copy,
            install_id=holder,
            guild_id=actor.guild_id,
            grants=grants,
            actor_user_id=actor.user_id,
        )
    # Everything inside is reached through the copy, so its sharing lands first.
    await session.flush()

    rows = (
        list(await copier.contents(session, source, copy, actor))
        if copier.contents
        else []
    )
    await _copy_extras(session, [(source, copy)], beside=beside)
    await properties_service.copy_own(
        session, tool.value, source.id, copy, beside=beside
    )
    if isinstance(tool, Tool):
        await folders_service.place_new(
            session, tool, copy.id, initiative_id, folder_id
        )
    # Files kept for another initiative are copied for the copy's.
    await attachments_service.claim_uploads(session, copy, *rows)
    return copy


async def _copy_rows(
    session: AsyncSession,
    located: Located,
    sources: Sequence[ToolRow],
    *,
    beside: bool,
    values: Mapping[str, Any],
) -> list[tuple[ToolRow, ToolRow]]:
    """Copy ``sources``, rows of a tool plug-in's ``located`` table, with
    ``values`` set on each, as :func:`_copy_children` copies a model's, and
    the items under each under its copy; returns the pairs."""
    columns = _carried(located.table)
    pairs = [
        (
            source,
            await _made(
                session,
                source,
                {**{c: deepcopy(source.values[c]) for c in columns}, **values},
            ),
        )
        for source in sources
    ]
    await _copy_extras(session, pairs, beside=beside)
    for source, copy in pairs:
        await _copy_items(session, located, source.id, copy.id, beside=beside)
    return pairs


async def _copy_items(
    session: AsyncSession,
    located: Located,
    source_id: int,
    copy_id: int,
    *,
    beside: bool,
) -> None:
    """Copy the items directly under ``source_id``, a row of a tool plug-in's
    ``located`` table, to sit under ``copy_id``, and theirs under theirs."""
    tools = routed_tools(session)
    for child in plugin_tool_rows.children(located, tools):
        await _copy_rows(
            session,
            child,
            await plugin_tool_rows.rows_under(session, child, tools, source_id),
            beside=beside,
            values={cast(str, plugin_tool_rows.parent_column(child)): copy_id},
        )


async def _installed_contents(
    session: AsyncSession, source: ToolRow, copy: ToolRow, actor: ActorContext
) -> list[Any]:
    """The items under a tool plug-in's tool's row, and its properties."""
    tools = routed_tools(session)
    located = plugin_tool_rows.located_kind(tools, tools.table_kinds[source.table.name])
    if located.kind in tools.item_property_owners:
        await properties_service.copy_owned(session, located.kind, source.id, copy)
    await _copy_items(
        session, located, source.id, copy.id, beside=_beside(source, copy)
    )
    return []


async def duplicate_item(
    session: AsyncSession, located: Located, source: ToolRow, *, name: str | None
) -> ToolRow:
    """Copy ``source``, an item of a tool plug-in's tool, beside itself as
    "<name> (Copy)" unless ``name`` is given, with the items under it, as
    :func:`duplicate_child` copies a built-in tool's. The caller commits."""
    parent = cast(str, plugin_tool_rows.parent_column(located))
    ((_, copy),) = await _copy_rows(
        session,
        located,
        [source],
        beside=True,
        values={
            parent: source.values[parent],
            "name": _named(source, name, beside=True, sigils=False),
        },
    )
    return copy


async def _project_contents(
    session: AsyncSession, source: Project, copy: Project, actor: ActorContext
) -> list[Task]:
    status_mapping = await task_statuses_service.clone_statuses(
        session, source_project_id=source.id, target_project_id=copy.id
    )
    type_mapping = await task_types_service.clone_types(
        session, source_project_id=source.id, target_project_id=copy.id
    )
    # A copy has what its source has; these only repair a source found with
    # none, where no one's language is in question.
    locale = task_statuses_service.REPAIR_LOCALE
    statuses = await task_statuses_service.ensure_default_statuses(
        session, copy.id, locale=locale
    )
    types = await task_types_service.ensure_default_types(
        session, copy.id, locale=locale
    )
    owned = await properties_service.copy_owned(
        session, Tool.project.value, source.id, copy
    )
    # A plug-in's copy has the shipped layouts: they are the initiative's own
    # drawing of its tools, which plug-ins do not read.
    if not isinstance(actor, InstallContext):
        await tool_layouts_service.copy_layouts(
            session,
            tool_layouts_service.Target(Tool.project, source.id, source.initiative_id),
            tool_layouts_service.Target(Tool.project, copy.id, copy.initiative_id),
            status_mapping=status_mapping,
            type_mapping=type_mapping,
            fields=owned,
        )
    return await task_creation.copy_project_tasks(
        session,
        source,
        copy,
        status_mapping=status_mapping,
        fallback_status_ids={status.category: status.id for status in statuses},
        type_mapping=type_mapping,
        fallback_type_id=next(t.id for t in types if t.is_default),
    )


async def _announce_project(session: AsyncSession, project_id: int, user: User) -> None:
    project = await project_grants.get_project_hydrated(session, project_id)
    await notifications_service.notify_project_added(session, project, user)


def _beside(source: Any, copy: Any) -> bool:
    return source.initiative_id == copy.initiative_id


async def _post_contents(
    session: AsyncSession, source: Post, copy: Post, actor: ActorContext
) -> list[Any]:
    """The post's poll, with its options and none of the votes. Its deadline
    is copied as written; publishing the draft opens a poll whose deadline
    has passed by then."""
    for poll in (
        await session.exec(select(PostPoll).where(PostPoll.post_id == source.id))
    ).all():
        ((_, clone),) = await _copy_children(
            session, [poll], beside=False, values=lambda _: {"post_id": copy.id}
        )
        options = (
            await session.exec(
                select(PostPollOption).where(PostPollOption.poll_id == poll.id)
            )
        ).all()
        await _copy_children(
            session,
            options,
            beside=False,
            values=lambda _, clone=clone: {"poll_id": clone.id},
        )
    return []


async def _copy_events(
    session: AsyncSession,
    events: Sequence[CalendarEvent],
    *,
    beside: bool,
    values: Callable[[Any], Mapping[str, Any]],
    people: Collection[int] | None = None,
) -> list[tuple[Any, Any]]:
    """Copy ``events``, each series among them with the occurrences changed on
    their own, and their invitees (those in ``people`` when it is given),
    whose answers start over."""
    pairs = await _copy_children(session, events, beside=beside, values=values)
    series = {source.id: clone for source, clone in pairs if clone.recurrence}
    changed = (
        await session.exec(
            select(CalendarEvent).where(ids_in(CalendarEvent.series_id, series))
        )
    ).all()
    pairs += await _copy_children(
        session,
        changed,
        beside=beside,
        values=lambda event: {
            "calendar_id": series[event.series_id].calendar_id,
            "series_id": series[event.series_id].id,
        },
    )
    clones = {source.id: clone.id for source, clone in pairs}
    attendees = (
        await session.exec(
            select(CalendarEventAttendee).where(
                ids_in(CalendarEventAttendee.calendar_event_id, clones)
            )
        )
    ).all()
    session.add_all(
        CalendarEventAttendee(
            calendar_event_id=clones[attendee.calendar_event_id],
            user_id=attendee.user_id,
        )
        for attendee in attendees
        if people is None or attendee.user_id in people
    )
    return pairs


async def _calendar_contents(
    session: AsyncSession, source: Calendar, copy: Calendar, actor: ActorContext
) -> list[CalendarEvent]:
    await properties_service.copy_owned(session, Tool.calendar.value, source.id, copy)
    events = (
        await session.exec(
            select(CalendarEvent).where(
                CalendarEvent.calendar_id == source.id,
                CalendarEvent.series_id.is_(None),
            )
        )
    ).all()
    pairs = await _copy_events(
        session,
        events,
        beside=_beside(source, copy),
        values=lambda _: {"calendar_id": copy.id},
    )
    return [clone for _, clone in pairs]


async def _wiki_contents(
    session: AsyncSession, source: Wiki, copy: Wiki, actor: ActorContext
) -> list[WikiPage]:
    """Its published pages, each under its nearest published ancestor, with
    the borrowed files filed the same way, and the home and template pages
    pointed at their copies. Drafts stay behind."""
    await properties_service.copy_owned(session, Tool.wiki.value, source.id, copy)
    pages = (
        await session.exec(select(WikiPage).where(WikiPage.wiki_id == source.id))
    ).all()
    parent_of = {page.id: page.parent_page_id for page in pages}
    published = [page for page in pages if not page.is_draft]
    pairs = await _copy_children(
        session,
        published,
        beside=_beside(source, copy),
        values=lambda _: {"wiki_id": copy.id},
    )
    clones = {page.id: clone.id for page, clone in pairs}

    def placed_under(page_id: int | None) -> int | None:
        while page_id is not None and page_id not in clones:
            page_id = parent_of.get(page_id)
        return clones.get(page_id) if page_id is not None else None

    for page, clone in pairs:
        clone.parent_page_id = placed_under(page.parent_page_id)
    copy.file_positions = {}
    for key in source.file_positions or {}:
        wikis_service.place_file(
            copy,
            key,
            parent_page_id=placed_under(wikis_service.file_parent(source, key)),
            position=wikis_service.file_position(source, key),
        )
    copy.home_page_id = clones.get(source.home_page_id)
    copy.template_page_id = clones.get(source.template_page_id)
    return [clone for _, clone in pairs]


async def _form_contents(
    session: AsyncSession, source: Form, copy: Form, actor: ActorContext
) -> list[FormVersion]:
    """Its questions as the copy's draft: the current version's, or the
    draft's before the first Publish. Its responses stay behind."""
    assert source.id is not None
    from_version = await forms_service.current_version_or_none(
        session, source.id
    ) or await forms_service.draft_of(session, source.id)
    return [await forms_service.start_draft(session, copy, from_version)]


def _length(table: Any, column: str) -> int | None:
    return getattr(table.c[column].type, "length", None)


def copied_name(source: Any) -> str:
    """What a copy of ``source``, a row inside a tool, is called beside it."""
    column = resource_access.SUB_TOOLS[type(source)].name
    return copy_name(getattr(source, column), _length(table_of(source), column))


async def duplicate_child(session: AsyncSession, source: Any, **values: Any) -> Any:
    """Copy ``source``, a row inside a tool, beside itself as "<name> (Copy)",
    with its tags, links, text references, property values and files.
    ``values`` sets what its sub-tool decides: where the copy sits, and whom
    it names. The caller commits."""
    parent = resource_access.parent_column(type(source))
    ((_, copy),) = await _copy_children(
        session,
        [source],
        beside=True,
        values=lambda _: {
            parent: getattr(source, parent),
            resource_access.SUB_TOOLS[type(source)].name: copied_name(source),
            **values,
        },
    )
    await attachments_service.claim_uploads(session, copy)
    return copy


async def duplicate_event(
    session: AsyncSession,
    event: CalendarEvent,
    calendar: Calendar,
    at: datetime | None = None,
) -> CalendarEvent:
    """Copy ``event``, in ``calendar``, beside itself as "<title> (Copy)",
    with its invitees who can open the calendar. A series takes the
    occurrences changed on their own, which keep following its title where
    they did; one changed occurrence, or the series' occurrence at ``at``,
    becomes an event of its own. The caller commits."""
    alone: dict[str, Any] = (
        {"original_start": None, "overridden_fields": []}
        if event.series_id is not None
        else {}
    )
    if at is not None:
        at = occurrences_service.require_occurrence(event, at)
        changed = (
            await session.exec(
                select(CalendarEvent).where(
                    CalendarEvent.series_id == event.id,
                    CalendarEvent.original_start == at,
                )
            )
        ).one_or_none()
        if changed is not None:
            return await duplicate_event(session, changed, calendar)
        alone = {
            "start_at": at,
            "end_at": at + (event.end_at - event.start_at),
            "recurrence": None,
            "recurrence_shift": 0,
            "recurrence_until": None,
        }
    invited = (
        await session.exec(
            select(CalendarEventAttendee.user_id)
            .join(CalendarEvent)
            .where(
                or_(CalendarEvent.id == event.id, CalendarEvent.series_id == event.id)
            )
        )
    ).all()
    people = await named_people.readers(
        session, named_people.Governing.of(Tool.calendar, calendar), invited
    )
    ((_, copy), *_rest) = await _copy_events(
        session,
        [event],
        beside=True,
        values=lambda _: {
            "calendar_id": event.calendar_id,
            "title": copied_name(event),
            **alone,
        },
        people=people,
    )
    if copy.recurrence:
        await occurrences_service.follow(session, copy, {"title"})
    await attachments_service.claim_uploads(session, copy)
    return copy


#: A tool plug-in's tool's: the items under its row.
_INSTALLED = ToolCopier(contents=_installed_contents)

TOOL_COPIERS: dict[Tool, ToolCopier] = {
    Tool.project: ToolCopier(
        copies=frozenset({Task}),
        contents=_project_contents,
        reset={"is_template": False},
        announce=_announce_project,
    ),
    Tool.file: ToolCopier(
        contents=files_service.copy_contents,
        reset={"is_template": False, "yjs_state": None, "yjs_updated_at": None},
        name_taken=FileMessages.NAME_ALREADY_EXISTS,
        name_takes_sigils=True,
    ),
    Tool.dashboard: ToolCopier(),
    Tool.calendar: ToolCopier(
        copies=frozenset({CalendarEvent}), contents=_calendar_contents
    ),
    Tool.wiki: ToolCopier(copies=frozenset({WikiPage}), contents=_wiki_contents),
    Tool.contact: ToolCopier(),
    # A copy of a form asks its questions in a draft, to publish when ready.
    Tool.form: ToolCopier(
        copies=frozenset({FormVersion}),
        # Its responses are people's answers to the original.
        leaves=frozenset({FormResponse}),
        contents=_form_contents,
        reset={"counts_from_version": 1},
    ),
    # A copy of a notice is a draft: not published, scheduled or pinned.
    Tool.post: ToolCopier(
        contents=_post_contents,
        reset={
            "published_at": None,
            "scheduled_for": None,
            "pinned_at": None,
            "pinned_by": None,
            "pin_expires_at": None,
        },
    ),
}
