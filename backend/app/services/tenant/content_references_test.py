"""What a body says it is about, and which of it the graph keeps.

The first half decides what counts as a reference — one vocabulary, whether it
was written as ``[[ ]]`` in a file or as ``#`` in a comment. The second
decides which of those become ``references`` edges, and when one goes away.
"""

from __future__ import annotations

from typing import Any

from sqlmodel import select

from app.core.references import references_in_body, references_in_text
from app.core.relationships import Provenance, RelationshipType
from app.core.search import SearchEntityType
from app.models.platform.guild import CommunityRole
from app.models.tenant.relationship import EntityRelationship
from app.services.tenant import content_references
from app.services.tenant.relationships import Endpoint
from app.testing import (
    add_counter,
    create_comment,
    create_file,
    create_project,
    create_task,
    install_tool_plugin,
)


def _doc(*nodes: dict[str, Any]) -> dict[str, Any]:
    return {"root": {"children": [{"type": "paragraph", "children": list(nodes)}]}}


def _reference(entity_type: str, entity_id: int) -> dict[str, Any]:
    return {"type": "entity-mention", "entityType": entity_type, "entityId": entity_id}


FILE = SearchEntityType.file
TASK = SearchEntityType.task


# ---------------------------------------------------------------------------
# What counts as a reference
# ---------------------------------------------------------------------------


_GROUP, _COUNTER = "counter_group.tsjvtcm0s7gv2x", "counter.tsjvtcm0s7gv2x"


def test_what_a_body_or_text_refers_to():
    for content, expected in [
        (_doc(_reference("file", 7)), {(FILE, 7)}),
        # Not only files: a page about a task refers to that task.
        (
            _doc(_reference("task", 12), _reference("calendar_event", 4)),
            {(TASK, 12), (SearchEntityType.calendar_event, 4)},
        ),
        # A chip refers to the thing it reads, so "what links here" finds it.
        (
            _doc({"type": "smart-chip", "chipKind": "task:status", "entityId": 9}),
            {(TASK, 9)},
        ),
        # An embed refers to the thing it shows.
        (
            _doc(
                {
                    "type": "reference-embed",
                    "entityType": "calendar_event",
                    "entityId": 4,
                }
            ),
            {(SearchEntityType.calendar_event, 4)},
        ),
        # However deep it sits.
        (
            {
                "root": {
                    "children": [
                        {
                            "type": "list",
                            "children": [
                                {
                                    "type": "listitem",
                                    "children": [_reference("file", 5)],
                                }
                            ],
                        }
                    ]
                }
            },
            {(FILE, 5)},
        ),
        # An editor node names a tool plug-in's kind as it is.
        (
            _doc(_reference(_GROUP, 4), _reference(_COUNTER, 5)),
            {(_GROUP, 4), (_COUNTER, 5)},
        ),
        (None, set()),
        ({}, set()),
    ]:
        assert references_in_body(content) == expected, content

    for written, expected in [
        ("see #task[Fix the bug](12) first", {(TASK, 12)}),
        # The composer kebabs a kind after ``#``, which names the same things
        # the kind's own spelling does.
        (
            (
                "#wiki-page[Start](3) #calendar-event[Tally](4) #file[Spec](5)"
                " #wiki_page[A](6)"
            ),
            {
                (SearchEntityType.wiki_page, 3),
                (SearchEntityType.calendar_event, 4),
                (SearchEntityType.file, 5),
                (SearchEntityType.wiki_page, 6),
            },
        ),
        # A tool plug-in's kind is its key kebabed, ``.`` and its uid, as a
        # ``/go`` link spells it.
        (
            (
                "#counter-group.tsjvtcm0s7gv2x[Tally](4) and"
                " #counter.tsjvtcm0s7gv2x[Laps](5)"
            ),
            {(_GROUP, 4), (_COUNTER, 5)},
        ),
        ("#widget[Nope](3)", set()),
        # Not the shape of a plug-in's kind: the words it was written with.
        ("#counter.TSJV[A](1)", set()),
        ("#counter.a.b[A](1)", set()),
        ("#counter.[A](1)", set()),
        ("#.abc[A](1)", set()),
        ("#Counter.abc[A](1)", set()),
        ("#1counter.abc[A](1)", set()),
        ("#counter.a-b[A](1)", set()),
        # A person is not a thing ``#`` names.
        ("thanks @[Ada](4)", set()),
    ]:
        assert references_in_text(written) == expected, written


