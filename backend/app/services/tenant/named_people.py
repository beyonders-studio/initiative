"""Who may be named on a piece of content.

A task's assignees, an event's attendees and a person-valued property all name
somebody on a row that lives inside a tool. Whoever is named must be able to
open that tool's row: the rule is the same for all of them, and it is asked
here.

"Able to open" is the database's own answer for that person, restated for a
person other than the one asking. The policies read the requester's standing,
so they cannot answer about somebody else; this spells the same gates over the
tables the standing is computed from:

- the account is in the community and not absent (suspended, or leaving);
- a community admin opens everything;
- anyone else, for a row of an initiative: they are its member, the tool is
  switched on there, their role lets them view the tool, and the row's sharing
  reaches them (a grant naming them, their role, or every member) or their role
  sees past sharing;
- for a row of the community itself (a guild calendar): its sharing reaches
  them.

``named_people_test`` holds this to what the database answers when the person
opens the row themselves.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, Callable, Iterable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import Select, Table, and_, exists, false, func, or_, true, tuple_
from sqlalchemy import delete as sa_delete
from sqlalchemy import select as sa_select
from sqlalchemy import update as sa_update
from sqlalchemy.orm import aliased
from sqlalchemy.sql.elements import ColumnElement
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.messages import CommonMessages
from app.core.tool_set import ToolRecord
from app.core.tools import Tool
from app.db import cohorts
from app.db.query import ids_in
from app.db.request_context import SystemGuild
from app.db.session import (
    guild_context,
    install_context,
    routed_guild_id,
    session_tools,
    set_rls_context,
)
from app.models.platform.guild import GUILD_LADDER, CommunityRole, GuildMembership
from app.models.platform.user_profile_view import MemberProfile
from app.models.tenant.calendar_event import CalendarEvent, CalendarEventAttendee
from app.models.tenant.initiative import (
    Initiative,
    InitiativeMember,
    InitiativeRoleModel,
    InitiativeRule,
)
from app.models.tenant.property import PropertyDefinition, PropertyType, PropertyValue
from app.models.tenant.resource_grant import ResourceGrant
from app.models.tenant.tag import Tag, TagValue
from app.models.tenant.task import Task, TaskApproval, TaskAssignee
from app.services.membership import live_membership_clause
from app.services.platform.users import guild_members, visible_to_other_people
from app.services.tenant.initiative_tools import member_permission_sql, tool_on_sql

_ADMIN_RUNGS = [rung for rung in GUILD_LADDER if rung.reaches(CommunityRole.admin)]


@dataclass(frozen=True)
class Governing:
    """The tool row whose sharing decides who may be named on content inside
    it: a task's project, an event's calendar, a file itself.

    Content no sharing governs, a collection, is opened by whoever can open
    one of its files: ``resource_id`` is None and ``resource_ids`` selects
    those files."""

    tool: Tool | ToolRecord
    resource_id: int | None
    initiative_id: int | None
    resource_ids: Any = None

    @classmethod
    def of(cls, tool: Tool | ToolRecord, row: Any) -> Governing:
        return cls(tool, row.id, row.initiative_id)

    @classmethod
    def of_collection(cls, row: Any) -> Governing:
        """Whoever can open a file in the collection that is not in the
        trash."""
        from app.models.tenant.collection import CollectionFile
        from app.models.tenant.file import File

        files = (
            select(CollectionFile.file_id)
            .join(File, File.id == CollectionFile.file_id)
            .where(CollectionFile.collection_id == row.id, File.deleted_at.is_(None))
        )
        return cls(Tool.file, None, row.initiative_id, resource_ids=files)

    def governs(self, column: Any) -> ColumnElement[bool]:
        """Whether a resource id column names the governing row, or one of
        them."""
        if self.resource_ids is not None:
            return column.in_(self.resource_ids)
        return column == self.resource_id


async def governing_of(
    session: AsyncSession, ref: tuple[str, int]
) -> tuple[Tool | ToolRecord, Any] | None:
    """The tool, and its row's ``id`` and ``initiative_id``, that governs
    ``ref`` (a task's project, a page's wiki, a tool itself, a tool plug-in's
    item's tool), read on ``session``, or ``None`` where the session cannot
    reach it or the tool's row is in the trash. The hops come from the community's tool set, so no caller names
    a tool. A built-in tool is named by its ``Tool``, an installed one by its
    record."""
    from sqlalchemy import column as sa_column
    from sqlalchemy import table as sa_table

    from app.db.initiative_rls import entity_tables, governing_walk, paths_for

    tools = await session_tools(session)
    kind, entity_id = ref
    table = entity_tables(tools)[kind]
    walk = governing_walk(table, paths_for(tools))
    if walk is None:
        raise ValueError(f"no tool governs {kind!r}")
    record, hops = walk
    row_id: int | None = entity_id
    for column, parent in hops:
        step = sa_table(table, sa_column("id"), sa_column(column))
        row_id = (
            await session.exec(select(step.c[column]).where(step.c.id == row_id))
        ).one_or_none()
        if row_id is None:
            return None
        table = parent
    own = record.table
    row = (
        await session.exec(
            sa_select(own.c.id, own.c.initiative_id).where(
                own.c.id == row_id, own.c.deleted_at.is_(None)
            )
        )
    ).one_or_none()
    if row is None:
        return None
    return (record if record.installed else Tool(record.kind)), row


def _grant_reaches(
    governing: Governing, user_id: Any, guest: ColumnElement[bool], *outer: Any
) -> ColumnElement[bool]:
    """A grant on the row that reaches ``user_id``: naming them, on a role
    they hold, or shared with every member of an initiative they are in (or of
    the community, on a row that belongs to none, unless ``guest``)."""
    im = aliased(InitiativeMember)
    held = sa_select(im.role_id).where(im.user_id == user_id).correlate(*outer)
    joined = sa_select(im.initiative_id).where(im.user_id == user_id).correlate(*outer)
    return (
        exists()
        .where(
            ResourceGrant.resource_type == governing.tool.value,
            governing.governs(ResourceGrant.resource_id),
            or_(
                ResourceGrant.user_id == user_id,
                ResourceGrant.role_id.in_(held),
                and_(
                    ResourceGrant.all_initiative_members.is_(True),
                    or_(
                        and_(ResourceGrant.initiative_id.is_(None), ~guest),
                        ResourceGrant.initiative_id.in_(joined),
                    ),
                ),
            ),
        )
        .correlate(*outer)
    )


def readers_of(governing: Governing, guild_id: int) -> Select:
    """The ids of everyone who can open the governing row, as a subquery."""
    tool = governing.tool
    gm = aliased(GuildMembership)
    present = (
        exists()
        .where(
            MemberProfile.id == gm.user_id,
            visible_to_other_people(MemberProfile.status),
        )
        .correlate(gm)
    )
    guest = gm.role == CommunityRole.guest
    if governing.initiative_id is None:
        reached = _grant_reaches(governing, gm.user_id, guest, gm)
    else:
        im = aliased(InitiativeMember)
        role = aliased(InitiativeRoleModel)
        default = true() if tool.spec.on_by_default else false()

        def role_says(enabled: bool) -> ColumnElement[bool]:
            return (
                exists()
                .where(
                    InitiativeRule.initiative_role_id == im.role_id,
                    InitiativeRule.install_id.is_(None),
                    InitiativeRule.key == tool.view_permission,
                    InitiativeRule.enabled.is_(enabled),
                )
                .correlate(im)
            )

        reached = exists(
            sa_select(1)
            .select_from(im)
            .join(Initiative, Initiative.id == im.initiative_id)
            .outerjoin(role, role.id == im.role_id)
            .where(
                im.initiative_id == governing.initiative_id,
                im.user_id == gm.user_id,
                tool_on_sql(tool),
                or_(
                    role.is_manager.is_(True),
                    func.coalesce(
                        member_permission_sql(role, tool.view_permission),
                        or_(role_says(True), and_(default, ~role_says(False))),
                    ),
                ),
                or_(
                    role.override_share_restrictions.is_(True),
                    _grant_reaches(governing, gm.user_id, guest, gm, im),
                ),
            )
            .correlate(gm)
        )
        # A guest given the row itself, in an initiative they are not in.
        given = (
            exists()
            .where(
                ResourceGrant.resource_type == tool.value,
                governing.governs(ResourceGrant.resource_id),
                ResourceGrant.user_id == gm.user_id,
            )
            .correlate(gm)
        )
        enabled = exists().where(
            Initiative.id == governing.initiative_id,
            tool_on_sql(tool),
        )
        reached = or_(reached, and_(guest, given, enabled))
    return sa_select(gm.user_id).where(
        gm.guild_id == guild_id,
        live_membership_clause(gm),
        present,
        or_(gm.role.in_(_ADMIN_RUNGS), reached),
    )


@asynccontextmanager
async def roster_session(
    session: AsyncSession, *, whole: bool = False
) -> AsyncGenerator[AsyncSession]:
    """Where the routed community's roster is read for ``session``'s request.

    The request's own session for a person, so a row it has just made is seen.
    An installed plug-in's role reads as much of the roster as its scopes allow,
    and who can open something is not its scopes' to say, so its requests are
    answered by the community's own read instead, as
    :mod:`app.services.reachability` does.

    A guest reads only their own place in the roster, which is what they may
    name. ``whole`` is for who a notice reaches, which is the community's to
    say whoever acted, so a guest's request reads that on the community's own
    read too.
    """
    context = guild_context(session)
    if install_context(session) is None and not (whole and context and context.guest):
        # What the request has written, the sharing of a row it has just made
        # among it, is read with it: its sessions don't flush on their own.
        await session.flush()
        yield session
        return
    guild_id = routed_guild_id(session)
    async with cohorts.system_session(guild_id) as probe, probe.begin():
        await set_rls_context(probe, SystemGuild(guild_id))
        yield probe


async def readers(
    session: AsyncSession, governing: Governing, user_ids: Iterable[int]
) -> set[int]:
    """Those of ``user_ids`` who can open the governing row, read on
    :func:`roster_session`."""
    ids = sorted(set(user_ids))
    if not ids:
        return set()
    guild_id = routed_guild_id(session)
    if guild_id is None:
        raise RuntimeError("people are named on content inside a community")
    stmt = select(MemberProfile.id).where(
        ids_in(MemberProfile.id, ids),
        MemberProfile.id.in_(readers_of(governing, guild_id)),
    )
    async with roster_session(session) as reader:
        return set((await reader.exec(stmt)).all())


async def members(session: AsyncSession, user_ids: Iterable[int]) -> set[int]:
    """Those of ``user_ids`` in the routed community, its guests among them
    while they are in, read on :func:`roster_session`: who a link may name."""
    ids = sorted(set(user_ids))
    guild_id = routed_guild_id(session)
    if not ids or guild_id is None:
        return set()
    stmt = guild_members(
        select(MemberProfile.id).where(ids_in(MemberProfile.id, ids)),
        guild_id=guild_id,
        guests=True,
    )
    async with roster_session(session) as reader:
        return set((await reader.exec(stmt)).all())


async def require_readers(
    session: AsyncSession, governing: Governing, user_ids: Iterable[int]
) -> None:
    """Refuse (422 ``PERSON_CANNOT_READ``) unless everyone in ``user_ids`` can
    open the governing row."""
    wanted = set(user_ids)
    if wanted - await readers(session, governing, wanted):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=CommonMessages.PERSON_CANNOT_READ,
        )


# --- Where content names somebody --------------------------------------------


@dataclass(frozen=True)
class PersonRef:
    """A column naming a person on content inside a tool. ``within`` picks the
    rows inside one governing row; ``clears`` empties the column rather than
    deleting the row, where the row is more than the name (a property
    value)."""

    column: Any
    within: Callable[[int], ColumnElement[bool]]
    clears: bool = False


#: Every person column, by the tool whose sharing decides who it may name —
#: beside a person-valued property, which :func:`person_refs` adds for every
#: tool from the properties seam.
PERSON_REFS: dict[str, tuple[PersonRef, ...]] = {
    Tool.project: (
        PersonRef(
            TaskAssignee.user_id,
            lambda pid: TaskAssignee.task_id.in_(
                sa_select(Task.id).where(Task.project_id == pid)
            ),
        ),
        # An approval outlives its approver, and holds the task until somebody
        # asks another.
        PersonRef(
            TaskApproval.user_id,
            lambda pid: TaskApproval.task_id.in_(
                sa_select(Task.id).where(Task.project_id == pid)
            ),
            clears=True,
        ),
    ),
    Tool.calendar: (
        PersonRef(
            CalendarEventAttendee.user_id,
            lambda cid: CalendarEventAttendee.calendar_event_id.in_(
                sa_select(CalendarEvent.id).where(CalendarEvent.calendar_id == cid)
            ),
        ),
    ),
}


#: Where people are named in a value: a property's, and a tag's.
_VALUES: tuple[type[PropertyValue | TagValue], ...] = (PropertyValue, TagValue)

#: A value that names a person, rather than a signature, which records who
#: signed and keeps them, in each of :data:`_VALUES`.
_NAMING: dict[Any, ColumnElement[bool]] = {
    PropertyValue: PropertyValue.property_id.not_in(
        sa_select(PropertyDefinition.id).where(
            PropertyDefinition.type == PropertyType.signature
        )
    ),
    TagValue: TagValue.tag_id.not_in(
        sa_select(Tag.id).where(Tag.type == PropertyType.signature)
    ),
}


def _inside(tool: ToolRecord, table: Table) -> Callable[[int], Select]:
    """The ids of ``table``'s rows inside one row of the installed ``tool``:
    its own table's row, or the items reaching it along their keys."""
    from app.core.tool_set import ToolSet
    from app.db.initiative_rls import item_path
    from app.db.tool_rows import joined_up

    hops = () if table is tool.table else item_path(tool, table).dac.via
    joined, here = joined_up(table, hops, ToolSet((tool,)))
    return lambda gid: sa_select(table.c.id).select_from(joined).where(here.c.id == gid)


def _installed_refs(tool: ToolRecord) -> tuple[PersonRef, ...]:
    """Every person an installed ``tool``'s rows name: its declared person
    fields, and a person-valued property on its own row or an item."""
    tables = {table.name: table for table in (tool.table, *tool.items)}
    inside = {name: _inside(tool, table) for name, table in tables.items()}
    kinds = ((tool.kind, tool.table.name), *((k.value, k.table) for k in tool.children))

    def value_within(model: Any) -> Callable[[int], ColumnElement[bool]]:
        return lambda gid: (
            _NAMING[model]
            & or_(
                *(
                    and_(
                        model.entity_type == kind,
                        model.entity_id.in_(inside[name](gid)),
                    )
                    for kind, name in kinds
                )
            )
        )

    return (
        *(
            PersonRef(
                column,
                lambda gid, table=table: table.c.id.in_(inside[table.name](gid)),
                clears=True,
            )
            for table in tables.values()
            for column in table.c
            if column.info.get("field") == "user_reference"
        ),
        *(
            PersonRef(model.value_user_id, value_within(model), clears=True)
            for model in _VALUES
        ),
    )


def _value_refs(tool: Tool | ToolRecord) -> tuple[PersonRef, ...]:
    """A person-valued property or tag on anything ``tool`` governs: the tool
    row itself and every sub-tool row inside it, read from the properties
    seam. A collection is governed by no one row, so it is not among them."""
    from app.services.tenant.properties import PROPERTY_LINKS

    specs = [
        spec
        for spec in PROPERTY_LINKS.values()
        if spec.tool == tool.value and spec.shared
    ]
    if not specs:
        return ()

    def within(model: Any) -> Callable[[int], ColumnElement[bool]]:
        return lambda gid: (
            _NAMING[model]
            & or_(
                *(
                    and_(
                        model.entity_type == spec.target,
                        model.entity_id == gid
                        if spec.via is None
                        else model.entity_id.in_(
                            sa_select(spec.model.id).where(
                                getattr(spec.model, spec.via) == gid
                            )
                        ),
                    )
                    for spec in specs
                )
            )
        )

    return tuple(
        PersonRef(model.value_user_id, within(model), clears=True) for model in _VALUES
    )


def person_refs(tool: Tool | ToolRecord) -> tuple[PersonRef, ...]:
    """Every person column on content inside ``tool``'s rows."""
    if isinstance(tool, ToolRecord) and tool.installed:
        return _installed_refs(tool)
    return (*PERSON_REFS.get(tool.value, ()), *_value_refs(tool))


async def named_on(session: AsyncSession, governing: Governing) -> set[int]:
    """Everyone the content inside the governing row names."""
    named: set[int] = set()
    for ref in person_refs(governing.tool):
        named.update(
            (
                await session.exec(
                    select(ref.column)
                    .where(ref.within(governing.resource_id), ref.column.is_not(None))
                    .distinct()
                )
            ).all()
        )
    return named


async def sweep_collections(
    session: AsyncSession, collections: Iterable[Any]
) -> set[int]:
    """Take everyone who can open no file in a collection off its values, its
    properties' and its tags', and answer who that was. A collection is governed by its files rather than one
    row (:meth:`Governing.of_collection`), so the whole set is read at once."""
    from app.models.tenant.collection import Collection
    from app.services.tenant.properties import link_for

    rows = list(collections)
    if not rows:
        return set()
    guild_id = routed_guild_id(session)
    if guild_id is None:
        raise RuntimeError("people are named on content inside a community")
    swept: set[int] = set()
    for model in _VALUES:
        on = (model.entity_type == link_for(Collection).target) & _NAMING[model]
        unreadable = or_(
            *(
                and_(
                    model.entity_id == row.id,
                    model.value_user_id.not_in(
                        readers_of(Governing.of_collection(row), guild_id)
                    ),
                )
                for row in rows
            )
        )
        async with roster_session(session) as reader:
            gone = (
                await reader.exec(
                    select(model.entity_id, model.value_user_id).where(
                        on, model.value_user_id.is_not(None), unreadable
                    )
                )
            ).all()
        if gone:
            await session.exec(
                sa_update(model)
                .where(on, ids_in(tuple_(model.entity_id, model.value_user_id), gone))
                .values(value_user_id=None)
            )
        swept.update(user_id for _, user_id in gone)
    return swept


async def sweep(session: AsyncSession, governing: Governing) -> set[int]:
    """Take everyone who cannot open the governing row off the content inside
    it, and answer who that was."""
    named = await named_on(session, governing)
    gone = named - await readers(session, governing, named)
    if not gone:
        return gone
    for ref in person_refs(governing.tool):
        table = getattr(ref.column, "class_", ref.column.table)
        where = (ref.within(governing.resource_id), ids_in(ref.column, gone))
        await session.exec(
            sa_update(table).where(*where).values({ref.column.key: None})
            if ref.clears
            else sa_delete(table).where(*where)
        )
    return gone
