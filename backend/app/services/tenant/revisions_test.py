"""An item's history: what the capture trigger keeps, who reads it, and how
long it is kept."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlmodel import col, select, update

from app.core.relationships import RelationshipType
from app.core.rules import SetBy
from app.db import cohorts, post_commit
from app.db.request_context import SystemGuild
from app.db.session import set_rls_context
from app.models.platform.community_timer import CommunityTimer
from app.models.platform.guild import CommunityRole
from app.models.tenant.event_outbox import EventOutbox
from app.models.tenant.metadata import MetadataDefinition, MetadataType
from app.models.tenant.resource_grant import ResourceAccessLevel
from app.models.tenant.revision import Revision
from app.models.tenant.task import Task
from app.models.tenant.wiki import WikiPage
from app.services.platform import rules
from app.services.tenant import revisions as revisions_service
from app.services.tenant.expiry import Expiring
from app.testing import (
    create_access_grant,
    create_file,
    create_guild,
    create_guild_plugin,
    create_property_definition,
    create_property_value,
    create_relationship,
    create_resource_grant,
    create_task,
    create_wiki,
    create_wiki_page,
    route_session_to_guild,
    route_system,
)


async def _history(client, actor, kind: str, item_id: int):
    return await client.get(
        actor.g(f"/history/{kind}/{item_id}"), headers=actor.headers
    )


async def _patch_task(client, actor, task_id: int, **fields) -> None:
    response = await client.patch(
        actor.g(f"/tasks/{task_id}"), headers=actor.headers, json=fields
    )
    assert response.status_code == 200, response.text


async def _stored(session, guild_id: int, task_id: int) -> list[Revision]:
    await set_rls_context(session, SystemGuild(guild_id))
    rows = await session.exec(
        select(Revision)
        .where(col(Revision.item_kind) == "task", col(Revision.item_id) == task_id)
        .order_by(col(Revision.id))
    )
    return list(rows.all())


async def test_an_edit_keeps_what_it_held_and_who_made_it(client, session, acting_user):
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    task = await create_task(session, a.project, title="Draft")
    await _patch_task(client, a, task.id, title="Final")

    response = await _history(client, a, "task", task.id)
    assert response.status_code == 200, response.text
    newest, *_, created = response.json()["items"]
    assert newest["source"] == "tasks"
    assert newest["action"] == "updated"
    assert newest["changes"]["title"] == ["Draft", "Final"]
    assert newest["editors"] == [a.user.id]
    assert created["action"] == "created"
    assert created["changes"] is None


async def test_every_edit_is_a_revision_of_its_own(client, session, acting_user):
    """Each edit keeps what it changed, one putting a value back included, so
    restoring a version never loses the state it replaced."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    task = await create_task(session, a.project, title="One")
    for title in ("Two", "Three", "One"):
        await _patch_task(client, a, task.id, title=title)

    updates = [
        r.changes for r in await _stored(session, a.guild.id, task.id) if r.changes
    ]
    assert updates == [
        {"title": ["One", "Two"]},
        {"title": ["Two", "Three"]},
        {"title": ["Three", "One"]},
    ]


async def test_a_draft_keeps_its_history_while_the_log_hears_nothing(
    session, acting_user
):
    """A draft page is history from its start, read by the wiki's writers,
    and its publishing is recorded as what it is; the change log stays quiet
    until it is finished."""
    a = await acting_user(guild_role=CommunityRole.member, initiative=True)
    wiki = await create_wiki(session, a.initiative, a.user)
    page = await create_wiki_page(session, wiki, a.user, title="Draft", is_draft=True)
    await route_session_to_guild(session, a.guild.id)
    for values in ({"title": "Still a draft"}, {"is_draft": False}):
        await session.exec(
            update(WikiPage).where(col(WikiPage.id) == page.id).values(**values)
        )
        await session.commit()

    await set_rls_context(session, SystemGuild(a.guild.id))
    stored = list(
        (
            await session.exec(
                select(Revision)
                .where(col(Revision.item_kind) == "wiki_page")
                .order_by(col(Revision.id))
            )
        ).all()
    )
    assert [(r.action, r.changes) for r in stored] == [
        ("created", None),
        ("updated", {"title": ["Draft", "Still a draft"]}),
        ("published", None),
    ]
    logged = (
        await session.exec(
            select(EventOutbox.action).where(
                col(EventOutbox.resource_type) == "wiki_pages",
                col(EventOutbox.resource_id) == page.id,
            )
        )
    ).all()
    assert logged == ["created"]


