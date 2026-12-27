"""What a tag on a thing is: a row of ``tag_values``.

The surfaces are covered where they live (``tenant_endpoints/tags_test``); what
these hold is the storage underneath them — the key, the gate a write asks,
and what happens to the rows when the tag is trashed and when it is purged.
"""

from datetime import UTC, datetime

import pytest
from httpx2 import AsyncClient
from sqlalchemy.exc import DBAPIError
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.db.request_context import SystemGuild
from app.db.session import set_rls_context
from app.models.platform.guild import CommunityRole
from app.models.tenant.tag import TagValue
from app.schemas.tenant.tag import TagValueInput
from app.services.tenant import tags as tags_service
from app.services.tenant.soft_delete import hard_purge_entity
from app.testing import create_guild_membership, route_as
from app.testing.factories import (
    assign_tag,
    create_collection,
    create_file,
    create_resource_grant,
    create_tag,
    create_task,
)
from app.testing.schema_harness import route_session_to_guild


async def _values(session, guild_id: int, kind: str, entity_id: int):
    await route_session_to_guild(session, guild_id)
    return (
        await session.exec(
            select(TagValue).where(
                TagValue.entity_type == kind, TagValue.entity_id == entity_id
            )
        )
    ).all()


async def test_a_tag_on_a_thing_is_a_row_keyed_by_its_kind_and_id(
    session: AsyncSession, acting_user
):
    """A tag that holds no value is a row with ``value_boolean`` true; the
    kind keeps things sharing an id apart; a replace leaves only what it
    says; a trashed tag stops being on things but keeps its rows, and a purge
    takes them."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    tag = await create_tag(session, a.guild)
    task = await create_task(session, a.project)
    await assign_tag(session, task, tag, commit=True)

    (row,) = await _values(session, a.guild.id, "task", task.id)
    assert (row.tag_id, row.value_boolean) == (tag.id, True)

    # Ids are unique within a table, not across them.
    task_tag = await create_tag(session, a.guild, name="for-the-task")
    doc_tag = await create_tag(session, a.guild, name="for-the-doc")
    other_task = await create_task(session, a.project)
    doc = await create_file(session, a.initiative, a.user)
    await assign_tag(session, other_task, task_tag)
    await assign_tag(session, doc, doc_tag)
    await session.commit()

    await route_session_to_guild(session, a.guild.id)
    assert await tags_service.active_tag_ids(
        session, tags_service.TAG_LINKS["task"], other_task.id
    ) == [task_tag.id]
    assert await tags_service.active_tag_ids(
        session, tags_service.spec_for(doc), doc.id
    ) == [doc_tag.id]

    # A replace is the UI restating a set, not a person taking one link back.
    first = await create_tag(session, a.guild, name="one")
    second = await create_tag(session, a.guild, name="two")
    replaced = await create_task(session, a.project)
    await route_session_to_guild(session, a.guild.id)
    spec = tags_service.TAG_LINKS["task"]
    await tags_service.replace_entity_tags(
        session, spec, replaced.id, [TagValueInput(tag_id=first.id)]
    )
    await session.commit()
    await route_session_to_guild(session, a.guild.id)
    await tags_service.replace_entity_tags(
        session, spec, replaced.id, [TagValueInput(tag_id=second.id)]
    )
    await session.commit()
    rows = await _values(session, a.guild.id, "task", replaced.id)
    assert [r.tag_id for r in rows] == [second.id]

    await route_session_to_guild(session, a.guild.id)
    tag.deleted_at = datetime.now(UTC)
    session.add(tag)
    await session.commit()

    await route_session_to_guild(session, a.guild.id)
    assert (
        await tags_service.active_tag_ids(
            session, tags_service.TAG_LINKS["task"], task.id
        )
        == []
    )
    # The row itself is still there: trashing is reversible, and a restore has
    # to bring the tag back onto what carried it.
    assert len(await _values(session, a.guild.id, "task", task.id)) == 1

    await set_rls_context(session, SystemGuild(a.guild.id))
    await hard_purge_entity(session, tag)
    await session.commit()
    assert await _values(session, a.guild.id, "task", task.id) == []


async def test_a_tags_row_asks_the_gate_of_the_thing_it_is_on(
    client: AsyncClient, session: AsyncSession, acting_user, role_session
):
    """The thing a tag is on decides: an outsider to its initiative sees
    neither it nor the tag, which is only on that; the gate answers in the
    schema the request is routed to; and tagging a collection takes the role
    that makes files."""
    from sqlalchemy import text

    owner = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    tag = await create_tag(session, owner.guild, name="secret-project")
    doc = await create_file(session, owner.initiative, owner.user)
    await assign_tag(session, doc, tag, commit=True)

    outsider = await acting_user(
        guild_role=CommunityRole.member, guild=owner.guild, initiative=True
    )
    response = await client.get(
        outsider.g(f"/tags/{tag.id}/entities"),
        headers=outsider.headers,
        params={"kind": "file"},
    )
    assert response.status_code == 404, response.text
    counts = await client.get(
        outsider.g(f"/tags/{tag.id}/counts"), headers=outsider.headers
    )
    assert counts.status_code == 404, counts.text

    # Asked on the same connection, twice, with only the routing changed: the
    # second guild has no task by that id, and the answer has to be no.
    task_id = (await create_task(session, owner.project)).id
    other = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    # The same reader belongs to both, so what changes between the two calls
    # below is the routing and nothing else.
    await create_guild_membership(session, user=owner.user, guild=other.guild)

    # On the request login: the gate is a policy question, and the setup
    # session's own login is one the database treats as trusted.
    db = await role_session("app_user")

    async def reachable(guild_id: int) -> bool:
        await route_as(db, user_id=owner.user.id, guild_id=guild_id)
        return (
            await db.exec(
                text(
                    "SELECT entity_access('task', :id, false, false, (SELECT current_standing()))"
                ).bindparams(id=task_id)
            )
        ).one()[0]

    assert await reachable(owner.guild.id) is True
    assert await reachable(other.guild.id) is False

    # A collection has no sharing of its own: its initiative's file makers tag it.
    reader = await acting_user(
        guild_role=CommunityRole.member,
        guild=owner.guild,
        initiative=owner.initiative,
        initiative_role="member",
    )
    shared = await create_file(session, owner.initiative, owner.user)
    await create_resource_grant(session, shared, all_initiative_members=True)
    collection_id = (
        await create_collection(session, owner.initiative, owner.user, files=[shared])
    ).id
    tag_id = tag.id
    guild_id = owner.guild.id
    spec = tags_service.TAG_LINKS["collection"]

    await route_as(db, user_id=reader.user.id, guild_id=guild_id)
    db.add(tags_service.tag_value(spec, collection_id, tag_id))
    with pytest.raises(DBAPIError, match="row-level security"):
        await db.flush()
    await db.rollback()

    await route_as(db, user_id=owner.user.id, guild_id=guild_id)
    db.add(tags_service.tag_value(spec, collection_id, tag_id))
    await db.flush()
