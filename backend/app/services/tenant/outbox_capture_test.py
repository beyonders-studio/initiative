"""The capture trigger writes what the poller expects to read.

These assert the seam between the DB-level trigger and the delivery layer: that
ordinary writes land in the outbox at all, that the row names the right resource
and initiative, and that the two shapes the design turns on — sub-resources
reporting their parent, and soft deletes reporting as deletes — hold against a
real Postgres rather than against the rendering code.

An event also names the addressable resources between its resource and the
initiative, innermost first, so a consumer can refresh the surfaces a change
touches without a lookup of its own.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlmodel import col, delete, select, update

from app.db.request_context import SystemGuild, Unattributed
from app.db.session import set_rls_context
from app.models.platform.guild import CommunityRole
from app.models.tenant.collection import CollectionFile
from app.models.tenant.event_outbox import EventOutbox
from app.models.tenant.metadata import MetadataDefinition
from app.testing import (
    create_collection,
    create_comment,
    create_file,
    create_property_definition,
    create_property_value,
    create_resource_grant,
    create_tag,
    create_task,
    route_as,
)


async def _outbox(session, guild_id: int) -> list[EventOutbox]:
    await set_rls_context(session, SystemGuild(guild_id))
    return list(await session.exec(select(EventOutbox).order_by(EventOutbox.id.asc())))


def _chain(row: EventOutbox) -> list[tuple[str, int]]:
    return [(p["type"], p["id"]) for p in row.parents]


async def test_a_tasks_life_is_captured(session, acting_user):
    """Created, renamed, tagged and trashed, a task reports each step; the purge
    that clears the trash, and a trash-lifecycle row removed outright (a cascade
    from its purged parent), say nothing more."""
    from app.services.tenant import tags as tags_service
    from app.services.tenant.soft_delete import hard_purge_entity

    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    task = await create_task(session, a.project)

    rows = [
        r
        for r in await _outbox(session, a.guild.id)
        if r.resource_type == "tasks" and r.resource_id == task.id
    ]
    assert rows, "creating a task produced no outbox row"
    row = rows[0]
    assert row.action == "created"
    assert row.initiative_id == a.initiative.id
    assert row.changed == []
    # Governed by the project it is in, as its search entry is.
    assert (row.dac_tool, row.dac_id) == ("project", a.project.id)
    assert _chain(row) == [("projects", a.project.id)]

    task.title = "renamed"
    session.add(task)
    await session.commit()
    rows = [
        r
        for r in await _outbox(session, a.guild.id)
        if r.resource_id == task.id and r.action == "updated"
    ]
    assert rows, "updating a task produced no outbox row"
    assert "title" in rows[-1].changed
    # Names only — a value never leaves the database through this row.
    assert all(isinstance(name, str) for name in rows[-1].changed)

    # Tags belong to no initiative, so their events carry a NULL one: a tag row
    # is already readable by every member of the guild.
    tag = await create_tag(session, a.guild)
    await session.commit()
    tag_rows = [
        r
        for r in await _outbox(session, a.guild.id)
        if r.resource_type == "tags" and r.resource_id == tag.id
    ]
    assert tag_rows, "creating a tag produced no outbox row"
    assert tag_rows[0].action == "created"
    assert tag_rows[0].initiative_id is None

    # A junction row has no id of its own, so it reports its owner, with the
    # owner's chain rather than the junction's.
    before = len(await _outbox(session, a.guild.id))
    await tags_service.set_entity_tags(
        session,
        tags_service.TAG_LINKS["task"],
        guild_id=a.guild.id,
        entity_id=task.id,
        tag_ids=[tag.id],
    )
    await session.commit()
    new_rows = (await _outbox(session, a.guild.id))[before:]
    junction = [r for r in new_rows if r.resource_type == "tasks"]
    assert junction, f"tagging produced no task-scoped row; got {new_rows}"
    assert junction[-1].resource_id == task.id
    assert junction[-1].changed == ["tags"]
    assert _chain(junction[-1]) == [("projects", a.project.id)]

    task.deleted_at = datetime.now(UTC)
    session.add(task)
    await session.commit()
    actions = [
        r.action for r in await _outbox(session, a.guild.id) if r.resource_id == task.id
    ]
    assert actions[-1] == "deleted", (
        "a soft delete should reach a consumer as a delete, not as an update "
        f"carrying deleted_at; got {actions}"
    )
    assert actions.count("deleted") == 1, "the soft delete should announce once"

    await set_rls_context(session, SystemGuild(a.guild.id))
    await hard_purge_entity(session, task)
    await session.commit()
    deletes_after_purge = [
        r
        for r in await _outbox(session, a.guild.id)
        if r.resource_id == task.id and r.action == "deleted"
    ]
    assert len(deletes_after_purge) == 1, (
        f"purge announced the delete again ({len(deletes_after_purge)} events)"
    )

    removed = await create_task(session, a.project)
    before = len(await _outbox(session, a.guild.id))
    await set_rls_context(session, SystemGuild(a.guild.id))
    await session.delete(removed)
    await session.commit()
    new_rows = (await _outbox(session, a.guild.id))[before:]
    assert not [r for r in new_rows if r.action == "deleted"], (
        f"a hard delete on a trash-lifecycle table surfaced; got {new_rows}"
    )


async def test_what_hangs_off_a_project_reports_against_it(
    session, acting_user, reading_as
):
    """A status, a grant, a comment and a reaction each report as the resource a
    subscriber can fetch, carrying that resource's chain of parents, and the
    chain carries identifiers and nothing else."""
    from app.core.reactions import ReactionTarget
    from app.models.tenant.task import TaskStatus, TaskStatusCategory
    from app.services.tenant import reactions as reactions_service

    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    b = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    task = await create_task(session, a.project)

    rows = await _outbox(session, a.guild.id)
    # Guild-level structural tables emit too, scoped to the initiative itself.
    created = [
        r
        for r in rows
        if r.resource_type == "initiatives" and r.resource_id == a.initiative.id
    ]
    assert created, "creating an initiative produced no outbox row"
    assert created[0].action == "created"
    assert created[0].initiative_id == a.initiative.id
    # A project hangs off nothing but its initiative.
    project_rows = [
        r
        for r in rows
        if r.resource_type == "projects" and r.resource_id == a.project.id
    ]
    assert project_rows, "creating a project produced no outbox row"
    assert project_rows[0].parents == []

    before = len(await _outbox(session, a.guild.id))
    session.add(
        TaskStatus(
            project_id=a.project.id,
            name="Blocked",
            position=99,
            category=TaskStatusCategory.todo,
        )
    )
    await session.commit()
    new_rows = (await _outbox(session, a.guild.id))[before:]
    reported = [r for r in new_rows if r.resource_type == "projects"]
    assert reported, f"adding a status produced no project-scoped row; got {new_rows}"
    assert reported[-1].resource_id == a.project.id
    assert reported[-1].changed == ["statuses"]
    assert reported[-1].initiative_id == a.initiative.id

    before = len(await _outbox(session, a.guild.id))
    await create_resource_grant(session, a.project, user=b.user)
    new_rows = (await _outbox(session, a.guild.id))[before:]
    reported = [
        r
        for r in new_rows
        if r.resource_type == "projects" and r.resource_id == a.project.id
    ]
    assert reported, f"granting access produced no project-scoped row; got {new_rows}"
    assert reported[-1].changed == ["sharing"]

    comment = await create_comment(session, a.user, task=task, content="secret text")
    rows = [
        r
        for r in await _outbox(session, a.guild.id)
        if r.resource_type == "comments" and r.resource_id == comment.id
    ]
    assert rows, "commenting produced no outbox row"
    assert _chain(rows[0]) == [("tasks", task.id), ("projects", a.project.id)]

    before = len(await _outbox(session, a.guild.id))
    # Reacting as a request does, so the database names the member who reacted.
    reacting = await reading_as(a.user.id, a.guild.id)
    await reactions_service.toggle_reaction(
        reacting,
        target=ReactionTarget.comment,
        target_id=comment.id,
        emoji="👍",
        user=a.user,
        guild_id=a.guild.id,
    )
    await reacting.commit()
    reacted = [
        r
        for r in (await _outbox(session, a.guild.id))[before:]
        if r.resource_type == "comments" and r.changed == ["reactions"]
    ]
    assert reacted, "reacting produced no comment-scoped row"
    assert reacted[-1].resource_id == comment.id
    assert _chain(reacted[-1]) == [("tasks", task.id), ("projects", a.project.id)]

    for row in await _outbox(session, a.guild.id):
        for parent in row.parents:
            assert set(parent) == {"type", "id"}, parent
            assert isinstance(parent["type"], str)
            assert isinstance(parent["id"], int)


async def test_a_change_is_read_only_where_its_tool_can_be_opened(
    session, acting_user, reading_as
):
    """A member of the initiative the project isn't shared with reads none of
    its changes, a comment on its task included; its owner reads them all."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    unshared = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    task = await create_task(session, a.project)
    comment = await create_comment(session, a.user, task=task)

    stamped = {
        (r.resource_type, r.resource_id): (r.dac_tool, r.dac_id)
        for r in await _outbox(session, a.guild.id)
    }
    assert stamped[("comments", comment.id)] == ("project", a.project.id)

    async def read_by(actor) -> set[tuple[str, int]]:
        s = await reading_as(actor.user.id, a.guild.id)
        rows = await s.exec(select(EventOutbox.resource_type, EventOutbox.resource_id))
        await s.rollback()
        return set(rows.all())

    assert {("tasks", task.id), ("comments", comment.id)} <= await read_by(a)
    assert not {
        row for row in await read_by(unshared) if row[0] in ("tasks", "comments")
    }