async def test_moving_a_card_writes_no_version(session, acting_user):
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    task = await create_task(session, a.project)
    before = len(await _stored(session, a.guild.id, task.id))

    await route_session_to_guild(session, a.guild.id)
    await session.exec(
        update(Task).where(col(Task.id) == task.id).values(position=task.position + 5)
    )
    await session.commit()

    assert len(await _stored(session, a.guild.id, task.id)) == before


async def test_history_is_for_whoever_can_edit_the_item(
    client, session, acting_user, reading_as
):
    """Its owner and the community's admin read it. A member it is shared with
    to read, a member outside its initiative and a moderation grant read
    none of it."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    reader = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    await create_resource_grant(
        session, a.project, user=reader.user, level=ResourceAccessLevel.read
    )
    outsider = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    admin = await acting_user(guild_role=CommunityRole.admin, guild=a.guild)
    moderator = await acting_user("moderator")
    await create_access_grant(
        session, user=moderator.user, guild=a.guild, access_level="moderate"
    )
    task = await create_task(session, a.project, title="Draft")
    await _patch_task(client, a, task.id, title="Final")

    for editor in (a, admin):
        response = await _history(client, editor, "task", task.id)
        assert response.status_code == 200, response.text
        assert response.json()["items"]
    for refused in (reader, outsider):
        response = await _history(client, refused, "task", task.id)
        assert response.status_code in (403, 404), response.text
    moderated = await client.get(
        f"/api/v1/c/{a.guild.id}/history/task/{task.id}", headers=moderator.headers
    )
    assert moderated.status_code in (403, 404), moderated.text

    as_reader = await reading_as(reader.user.id, a.guild.id)
    assert (await as_reader.exec(select(Revision.id))).all() == []
    await as_reader.rollback()


async def test_a_link_to_what_the_editor_cannot_read_is_left_out(
    client, session, acting_user
):
    """A link is read by whoever can reach both of its ends, and so is the
    revision recording it."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    other = await acting_user(
        guild_role=CommunityRole.member, guild=a.guild, initiative=True
    )
    admin = await acting_user(guild_role=CommunityRole.admin, guild=a.guild)
    file = await create_file(session, other.initiative, other.user)
    task = await create_task(session, a.project)
    await create_relationship(
        session,
        a.guild,
        source=("task", task.id),
        target=("file", file.id),
        relationship_type=RelationshipType.related_to,
    )

    def links(response) -> list[dict]:
        assert response.status_code == 200, response.text
        return [r for r in response.json()["items"] if r["source"] == "relationships"]

    assert links(await _history(client, a, "task", task.id)) == []
    (link,) = links(await _history(client, admin, "task", task.id))
    row = link["source_row"]
    assert {
        (row["source_type"], row["source_id"]),
        (row["target_type"], row["target_id"]),
    } == {("task", task.id), ("file", file.id)}


