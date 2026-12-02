"""Behavioral tests for tag assignment — the shared service path, the bulk
endpoint, soft-delete interaction, and the cross-initiative isolation gate.
"""

from datetime import UTC

from httpx2 import AsyncClient
from sqlmodel import select

from app.core.relationships import node_id
from app.core.search import SearchEntityType
from app.models.platform.guild import CommunityRole
from app.models.tenant.relationship import EntityRelationship
from app.testing import (
    add_counter,
    create_initiative,
    create_tag,
    create_task,
    install_tool_plugin,
)


async def _task_tag_ids(session, guild_id: int, task_id: int) -> set[int]:
    from app.db.session import clear_rls_context
    from app.testing.schema_harness import route_session_to_guild

    clear_rls_context(session)
    await route_session_to_guild(session, guild_id)
    result = await session.exec(
        select(EntityRelationship.target_id).where(
            EntityRelationship.source_node == node_id(SearchEntityType.task, task_id),
            EntityRelationship.relationship_type == "tagged_with",
            EntityRelationship.removed_at.is_(None),
        )
    )
    return set(result.all())


async def test_task_tags_are_set_and_bulk_edited_by_whoever_may_write(
    client: AsyncClient, acting_user, session
):
    """Setting a task's tags replaces them and drops repeats; a bulk edit adds
    idempotently, keeping unrelated tags, and removes, and needs an operation.

    The tag dictionary is a guild-wide folksonomy, a deliberate product
    decision: EVERY guild member — even one in no initiative — can create,
    rename, recolor and trash tags; only hard purge is admin-gated (the
    RESTRICTIVE RLS policy). A trashed tag id is invalid everywhere — the
    incident regression: a stale client merging a since-trashed tag id gets a
    clean 400, and a bulk edit naming one changes nothing — and another guild's
    tag is refused the same. A member without write on the tasks' project
    changes nothing, and a member of a different initiative gets 404 (RLS hides
    the row) on the per-entity, generic tool and bulk paths."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    tag = await create_tag(session, a.guild)
    other = await create_tag(session, a.guild)
    task = await create_task(session, a.project)

    response = await client.patch(
        a.g(f"/tasks/{task.id}"),
        headers=a.headers,
        json={"tag_ids": [tag.id, other.id, tag.id]},
    )
    assert response.status_code == 200
    assert {t["id"] for t in response.json()["tags"]} == {tag.id, other.id}
    response = await client.patch(
        a.g(f"/tasks/{task.id}"), headers=a.headers, json={"tag_ids": [other.id]}
    )
    assert response.status_code == 200
    assert await _task_tag_ids(session, a.guild.id, task.id) == {other.id}

    keep = await create_tag(session, a.guild)
    added = await create_tag(session, a.guild)
    tasks = [await create_task(session, a.project) for _ in range(3)]
    first = tasks[0]
    seed = await client.patch(
        a.g(f"/tasks/{first.id}"), headers=a.headers, json={"tag_ids": [keep.id]}
    )
    assert seed.status_code == 200
    response = await client.post(
        a.g("/tags/bulk"),
        headers=a.headers,
        json={
            "target_type": "task",
            "target_ids": [t.id for t in tasks],
            "add_tag_ids": [added.id],
        },
    )
    assert response.status_code == 200
    assert response.json()["updated_count"] == 3
    # Adds are idempotent and preserve unrelated existing tags.
    assert await _task_tag_ids(session, a.guild.id, first.id) == {keep.id, added.id}
    for each in tasks[1:]:
        assert await _task_tag_ids(session, a.guild.id, each.id) == {added.id}
    response = await client.post(
        a.g("/tags/bulk"),
        headers=a.headers,
        json={
            "target_type": "task",
            "target_ids": [t.id for t in tasks],
            "remove_tag_ids": [added.id],
        },
    )
    assert response.status_code == 200
    assert await _task_tag_ids(session, a.guild.id, first.id) == {keep.id}
    for each in tasks[1:]:
        assert await _task_tag_ids(session, a.guild.id, each.id) == set()
    response = await client.post(
        a.g("/tags/bulk"),
        headers=a.headers,
        json={"target_type": "task", "target_ids": [1]},
    )
    assert response.status_code == 422

    member = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    created = await client.post(
        member.g("/tags/"),
        headers=member.headers,
        json={"name": "Folk Tag", "color": "#112233"},
    )
    assert created.status_code == 201
    trashed_id = created.json()["id"]
    renamed = await client.patch(
        member.g(f"/tags/{trashed_id}"),
        headers=member.headers,
        json={"name": "Folk Tag Renamed", "color": "#445566"},
    )
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "Folk Tag Renamed"
    # A preset is kept by its name and a null is no colour; nothing else is one.
    for color, kept in (("Purple", "purple"), (None, None)):
        recolored = await client.patch(
            member.g(f"/tags/{trashed_id}"),
            headers=member.headers,
            json={"color": color},
        )
        assert recolored.json()["color"] == kept
    refused = await client.patch(
        member.g(f"/tags/{trashed_id}"), headers=member.headers, json={"color": "puce"}
    )
    assert refused.status_code == 422
    trashed = await client.delete(
        member.g(f"/tags/{trashed_id}"), headers=member.headers
    )
    assert trashed.status_code == 204

    # Tag ids count per community, so the foreign tag takes an id past every
    # tag this community holds.
    b = await acting_user(guild_role=CommunityRole.admin)
    foreign_tag = [await create_tag(session, b.guild) for _ in range(trashed_id + 1)][
        -1
    ]
    assert foreign_tag.id > trashed_id
    untagged = await create_task(session, a.project)
    for refused_id in (trashed_id, foreign_tag.id):
        response = await client.patch(
            a.g(f"/tasks/{untagged.id}"),
            headers=a.headers,
            json={"tag_ids": [refused_id]},
        )
        assert response.status_code == 400
        assert response.json()["detail"] == "INVALID_TAG_IDS"
    response = await client.post(
        a.g("/tags/bulk"),
        headers=a.headers,
        json={
            "target_type": "task",
            "target_ids": [untagged.id],
            "add_tag_ids": [trashed_id],
        },
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "INVALID_TAG_IDS"
    assert await _task_tag_ids(session, a.guild.id, untagged.id) == set()

    reader = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    response = await client.post(
        reader.g("/tags/bulk"),
        headers=reader.headers,
        json={
            "target_type": "task",
            "target_ids": [untagged.id],
            "add_tag_ids": [tag.id],
        },
    )
    assert response.status_code in (403, 404)
    assert await _task_tag_ids(session, a.guild.id, untagged.id) == set()

    # The dictionary's member now belongs to a DIFFERENT initiative (creator →
    # PM there), so a's task must be invisible to them.
    await create_initiative(session, a.guild, member.user)
    response = await client.patch(
        member.g(f"/tasks/{untagged.id}"),
        headers=member.headers,
        json={"tag_ids": [tag.id]},
    )
    assert response.status_code == 404
    response = await client.put(
        member.g(f"/tools/project/{a.project.id}/tags"),
        headers=member.headers,
        json={"tag_ids": [tag.id]},
    )
    assert response.status_code == 404
    response = await client.post(
        member.g("/tags/bulk"),
        headers=member.headers,
        json={
            "target_type": "task",
            "target_ids": [untagged.id],
            "add_tag_ids": [tag.id],
        },
    )
    assert response.status_code == 404
    assert await _task_tag_ids(session, a.guild.id, untagged.id) == set()


async def test_every_tool_and_tag_target_is_tagged_and_listed_on_its_tag(
    client: AsyncClient, acting_user, session
):
    """PUT /tools/{tool}/{tool_id}/tags works for EVERY Tool member and for
    nothing that is not a tool, and every tool's own read path serves the
    assignment back. Bulk editing reaches every taggable kind — each tool, and
    each sub-resource through the tool that governs it — and the tag's own page
    lists every one of them back.

    The tools derive from the enum — the feature toggles from ``Tool`` and the
    entities from ``TOOL_FACTORIES`` — so a new tool is exercised here the
    moment it exists. A tool with no factory fails at import of
    ``app.testing``, once, naming itself.
    """
    from app.core.tools import KINDS, TAGGABLE_EXTRAS, Tool
    from app.testing import (
        create_calendar_event,
        create_collection,
        create_form_response,
        create_tool_entity,
        create_wiki_page,
        enable_all_tools,
    )

    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    await enable_all_tools(session, a.initiative)
    tag = await create_tag(session, a.guild)
    tools = {
        tool: await create_tool_entity(session, tool, a.initiative, a.user)
        for tool in Tool
    }

    for tool, entity in tools.items():
        response = await client.put(
            a.g(f"/tools/{tool.value}/{entity.id}/tags"),
            headers=a.headers,
            json={"tag_ids": [tag.id]},
        )
        assert response.status_code == 200, (tool, response.text)
        assert [t["id"] for t in response.json()] == [tag.id], tool
    response = await client.put(
        a.g("/tools/task/1/tags"), headers=a.headers, json={"tag_ids": []}
    )
    assert response.status_code == 404

    # Every tool's own read path serves the assignment back. Asked of all of
    # them rather than one: a tag lives in the shared edge table now, so what
    # differs between one tool's listing and the next is only whether it
    # remembered to ask for them.
    for tool, entity in tools.items():
        listing = await client.get(a.g(f"/{tool.route_segment}/"), headers=a.headers)
        assert listing.status_code == 200, (tool, listing.text)
        body = listing.json()
        rows = body["items"] if isinstance(body, dict) else body
        (row,) = [r for r in rows if r["id"] == entity.id]
        assert [t["id"] for t in row["tags"]] == [tag.id], tool

    bulk_tag = await create_tag(session, a.guild)
    extras = {
        "task": await create_task(session, tools[Tool.project]),
        "calendar_event": await create_calendar_event(
            session, tools[Tool.calendar], a.user
        ),
        "collection": await create_collection(
            session, a.initiative, a.user, files=[tools[Tool.file]]
        ),
        "wiki_page": await create_wiki_page(session, tools[Tool.wiki], a.user),
        "form_response": await create_form_response(session, tools[Tool.form], a.user),
    }
    assert set(extras) == set(TAGGABLE_EXTRAS)
    targets = {tool.value: entity for tool, entity in tools.items()} | extras

    for target, entity in targets.items():
        response = await client.post(
            a.g("/tags/bulk"),
            headers=a.headers,
            json={
                "target_type": target,
                "target_ids": [entity.id],
                "add_tag_ids": [bulk_tag.id],
            },
        )
        assert response.status_code == 200, (target, response.text)

    counts = await client.get(a.g(f"/tags/{bulk_tag.id}/counts"), headers=a.headers)
    assert counts.status_code == 200, counts.text
    assert counts.json()["counts"] == {target: 1 for target in targets}

    for target, entity in targets.items():
        listed = await client.get(
            a.g(f"/tags/{bulk_tag.id}/entities"),
            headers=a.headers,
            params={"kind": target},
        )
        assert listed.status_code == 200, (target, listed.text)
        body = listed.json()
        assert body["total_count"] == 1, target
        (item,) = body["items"]
        assert (item["entity_type"], item["entity_id"]) == (target, entity.id)
        # A collection lives in no one instance of a tool, so it names none.
        assert bool(item["tool_title"]) is not KINDS[target].standalone, target


async def test_a_tool_plugins_rows_are_tagged_as_a_tools_are(
    client: AsyncClient, acting_user, session
):
    """A tool plug-in's tool row is tagged and has its thread switched through
    the generic routes, its item is tagged by the bulk edit, and both are
    counted and listed on the tag's page, each addressed by its tool."""
    import sqlalchemy as sa

    seat = await acting_user(guild_role=CommunityRole.superadmin, initiative=True)
    await install_tool_plugin(client, session, seat)
    tools, group, counter = await add_counter(
        session, seat.guild.id, seat.initiative.id
    )
    (tool,) = tools.installed
    (item_kind,) = (child.value for child in tool.children)
    tag = await create_tag(session, seat.guild)

    response = await client.put(
        seat.g(f"/tools/{tool.kind}/{group}/tags"),
        headers=seat.headers,
        json={"tag_ids": [tag.id]},
    )
    assert response.status_code == 200, response.text
    assert [t["id"] for t in response.json()] == [tag.id]
    response = await client.put(
        seat.g(f"/tools/{tool.kind}/{group}/comments"),
        headers=seat.headers,
        json={"comments_enabled": False},
    )
    assert response.json() == {"comments_enabled": False}, response.text
    assert (
        await session.exec(
            sa.select(tool.table.c.comments_enabled).where(tool.table.c.id == group)
        )
    ).scalar_one() is False
    # An item is not a tool.
    response = await client.put(
        seat.g(f"/tools/{item_kind}/{counter}/tags"),
        headers=seat.headers,
        json={"tag_ids": [tag.id]},
    )
    assert response.status_code == 404, response.text

    response = await client.post(
        seat.g("/tags/bulk"),
        headers=seat.headers,
        json={
            "target_type": item_kind,
            "target_ids": [counter],
            "add_tag_ids": [tag.id],
        },
    )
    assert response.json() == {"updated_count": 1}, response.text

    counts = await client.get(seat.g(f"/tags/{tag.id}/counts"), headers=seat.headers)
    assert counts.json()["counts"] == {tool.kind: 1, item_kind: 1}, counts.text
    for kind, row_id in ((tool.kind, group), (item_kind, counter)):
        listed = await client.get(
            seat.g(f"/tags/{tag.id}/entities"),
            headers=seat.headers,
            params={"kind": kind},
        )
        assert [
            (i["entity_type"], i["entity_id"], i["tool"], i["tool_id"], i["tool_title"])
            for i in listed.json()["items"]
        ] == [(kind, row_id, tool.kind, group, "Scores")], listed.text