async def test_values_definitions_and_collection_files_report_by_who_owns_them(
    session, acting_user
):
    """The initiative's are its ``properties``; a project's or a collection's
    are its ``metadata``, on the task or the file a value is on, and on the
    project or the collection a definition belongs to. A file going into a
    collection and out is reported as added to or removed from it, the
    collection in its chain, while the collection hears its list changed."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    task = await create_task(session, a.project)
    file = await create_file(session, a.initiative, a.user)
    moved = await create_file(session, a.initiative, a.user)
    collection = await create_collection(session, a.initiative, a.user, files=[file])

    before = len(await _outbox(session, a.guild.id))
    client = await create_property_definition(session, a.initiative, name="Client")
    release = await create_property_definition(
        session, a.initiative, name="Release", project=a.project
    )
    caption = await create_property_definition(
        session, a.initiative, name="Caption", collection=collection
    )
    await create_property_value(session, task, client, value_text="Acme")
    await create_property_value(session, task, release, value_text="v2")
    await create_property_value(session, file, caption, value_text="Cover")

    reported = [
        (r.resource_type, r.resource_id, r.changed)
        for r in (await _outbox(session, a.guild.id))[before:]
    ]
    assert reported == [
        ("initiatives", a.initiative.id, ["properties"]),
        ("projects", a.project.id, ["metadata"]),
        ("collections", collection.id, ["metadata"]),
        ("tasks", task.id, ["properties"]),
        ("tasks", task.id, ["metadata"]),
        ("files", file.id, ["metadata"]),
    ]

    # Deleting a definition takes its values, which still report as its owner's.
    before = len(await _outbox(session, a.guild.id))
    for definition in (release, caption):
        await session.exec(
            delete(MetadataDefinition).where(
                col(MetadataDefinition.id) == definition.id
            )
        )
    await session.commit()

    reported = [
        (r.resource_type, r.resource_id, r.changed)
        for r in (await _outbox(session, a.guild.id))[before:]
    ]
    assert reported == [
        ("tasks", task.id, ["metadata"]),
        ("projects", a.project.id, ["metadata"]),
        ("files", file.id, ["metadata"]),
        ("collections", collection.id, ["metadata"]),
    ]

    before = len(await _outbox(session, a.guild.id))
    session.add(
        CollectionFile(
            collection_id=collection.id,
            file_id=moved.id,
            initiative_id=a.initiative.id,
        )
    )
    await session.commit()
    # Moved in the collection's order, which is no news about the file.
    await session.exec(
        update(CollectionFile)
        .where(
            CollectionFile.collection_id == collection.id,
            CollectionFile.file_id == moved.id,
        )
        .values(position=7)
    )
    await session.commit()
    await session.exec(
        delete(CollectionFile).where(
            CollectionFile.collection_id == collection.id,
            CollectionFile.file_id == moved.id,
        )
    )
    await session.commit()

    new_rows = (await _outbox(session, a.guild.id))[before:]
    chain = [{"type": "collections", "id": collection.id}]
    assert [
        (r.resource_type, r.resource_id, r.action, r.changed, r.parents, r.dac_id)
        for r in new_rows
        if r.resource_type == "files"
    ] == [
        ("files", moved.id, "updated", ["added_to_collection"], chain, moved.id),
        ("files", moved.id, "updated", ["removed_from_collection"], chain, moved.id),
    ]
    assert [
        (r.resource_id, r.changed) for r in new_rows if r.resource_type == "collections"
    ] == [(collection.id, ["files"])] * 3


async def test_a_membership_added_or_removed_outright_reports_its_initiative(
    session, acting_user
):
    """A membership row has no id of its own, so it reports its owner — which
    is also the change a subscriber can act on. Removing it outright, never
    having been trashed, is still a delete a subscriber must hear.

    Which way it went is named beside ``members`` rather than instead of it, so
    a narrowing on the roster still hears all three; a role change moves no
    direction. Each names the member it is about."""
    from app.models.tenant.initiative import InitiativeRoleModel
    from app.testing import create_initiative_member, create_user

    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)

    async def _initiative_rows(before: int) -> list[tuple]:
        return [
            (r.resource_id, r.action, r.changed, r.person_user_id)
            for r in (await _outbox(session, a.guild.id))[before:]
            if r.resource_type == "initiatives"
        ]

    before = len(await _outbox(session, a.guild.id))

    # Back to the shared baseline before building a person: an account is a
    # platform row, and this session is pointed at a guild by the actor above.
    await set_rls_context(session, Unattributed())
    joiner = await create_user(session)
    await route_as(session, user_id=a.user.id, guild_id=a.guild.id)
    membership = await create_initiative_member(session, a.initiative, joiner)
    await session.commit()

    assert await _initiative_rows(before) == [
        (a.initiative.id, "updated", ["members", "member_added"], joiner.id)
    ]

    before = len(await _outbox(session, a.guild.id))
    await set_rls_context(session, SystemGuild(a.guild.id))
    manager = (
        await session.exec(
            select(InitiativeRoleModel).where(
                InitiativeRoleModel.initiative_id == a.initiative.id,
                InitiativeRoleModel.name == "project_manager",
            )
        )
    ).one()
    membership.role_id = manager.id
    session.add(membership)
    await session.commit()

    assert await _initiative_rows(before) == [
        (a.initiative.id, "updated", ["members"], joiner.id)
    ]

    before = len(await _outbox(session, a.guild.id))
    await set_rls_context(session, SystemGuild(a.guild.id))
    await session.delete(membership)
    await session.commit()

    assert await _initiative_rows(before) == [
        (a.initiative.id, "updated", ["members", "member_removed"], joiner.id)
    ]


def test_which_way_a_member_went_is_a_field_a_subscriber_may_name():
    """A subscription narrows on what an initiative change can report, so the
    two directions are nameable beside the roster itself."""
    from app.core.webhook_events import fields_for

    assert {"members", "member_added", "member_removed"} <= fields_for("initiatives")


async def test_a_member_joining_or_leaving_the_community_reports_against_it(
    session, acting_user
):
    """The community's roster is a platform table, written into the
    community's own log by a definer trigger of its own: a member arriving and
    a member leaving each report against the community, naming them and whoever
    did it. A guest arriving or leaving writes nothing, and a guest made a
    member has joined. Nothing else about a membership is news, and a closed
    community tells nobody."""
    from datetime import timedelta

    from sqlalchemy import text

    from app.core.webhook_events import fields_for, read_scope_for
    from app.models.platform.guild import Guild
    from app.testing import create_guild_membership, create_user

    a = await acting_user(guild_role=CommunityRole.admin)

    async def _community_rows(before: int) -> list[tuple]:
        return [
            (
                r.resource_id,
                r.initiative_id,
                r.action,
                r.changed,
                r.person_user_id,
                r.actor_user_id,
            )
            for r in (await _outbox(session, a.guild.id))[before:]
            if r.resource_type == "communities"
        ]

    await set_rls_context(session, Unattributed())
    joiner = await create_user(session)
    guest = await create_user(session)

    before = len(await _outbox(session, a.guild.id))
    await set_rls_context(session, Unattributed())
    # Who did it, as a request names them: for this transaction only.
    await session.exec(
        text("SELECT set_config('app.current_user_id', :u, true)"),
        params={"u": str(a.user.id)},
    )
    member = await create_guild_membership(
        session, user=joiner, guild=a.guild, commit=False
    )
    visiting = await create_guild_membership(
        session,
        user=guest,
        guild=a.guild,
        role=CommunityRole.guest,
        guest_until=datetime.now(UTC) + timedelta(days=7),
        commit=False,
    )
    await session.commit()
    member.display_name = "Someone new"
    session.add(member)
    await session.commit()
    assert await _community_rows(before) == [
        (
            a.guild.id,
            None,
            "updated",
            ["members", "member_added"],
            joiner.id,
            a.user.id,
        )
    ]

    before = len(await _outbox(session, a.guild.id))
    await set_rls_context(session, Unattributed())
    visiting.guest_until = None
    visiting.role = CommunityRole.member
    session.add(visiting)
    await session.delete(member)
    await session.commit()
    assert [
        (person, changed)
        for _g, _i, _a, changed, person, _by in await _community_rows(before)
    ] == [
        (guest.id, ["members", "member_added"]),
        (joiner.id, ["members", "member_removed"]),
    ]

    before = len(await _outbox(session, a.guild.id))
    await set_rls_context(session, Unattributed())
    guild = await session.get(Guild, a.guild.id)
    guild.status = "deleted"
    session.add(guild)
    await session.delete(visiting)
    await session.commit()
    assert await _community_rows(before) == []

    assert fields_for("communities") == {"members", "member_added", "member_removed"}
    assert read_scope_for("communities.updated") == "members"


async def test_a_change_about_nobody_names_nobody(session, acting_user):
    """Only a table that declares whom its rows are about names a person; a
    task's own change, written by someone, is about no one."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    before = len(await _outbox(session, a.guild.id))
    await create_task(session, a.project)

    rows = (await _outbox(session, a.guild.id))[before:]
    assert rows
    assert {r.person_user_id for r in rows} == {None}