# ---------------------------------------------------------------------------
# Which of them become edges
# ---------------------------------------------------------------------------


async def _references(session, entity: Endpoint) -> set[tuple[str, int]]:
    """What the graph says this thing refers to."""
    rows = await session.exec(
        select(EntityRelationship.target_type, EntityRelationship.target_id).where(
            EntityRelationship.source_node == entity.node,
            EntityRelationship.relationship_type == RelationshipType.references.value,
            EntityRelationship.removed_at.is_(None),
        )
    )
    return set(rows.all())


async def test_a_body_records_what_it_names_that_is_there_and_not_itself(
    session, acting_user
):
    from app.services.tenant.archive import archive_entity

    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    doc = await create_file(session, a.initiative, a.user)
    other = await create_file(session, a.initiative, a.user)
    anchor = Endpoint(FILE, doc.id)

    # An edge a body makes is marked as nobody's assertion, and a file does not
    # reference itself: the page a self-link opens is the page it was written
    # on. Saving the same body twice changes nothing: two saves racing on the
    # same new mention each read no edge and each go on to write it.
    body = _doc(_reference("file", doc.id), _reference("file", other.id))
    for _ in range(2):
        await content_references.sync_for_entity(
            session, anchor, body=body, author_id=a.user.id
        )
    assert await _references(session, anchor) == {("file", other.id)}
    row = (
        await session.exec(
            select(EntityRelationship).where(
                EntityRelationship.source_node == anchor.node,
                EntityRelationship.relationship_type
                == RelationshipType.references.value,
                EntityRelationship.removed_at.is_(None),
            )
        )
    ).one()
    assert row.provenance == Provenance.content.value
    assert row.created_by == a.user.id, (
        "whoever saved the content is the honest attributor for what it says"
    )

    # A chip or an embed of the task a description is on is the same loop a
    # self-link is, whatever shape it is written in.
    task = await create_task(session, a.project)
    await content_references.sync_for_entity(
        session,
        Endpoint(TASK, task.id),
        body=_doc(
            {"type": "smart-chip", "chipKind": "task:status", "entityId": task.id},
            {"type": "reference-embed", "entityType": "task", "entityId": task.id},
        ),
        author_id=a.user.id,
    )
    assert await _references(session, Endpoint(TASK, task.id)) == set()

    # An id nothing answers to leaves no edge.
    missing = await create_file(session, a.initiative, a.user)
    await content_references.sync_for_entity(
        session,
        Endpoint(FILE, missing.id),
        body=_doc(_reference("file", 999_999)),
        author_id=a.user.id,
    )
    assert await _references(session, Endpoint(FILE, missing.id)) == set()

    # Archiving the far end leaves a reference standing: the mention is still
    # in the body, so a later save does not quietly drop it.
    standing = await create_file(session, a.initiative, a.user)
    task = await create_task(session, a.project)
    body = _doc(_reference("task", task.id))
    await content_references.sync_for_entity(
        session, Endpoint(FILE, standing.id), body=body, author_id=a.user.id
    )
    assert await _references(session, Endpoint(FILE, standing.id)) == {
        ("task", task.id)
    }
    await archive_entity(session, task)
    await content_references.sync_for_entity(
        session, Endpoint(FILE, standing.id), body=body, author_id=a.user.id
    )
    assert await _references(session, Endpoint(FILE, standing.id)) == {
        ("task", task.id)
    }

    # An archived thing takes no new reference: a mention of one records
    # nothing rather than failing the save.
    late = await create_file(session, a.initiative, a.user)
    await content_references.sync_for_entity(
        session, Endpoint(FILE, late.id), body=body, author_id=a.user.id
    )
    assert await _references(session, Endpoint(FILE, late.id)) == set()


# ---------------------------------------------------------------------------
# A comment's `#` belongs to what the comment is about
# ---------------------------------------------------------------------------


