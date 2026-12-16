"""What the edge table promises.

The gate is the interesting part: a row is reachable by exactly the readers who
can reach BOTH of the things it connects, and what a write asks depends on what
the edge describes rather than on a field beside it. The rest of these hold the
lines the design took deliberately — that the table records shapes it does not
police, and that a person taking a link back is remembered where a text edit is
not.
"""

from httpx2 import AsyncClient
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.relationships import (
    ENDPOINT_CODES,
    ENDPOINT_KINDS,
    NODE_ID_SHIFT,
    Provenance,
    RelationshipType,
    node_id,
)
from app.core.search import SearchEntityType
from app.models.platform.guild import CommunityRole
from app.models.tenant.relationship import EntityRelationship
from app.services.tenant import relationships
from app.services.tenant.relationships import Endpoint
from app.testing import create_resource_grant, guild_of
from app.testing.factories import (
    create_calendar,
    create_calendar_event,
    create_file,
    create_initiative,
    create_relationship,
    create_task,
)
from app.testing.schema_harness import route_session_to_guild


def test_node_ids_keep_kind_and_id_apart_and_every_kind_resolves_to_a_table():
    from app.core.tool_set import BUILTIN_TOOLS
    from app.db.reference_targets import title_column

    for kind, code in ENDPOINT_CODES.items():
        node = node_id(kind, 4242)
        assert (node >> NODE_ID_SHIFT, node & ((1 << NODE_ID_SHIFT) - 1)) == (
            code,
            4242,
        )
    for kind, endpoint in ENDPOINT_KINDS.items():
        assert endpoint.table
        assert title_column(kind, tools=BUILTIN_TOOLS) is not None


async def test_what_the_edge_table_gates_records_and_purges(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """A reader who clears only one end sees no edge; the table records shapes
    it does not police; a content edge is deleted rather than tombstoned; a
    purge takes an endpoint's edges, tombstones included; and two guilds' events
    do not share attachments."""
    owner = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    # The hard isolation boundary, as it applies to a link: a file in a
    # DIFFERENT initiative of the same guild. The owner is in both; the reader
    # below is in only one.
    elsewhere = await create_initiative(session, owner.guild, owner.user)
    hidden = await create_file(session, elsewhere, owner.user)
    await create_relationship(
        session,
        owner.guild,
        source=(SearchEntityType.project, owner.project.id),
        target=(SearchEntityType.file, hidden.id),
        created_by=owner.user.id,
    )
    # The project is shared with the whole initiative, so the reader can open
    # it: what is being tested is the edge's FAR end, not this one.
    await create_resource_grant(session, owner.project, all_initiative_members=True)
    reader = await acting_user(
        guild_role=CommunityRole.member,
        guild=owner.guild,
        initiative=owner.initiative,
        initiative_role="member",
    )
    response = await client.get(
        reader.g(f"/relationships?entity=project:{owner.project.id}"),
        headers=reader.headers,
    )
    assert response.status_code == 200, response.text
    assert response.json()["items"] == []

    # One-parent is a picker's rule: a part may belong to two wholes.
    part = await create_task(session, owner.project, title="Shared step")
    first = await create_task(session, owner.project, title="Epic one")
    second = await create_task(session, owner.project, title="Epic two")
    await route_session_to_guild(session, owner.guild.id)
    for whole in (first, second):
        assert await relationships.create(
            session,
            source=Endpoint(SearchEntityType.task, part.id),
            relationship_type=RelationshipType.part_of,
            target=Endpoint(SearchEntityType.task, whole.id),
        )
    edges = await relationships.list_for_entity(
        session,
        Endpoint(SearchEntityType.task, part.id),
        relationship_type=RelationshipType.part_of,
    )
    assert len(edges) == 2

    # Editing the sentence that implied a link asserts nothing.
    implied = await create_file(session, owner.initiative, owner.user)
    row = await create_relationship(
        session,
        owner.guild,
        source=(SearchEntityType.project, owner.project.id),
        target=(SearchEntityType.file, implied.id),
        provenance=Provenance.content,
    )
    row_id = row.id
    await relationships.remove(session, row, removed_by=owner.user.id)
    await session.commit()
    assert (
        await session.exec(
            select(EntityRelationship).where(EntityRelationship.id == row_id)
        )
    ).one_or_none() is None

    doc = await create_file(session, owner.initiative, owner.user)
    live = await create_relationship(
        session,
        owner.guild,
        source=(SearchEntityType.project, owner.project.id),
        target=(SearchEntityType.file, doc.id),
    )
    live_id = live.id
    task = await create_task(session, owner.project)
    tombstoned = await create_relationship(
        session,
        owner.guild,
        source=(SearchEntityType.task, task.id),
        target=(SearchEntityType.file, doc.id),
        relationship_type=RelationshipType.related_to,
    )
    edge_ids = [live_id, tombstoned.id]
    file_id = doc.id
    await relationships.remove(session, tombstoned, removed_by=owner.user.id)
    await session.commit()
    await relationships.purge_for_entities(
        session, ENDPOINT_CODES[SearchEntityType.file], [file_id]
    )
    await session.commit()
    remaining = (
        await session.exec(
            select(EntityRelationship).where(
                EntityRelationship.id.in_(edge_ids)  # type: ignore[union-attr]
            )
        )
    ).all()
    assert remaining == []

    # Ids come from each guild's own sequence, so two guilds hold an event 5
    # between them. A per-guild read must therefore be carried out paired with
    # its event.
    from app.services.tenant.ical_service import files_for_events

    other = await acting_user(guild_role=CommunityRole.member, initiative=True)
    events = []
    for actor in (owner, other):
        calendar = await create_calendar(session, actor.initiative, actor.user)
        event = await create_calendar_event(session, calendar, actor.user)
        attached = await create_file(session, actor.initiative, actor.user)
        await create_relationship(
            session,
            actor.guild,
            source=(SearchEntityType.calendar_event, event.id),
            target=(SearchEntityType.file, attached.id),
        )
        events.append((actor, event, attached))

    # Gathered per guild and paired on the way out, as the feed does.
    paired: list[tuple[int, int, list]] = []
    for actor, event, _ in events:
        await route_session_to_guild(session, actor.guild.id)
        found = await files_for_events(session, [event])
        paired.append((guild_of(event), event.id, found.get(event.id, [])))

    assert len(paired) == 2, "one guild's events displaced the other's"
    for (_, event, attached), (_, _, found) in zip(events, paired):
        assert [related.id for related in found] == [attached.id]