async def test_a_member_writes_the_log_only_through_the_trigger(
    session, acting_user, role_session
):
    """A member may read their initiative's events, never author one: the
    outbox insert policy admits the capture trigger and nothing else. The log
    still records the change that ends the writer's own access, written by the
    leaver's own request role."""
    from sqlalchemy import text
    from sqlalchemy.exc import ProgrammingError

    a = await acting_user(guild_role=CommunityRole.member, initiative=True)

    s = await role_session("app_user")
    await route_as(s, user_id=a.user.id, guild_id=a.guild.id)
    with pytest.raises(ProgrammingError, match="row-level security"):
        await s.exec(
            text(
                "INSERT INTO event_outbox "
                "(txn_id, occurred_at, actor_user_id, initiative_id, "
                " resource_type, resource_id, action, changed) "
                "VALUES (txid_current(), now(), :u, :i, 'tasks', 1, 'created', '{}')"
            ),
            params={"i": a.initiative.id, "u": a.user.id},
        )

    before = len(await _outbox(session, a.guild.id))
    leaving = await role_session("app_user")
    await route_as(leaving, user_id=a.user.id, guild_id=a.guild.id)
    await leaving.exec(
        text(
            "DELETE FROM initiative_members WHERE initiative_id = :i AND user_id = :u"
        ),
        params={"i": a.initiative.id, "u": a.user.id},
    )
    await leaving.commit()

    new_rows = (await _outbox(session, a.guild.id))[before:]
    assert [
        r
        for r in new_rows
        if r.resource_type == "initiatives" and r.resource_id == a.initiative.id
    ], f"a member removing themselves produced no event; got {new_rows}"