async def test_comments_and_the_body_are_read_together(session, acting_user):
    """The recompute reads every source at once: two people naming the same
    thing hold the edge up between them, writing a file does not wipe what its
    conversation refers to, and a task's description is its body."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    project = await create_project(session, a.initiative, a.user)
    task = await create_task(session, project)
    doc = await create_file(session, a.initiative, a.user)

    first = await create_comment(
        session, a.user, file=doc, content=f"#task[Do it]({task.id})"
    )
    await create_comment(
        session, a.user, file=doc, content=f"agreed, #task[Do it]({task.id})"
    )
    await content_references.sync_for_comment(session, first, author_id=a.user.id)
    assert await _references(session, Endpoint(FILE, doc.id)) == {("task", task.id)}

    await session.delete(first)
    await session.flush()
    await content_references.sync_for_comment(session, first, author_id=a.user.id)
    assert await _references(session, Endpoint(FILE, doc.id)) == {("task", task.id)}, (
        "the other comment still says it"
    )

    # A save recomputes from the body and the comments both.
    other = await create_file(session, a.initiative, a.user)
    await content_references.sync_for_entity(
        session,
        Endpoint(FILE, doc.id),
        body=_doc(_reference("file", other.id)),
        author_id=a.user.id,
    )
    assert await _references(session, Endpoint(FILE, doc.id)) == {
        ("file", other.id),
        ("task", task.id),
    }

    # A comment on a task keeps what its description says.
    described = await create_task(
        session, a.project, description=f"#file[Spec]({doc.id})"
    )
    comment = await create_comment(
        session, a.user, task=described, content=f"and #task[That]({task.id})"
    )
    await content_references.sync_for_comment(session, comment, author_id=a.user.id)
    assert await _references(session, Endpoint(TASK, described.id)) == {
        ("file", doc.id),
        ("task", task.id),
    }


async def _referenced(client, actor, entity: str) -> set[tuple[str, int]]:
    """What the API lists ``entity`` as referring to, for ``actor``."""
    response = await client.get(
        actor.g("/relationships"),
        headers=actor.headers,
        params={"entity": entity, "relationship_type": "references"},
    )
    assert response.status_code == 200, response.text
    return {
        (edge["other"]["type"], edge["other"]["id"])
        for edge in response.json()["items"]
        if edge["direction"] == "outbound"
    }


async def test_a_tool_plugins_rows_are_referenced_as_a_built_in_tools_are(
    client, session, acting_user
):
    """A ``#`` naming a tool plug-in's row or item in a comment is recorded
    against what the comment is on, and a ``#`` in the row's own text field
    is recorded against the row, as a task's description is. Taking the
    sentence out takes the edge with it, and the system's own resync keeps
    what the comment says."""
    seat = await acting_user(
        guild_role=CommunityRole.superadmin, initiative=True, project=True
    )
    await install_tool_plugin(client, session, seat)
    tools, group, counter = await add_counter(
        session, seat.guild.id, seat.initiative.id
    )
    (tool,) = tools.installed
    (item_kind,) = (child.value for child in tool.children)
    task = await create_task(session, seat.project)
    group_word = tool.kind.replace("_", "-")
    item_word = item_kind.replace("_", "-")

    response = await client.post(
        seat.g("/comments"),
        headers=seat.headers,
        json={
            "subject_type": "task",
            "subject_id": task.id,
            "content": f"see #{group_word}[Scores]({group}) "
            f"and #{item_word}[Laps]({counter})",
        },
    )
    assert response.status_code == 201, response.text
    assert await _referenced(client, seat, f"task:{task.id}") == {
        (tool.kind, group),
        (item_kind, counter),
    }
    # The system's own resync (a comment trashed and restored) reads the
    # community's installs, so it keeps them.
    await content_references.sync_for_entity(session, Endpoint(TASK, task.id))
    await session.commit()
    assert await _referenced(client, seat, f"task:{task.id}") == {
        (tool.kind, group),
        (item_kind, counter),
    }

    written = f"/plugin-tools/{tool.kind}/{group}"
    response = await client.patch(
        seat.g(written),
        headers=seat.headers,
        json={"fields": {"description": f"for #task[Do it]({task.id})"}},
    )
    assert response.status_code == 200, response.text
    assert await _referenced(client, seat, f"{tool.kind}:{group}") == {
        ("task", task.id)
    }

    response = await client.patch(
        seat.g(written),
        headers=seat.headers,
        json={"fields": {"description": "for nothing"}},
    )
    assert response.status_code == 200, response.text
    assert await _referenced(client, seat, f"{tool.kind}:{group}") == set()
