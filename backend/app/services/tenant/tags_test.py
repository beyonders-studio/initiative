"""What a tag assignment is now that it is an edge.

The surfaces are covered where they live (``tenant_endpoints/tags_test``); what
these hold is the storage change underneath them — direction, the gate a write
asks, and the three things a junction used to do by foreign key that something
explicit now has to do instead: drop with the tag, drop with the tagged thing,
and disappear the moment the tag is trashed.
"""

from datetime import UTC, datetime

import pytest
from httpx2 import AsyncClient
from sqlalchemy.exc import DBAPIError
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.relationships import RelationshipType, node_id
from app.core.search import SearchEntityType
from app.db.request_context import SystemGuild
from app.db.session import set_rls_context
from app.models.platform.guild import CommunityRole
from app.models.tenant.relationship import EntityRelationship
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


async def _edges(session, guild_id: int, kind, entity_id: int):
    await route_session_to_guild(session, guild_id)
    return (
        await session.exec(
            select(EntityRelationship).where(
                EntityRelationship.source_node == node_id(kind, entity_id)
            )
        )
    ).all()


async def test_a_tag_assignment_is_an_edge_the_tagged_thing_owns(
    session: AsyncSession, acting_user
):
    """Source is the task, target is the tag; the packed node id keeps kinds
    sharing an id apart; a replace leaves no tombstone; a trashed tag stops
    being an assignment but keeps its edge, and a purge takes the edge."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    tag = await create_tag(session, a.guild)
    task = await create_task(session, a.project)
    await assign_tag(session, task, tag, commit=True)

    rows = await _edges(session, a.guild.id, SearchEntityType.task, task.id)
    assert len(rows) == 1
    row = rows[0]
    assert row.relationship_type == RelationshipType.tagged_with.value
    assert (row.source_type, row.source_id) == (SearchEntityType.task.value, task.id)
    assert (row.target_type, row.target_id) == (SearchEntityType.tag.value, tag.id)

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
    await tags_service.replace_entity_tags(session, spec, replaced.id, [first.id])
    await session.commit()
    await route_session_to_guild(session, a.guild.id)
    await tags_service.replace_entity_tags(session, spec, replaced.id, [second.id])
    await session.commit()
    rows = await _edges(session, a.guild.id, SearchEntityType.task, replaced.id)
    assert [r.target_id for r in rows] == [second.id]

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
    # The edge itself is still there: trashing is reversible, and a restore has
    # to bring the assignments back with it.
    assert len(await _edges(session, a.guild.id, SearchEntityType.task, task.id)) == 1

    # Nothing carries an edge out by foreign key, so the purge names it.
    await set_rls_context(session, SystemGuild(a.guild.id))
    await hard_purge_entity(session, tag)
    await session.commit()
    assert await _edges(session, a.guild.id, SearchEntityType.task, task.id) == []


async def test_a_tag_edge_asks_the_gate_of_the_thing_it_tags(
    client: AsyncClient, session: AsyncSession, acting_user, role_session
):
    """The tag end admits every member, so the tagged end decides: an outsider
    to its initiative sees no assignment, the gate answers in the schema the
    request is routed to, and tagging a collection takes the role that makes
    files."""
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
    assert response.status_code == 200, response.text
    assert response.json()["items"] == []
    counts = await client.get(
        outsider.g(f"/tags/{tag.id}/counts"), headers=outsider.headers
    )
    assert counts.status_code == 200, counts.text
    assert counts.json()["counts"] == {}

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
    db.add(tags_service.tag_edge(spec, collection_id, tag_id))
    with pytest.raises(DBAPIError, match="row-level security"):
        await db.flush()
    await db.rollback()

    await route_as(db, user_id=owner.user.id, guild_id=guild_id)
    db.add(tags_service.tag_edge(spec, collection_id, tag_id))
    await db.flush()