async def test_a_comment_and_a_wiki_page_name_what_they_hang_off(session, acting_user):
    """A comment on a tool entity names that entity, the one parent it has. A
    page is addressed by its own id, so it reports as itself under its wiki, and
    a comment on it names the page before the wiki. A draft is the wiki
    writers' alone: it says nothing until it is finished."""
    from app.testing import create_wiki, create_wiki_page

    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    file = await create_file(session, a.initiative, a.user)
    on_file = await create_comment(session, a.user, file=file)
    wiki = await create_wiki(session, a.initiative, a.user)
    page = await create_wiki_page(session, wiki, a.user, is_draft=True)

    def about(rows, kind, row_id):
        return [r for r in rows if r.resource_type == kind and r.resource_id == row_id]

    rows = await _outbox(session, a.guild.id)
    assert _chain(about(rows, "comments", on_file.id)[0]) == [("files", file.id)]
    assert about(rows, "wiki_pages", page.id) == []

    page.is_draft = False
    session.add(page)
    await session.commit()
    comment = await create_comment(session, a.user, wiki_page=page)

    rows = await _outbox(session, a.guild.id)
    [published] = about(rows, "wiki_pages", page.id)
    assert published.action == "created"
    assert _chain(published) == [("wikis", wiki.id)]
    [commented] = about(rows, "comments", comment.id)
    assert _chain(commented) == [("wiki_pages", page.id), ("wikis", wiki.id)]