async def test_a_value_its_plugin_stops_showing_leaves_the_history_too(
    client, session, acting_user
):
    """A revision of a property value is read as the value is: once its
    plug-in stops showing it on tasks, a task's editor reads neither."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    plugin = await create_guild_plugin(
        session,
        a.guild,
        a.user,
        definition={
            "plugin_kind": "service",
            "service": {"public_id": "tests.history"},
        },
    )
    definition = await create_property_definition(
        session,
        None,
        plugin=plugin,
        key="score",
        type=MetadataType.number,
        shown_on=["task"],
    )
    task = await create_task(session, a.project)
    await create_property_value(session, task, definition, value_number=5)

    def values(response) -> list[dict]:
        assert response.status_code == 200, response.text
        return [r for r in response.json()["items"] if r["source"] == "metadata_values"]

    assert values(await _history(client, a, "task", task.id))
    await route_session_to_guild(session, a.guild.id)
    await session.exec(
        update(MetadataDefinition)
        .where(col(MetadataDefinition.id) == definition.id)
        .values(shown_on=[])
    )
    await session.commit()
    assert values(await _history(client, a, "task", task.id)) == []


async def test_a_moved_item_takes_none_of_what_it_said_before(
    client, session, acting_user
):
    """History made in one initiative stays read there: the item's new
    initiative reads what happened from the move on."""
    admin = await acting_user(
        guild_role=CommunityRole.admin, initiative=True, project=True
    )
    b = await acting_user(
        guild_role=CommunityRole.member,
        guild=admin.guild,
        initiative=True,
        project=True,
    )
    task = await create_task(session, admin.project, title="Before")
    await _patch_task(client, admin, task.id, title="Said before")
    moved = await client.post(
        admin.g(f"/tasks/{task.id}/move"),
        headers=admin.headers,
        json={"target_project_id": b.project.id},
    )
    assert moved.status_code == 200, moved.text
    await _patch_task(client, b, task.id, title="Said after")

    def titles(response) -> list[list[str]]:
        assert response.status_code == 200, response.text
        return [
            r["changes"]["title"]
            for r in response.json()["items"]
            if r["changes"] and "title" in r["changes"]
        ]

    assert titles(await _history(client, b, "task", task.id)) == [
        ["Said before", "Said after"]
    ]
    assert ["Before", "Said before"] in titles(
        await _history(client, admin, "task", task.id)
    )


async def test_history_past_its_window_goes_unless_the_item_is_held(
    client, session, acting_user
):
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    kept = await create_task(session, a.project, title="Kept")
    held = await create_task(session, a.project, title="Held")
    await _patch_task(client, a, kept.id, title="Kept, edited")
    await _patch_task(client, a, held.id, title="Held, edited")
    now = datetime.now(UTC)
    await route_session_to_guild(session, a.guild.id)
    await session.exec(update(Revision).values(occurred_at=now - timedelta(days=40)))
    await session.exec(update(Task).where(col(Task.id) == held.id).values(held_at=now))
    await session.commit()

    async with cohorts.system_session(a.guild.id) as routed:
        await route_system(routed, guild_id=a.guild.id)
        expiring = Expiring(now=now, tab_limits={}, history_days=30)
        await revisions_service.expire(routed, expiring)
        await routed.commit()
        # What is left is held, which no window counts down.
        assert await revisions_service.next_due(routed, expiring) is None

    assert await _stored(session, a.guild.id, kept.id) == []
    assert await _stored(session, a.guild.id, held.id)


async def test_a_plans_window_is_the_communitys_own(session):
    planned = await create_guild(session)
    unplanned = await create_guild(session)
    await rules.put(session, revisions_service.RULE, 60)
    await rules.put(
        session,
        revisions_service.RULE,
        365,
        guild_id=planned.id,
        set_by=SetBy.deployment,
    )
    await session.commit()

    windows = await revisions_service.windows(session)
    assert windows.days(planned.id) == 365
    assert windows.days(unplanned.id) == 60


async def test_purging_an_item_takes_its_history(client, session, acting_user):
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    task = await create_task(session, a.project, title="Draft")
    await _patch_task(client, a, task.id, title="Final")
    assert await _stored(session, a.guild.id, task.id)

    trashed = await client.delete(a.g(f"/tasks/{task.id}"), headers=a.headers)
    assert trashed.status_code == 204, trashed.text
    purged = await client.delete(a.g(f"/trash/task/{task.id}/purge"), headers=a.headers)
    assert purged.status_code in (200, 204), purged.text

    assert await _stored(session, a.guild.id, task.id) == []


async def test_archiving_is_recorded_as_what_it_is(client, session, acting_user):
    """Archiving and unarchiving are actions in the history, not columns that
    moved, so restoring a version never sends them."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    task = await create_task(session, a.project)
    for route in ("archive", "unarchive"):
        response = await client.post(a.g(f"/{route}/task/{task.id}"), headers=a.headers)
        assert response.status_code == 200, response.text

    items = (await _history(client, a, "task", task.id)).json()["items"]
    assert [(r["action"], r["changes"]) for r in items[:2]] == [
        ("unarchived", None),
        ("archived", None),
    ]


async def test_moving_the_window_brings_every_expiry_visit_forward(
    client, session, acting_user
):
    """A quiet community's expiry visit answers for the new window now, not
    at the deadline the old one gave."""
    owner = await acting_user()
    guild = await create_guild(session)
    response = await client.put(
        "/api/v1/settings/community",
        json={"community_directory_enabled": False, "history_days": 30},
        headers=owner.headers,
    )
    assert response.status_code == 200, response.text
    await post_commit.settle_all()

    due = (
        await session.exec(
            select(CommunityTimer.due_at).where(
                col(CommunityTimer.community_id) == guild.id,
                col(CommunityTimer.kind) == "expiry",
            )
        )
    ).all()
    assert due and min(due) <= datetime.now(UTC)