async def test_a_tags_page_lists_one_kind_by_name_leaving_out_the_archive(
    client: AsyncClient, acting_user, session
):
    """A tag's page lists one kind at a time — a taggable kind it must be
    told — a page at a time, in name order, and its count for the kind is the
    list's own total. It lists what each tool's own list shows by default: an
    archived project is in its archive, and so is everything inside it."""
    from datetime import datetime

    from app.testing import assign_tag, create_project

    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    tag = await create_tag(session, a.guild)
    for title in ("Charlie", "alpha", "Bravo"):
        task = await create_task(session, a.project, title=title)
        await assign_tag(session, task, tag, commit=True)

    first = await client.get(
        a.g(f"/tags/{tag.id}/entities"),
        headers=a.headers,
        params={"kind": "task", "page_size": 2},
    )
    assert first.status_code == 200, first.text
    body = first.json()
    assert [item["title"] for item in body["items"]] == ["alpha", "Bravo"]
    assert body["total_count"] == 3
    assert body["has_next"] is True
    assert {item["tool_title"] for item in body["items"]} == {a.project.name}

    second = await client.get(
        a.g(f"/tags/{tag.id}/entities"),
        headers=a.headers,
        params={"kind": "task", "page_size": 2, "page": 2},
    )
    assert [item["title"] for item in second.json()["items"]] == ["Charlie"]
    assert second.json()["has_next"] is False

    missing = await client.get(a.g(f"/tags/{tag.id}/entities"), headers=a.headers)
    assert missing.status_code == 422
    untaggable = await client.get(
        a.g(f"/tags/{tag.id}/entities"), headers=a.headers, params={"kind": "comment"}
    )
    assert untaggable.status_code == 404

    archive_tag = await create_tag(session, a.guild)
    live_task = await create_task(session, a.project, title="live")
    await assign_tag(session, live_task, archive_tag, commit=True)
    archived_task = await create_task(
        session, a.project, title="put away", archived_at=datetime.now(UTC)
    )
    await assign_tag(session, archived_task, archive_tag, commit=True)
    shelved = await create_project(
        session, a.initiative, a.user, archived_at=datetime.now(UTC)
    )
    await assign_tag(session, shelved, archive_tag, commit=True)
    inside = await create_task(session, shelved, title="inside")
    await assign_tag(session, inside, archive_tag, commit=True)

    counts = await client.get(a.g(f"/tags/{archive_tag.id}/counts"), headers=a.headers)
    assert counts.status_code == 200, counts.text
    assert counts.json()["counts"] == {"task": 1}
    listed = await client.get(
        a.g(f"/tags/{archive_tag.id}/entities"),
        headers=a.headers,
        params={"kind": "task"},
    )
    assert [item["entity_id"] for item in listed.json()["items"]] == [live_task.id]