async def test_an_install_is_captured_as_a_guild_wide_event(session, acting_user):
    """Installed plug-ins belong to no initiative, so their events carry a NULL one.

    Same disclosure rule as tags: the install row is readable by every member
    (the sidebar lists it). Published as ``plugins`` — the segment the install's
    detail route lives at. A NULL initiative is only ever written where a
    registry says so: an initiative-scoped row whose lookup fails is skipped.
    """
    from app.db.event_capture import build_specs
    from app.db.initiative_rls import EVENT_SOURCES, Emit, event_source
    from app.testing import create_guild_plugin

    declared = {
        t for t, s in EVENT_SOURCES.items() if isinstance(s, Emit) and s.guild_wide
    }
    captured = {s.table for s in build_specs() if event_source(s.table).guild_wide}
    assert captured == declared, (
        "a guild-wide table lost its capture spec, so its events would stop"
    )
    # Every other evented table resolves a real initiative.
    others = [s for s in build_specs() if not event_source(s.table).guild_wide]
    assert others, "expected initiative-scoped specs alongside the guild-wide ones"

    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    plugin = await create_guild_plugin(
        session, a.guild, a.user, definition={"plugin_kind": "service"}
    )

    rows = [
        r
        for r in await _outbox(session, a.guild.id)
        if r.resource_type == "plugins" and r.resource_id == plugin.id
    ]
    assert rows, "installing a plug-in produced no outbox row"
    assert rows[0].action == "created"
    assert rows[0].initiative_id is None

    plugin.config_state = "ok"
    session.add(plugin)
    await session.commit()

    updated = [
        r
        for r in await _outbox(session, a.guild.id)
        if r.resource_type == "plugins"
        and r.resource_id == plugin.id
        and r.action == "updated"
    ]
    assert updated, "changing config_state produced no outbox row"
    assert updated[-1].changed == ["config_state"]


async def test_an_install_write_names_the_install(session, acting_user, role_session):
    """A change an installed plug-in's request wrote names the install, and no
    person: the plug-in acts as its community. A person's write names the person
    and no install."""
    from app.core.file_types import FileType
    from app.db.install_standing_test import _install, _route
    from app.models.tenant.file import File

    install = await _install(
        session, acting_user, role_session, granted=["files:write"]
    )

    s, _ = await _route(role_session, install, ["files:write"])
    made = File(
        initiative_id=install.a.id,
        name="Made by the plug-in",
        file_type=FileType.lexical,
    )
    s.add(made)
    await s.commit()
    made_id = made.id

    person = await _create_file_as(session, install)

    rows = await _outbox(session, install.guild.id)
    by_plugin = [
        r for r in rows if r.resource_type == "files" and r.resource_id == made_id
    ]
    assert by_plugin, "an install's write produced no outbox row"
    # The file, and the owner grant the database wrote for the install
    # beside it: both are the plug-in's writes.
    assert {(r.actor_install_id, r.actor_user_id) for r in by_plugin} == {
        (install.plugin.id, None)
    }

    by_person = [
        r for r in rows if r.resource_type == "files" and r.resource_id == person
    ]
    assert by_person
    assert {(r.actor_install_id, r.actor_user_id) for r in by_person} == {
        (None, install.seat.user.id)
    }


async def _create_file_as(session, install) -> int:
    """A file the install's seat creates through the request path."""
    from app.core.file_types import FileType
    from app.models.tenant.file import File

    await route_as(session, user_id=install.seat.user.id, guild_id=install.guild.id)
    made = File(
        initiative_id=install.a.id,
        name="Made by a person",
        file_type=FileType.lexical,
    )
    session.add(made)
    await session.commit()
    assert made.id is not None
    return made.id
