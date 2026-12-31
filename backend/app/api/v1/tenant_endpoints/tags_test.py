"""Behavioral tests for tag assignment — the shared service path, the bulk
endpoint, soft-delete interaction, and the cross-initiative isolation gate.
"""

from datetime import UTC

from httpx2 import AsyncClient
from sqlmodel import select

from app.models.platform.guild import CommunityRole
from app.models.tenant.property import PropertyType
from app.models.tenant.tag import Tag, TagValue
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
        select(TagValue.tag_id).where(
            TagValue.entity_type == "task", TagValue.entity_id == task_id
        )
    )
    return set(result.all())


async def test_task_tags_are_set_and_bulk_edited_by_whoever_may_write(
    client: AsyncClient, acting_user, session
):
    """Setting a task's tags replaces them and drops repeats; a bulk edit adds
    idempotently, keeping unrelated tags, and removes, and needs an operation.

    Every member, even one in no initiative, creates a community tag; only
    the community's admins rename, recolor and trash one, and only they purge
    it (the RESTRICTIVE RLS policy). A trashed tag id is invalid everywhere — the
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
        json={"tags": [{"tag_id": tag.id}, {"tag_id": other.id}, {"tag_id": tag.id}]},
    )
    assert response.status_code == 200
    assert {t["id"] for t in response.json()["tags"]} == {tag.id, other.id}
    response = await client.patch(
        a.g(f"/tasks/{task.id}"),
        headers=a.headers,
        json={"tags": [{"tag_id": other.id}]},
    )
    assert response.status_code == 200
    assert await _task_tag_ids(session, a.guild.id, task.id) == {other.id}

    keep = await create_tag(session, a.guild)
    added = await create_tag(session, a.guild)
    tasks = [await create_task(session, a.project) for _ in range(3)]
    first = tasks[0]
    seed = await client.patch(
        a.g(f"/tasks/{first.id}"),
        headers=a.headers,
        json={"tags": [{"tag_id": keep.id}]},
    )
    assert seed.status_code == 200
    response = await client.post(
        a.g("/tags/bulk"),
        headers=a.headers,
        json={
            "target_type": "task",
            "target_ids": [t.id for t in tasks],
            "add_tags": [{"tag_id": added.id}],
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
        member.g("/tags"),
        headers=member.headers,
        json={"name": "Folk Tag", "color": "#112233"},
    )
    assert created.status_code == 201
    trashed_id = created.json()["id"]
    for refused in (
        await client.patch(
            member.g(f"/tags/{trashed_id}"),
            headers=member.headers,
            json={"name": "Folk Tag Renamed"},
        ),
        await client.delete(member.g(f"/tags/{trashed_id}"), headers=member.headers),
    ):
        assert refused.status_code == 403, refused.text
        assert refused.json()["code"] == "COMMUNITY_ADMIN_REQUIRED"
    renamed = await client.patch(
        a.g(f"/tags/{trashed_id}"),
        headers=a.headers,
        json={"name": "Folk Tag Renamed", "color": "#445566"},
    )
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "Folk Tag Renamed"
    # A preset is kept by its name; nothing else but a hex is a colour.
    recolored = await client.patch(
        a.g(f"/tags/{trashed_id}"), headers=a.headers, json={"color": "Purple"}
    )
    assert recolored.json()["color"] == "purple"
    refused = await client.patch(
        a.g(f"/tags/{trashed_id}"), headers=a.headers, json={"color": "puce"}
    )
    assert refused.status_code == 422
    trashed = await client.delete(a.g(f"/tags/{trashed_id}"), headers=a.headers)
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
            json={"tags": [{"tag_id": refused_id}]},
        )
        assert response.status_code == 400
        assert response.json()["code"] == "INVALID_TAG_IDS"
    response = await client.post(
        a.g("/tags/bulk"),
        headers=a.headers,
        json={
            "target_type": "task",
            "target_ids": [untagged.id],
            "add_tags": [{"tag_id": trashed_id}],
        },
    )
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_TAG_IDS"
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
            "add_tags": [{"tag_id": tag.id}],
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
        json={"tags": [{"tag_id": tag.id}]},
    )
    assert response.status_code == 404
    response = await client.put(
        member.g(f"/tags/values/project/{a.project.id}"),
        headers=member.headers,
        json={"tags": [{"tag_id": tag.id}]},
    )
    assert response.status_code == 404
    response = await client.post(
        member.g("/tags/bulk"),
        headers=member.headers,
        json={
            "target_type": "task",
            "target_ids": [untagged.id],
            "add_tags": [{"tag_id": tag.id}],
        },
    )
    assert response.status_code == 404
    assert await _task_tag_ids(session, a.guild.id, untagged.id) == set()


async def test_a_bulk_edit_steps_counters_and_changes_options_from_what_each_holds(
    client: AsyncClient, acting_user, session
):
    """Steps and option changes apply to each thing's value as it stands, so
    two of them both count, and leave its other tags as they are; a tag put on
    without a value goes where it is not and leaves one held as it is; a tag
    is changed or stepped once, and alone."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    counter = await create_tag(session, a.guild, type=PropertyType.counter)
    picks = await create_tag(session, a.guild, type=PropertyType.multi_select)
    plain = await create_tag(session, a.guild)
    tasks = [await create_task(session, a.project) for _ in range(2)]
    seeded = await client.patch(
        a.g(f"/tasks/{tasks[0].id}"),
        headers=a.headers,
        json={
            "tags": [
                {"tag_id": counter.id, "value": 5},
                {"tag_id": picks.id, "value": ["a"]},
                {"tag_id": plain.id},
            ]
        },
    )
    assert seeded.status_code == 200, seeded.text

    async def edit(**body):
        return await client.post(
            a.g("/tags/bulk"),
            headers=a.headers,
            json={"target_type": "task", "target_ids": [t.id for t in tasks], **body},
        )

    for _ in range(2):
        stepped = await edit(
            steps=[{"tag_id": counter.id, "up": True}],
            options=[{"tag_id": picks.id, "add": ["b"], "remove": ["a"]}],
        )
        assert stepped.status_code == 200, stepped.text
    kept = await edit(add_tags=[{"tag_id": counter.id}, {"tag_id": plain.id}])
    assert kept.status_code == 200, kept.text
    read = [
        (await client.get(a.g(f"/tasks/{t.id}"), headers=a.headers)).json()["tags"]
        for t in tasks
    ]
    assert [{t["id"]: t["value"] for t in tags} for tags in read] == [
        {counter.id: 7, picks.id: ["b"], plain.id: None},
        {counter.id: 2, picks.id: ["b"], plain.id: None},
    ]
    twice = await edit(
        steps=[{"tag_id": counter.id, "up": True}], remove_tag_ids=[counter.id]
    )
    assert twice.status_code == 422


async def test_every_tool_and_tag_target_is_tagged_and_listed_on_its_tag(
    client: AsyncClient, acting_user, session
):
    """PUT /tags/values/{target}/{id} works for EVERY Tool member and for
    nothing that is not a kind, and every tool's own read path serves the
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
            a.g(f"/tags/values/{tool.value}/{entity.id}"),
            headers=a.headers,
            json={"tags": [{"tag_id": tag.id}]},
        )
        assert response.status_code == 200, (tool, response.text)
        assert [t["id"] for t in response.json()["items"]] == [tag.id], tool
    response = await client.put(
        a.g("/tags/values/nothing/1"), headers=a.headers, json={"tags": []}
    )
    assert response.status_code == 404

    # Every tool's own read path serves the assignment back. Asked of all of
    # them rather than one: a tag lives in the shared edge table now, so what
    # differs between one tool's listing and the next is only whether it
    # remembered to ask for them.
    for tool, entity in tools.items():
        listing = await client.get(a.g(f"/{tool.route_segment}"), headers=a.headers)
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
                "add_tags": [{"tag_id": bulk_tag.id}],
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
        seat.g(f"/tags/values/{tool.kind}/{group}"),
        headers=seat.headers,
        json={"tags": [{"tag_id": tag.id}]},
    )
    assert response.status_code == 200, response.text
    assert [t["id"] for t in response.json()["items"]] == [tag.id]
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
    response = await client.post(
        seat.g("/tags/bulk"),
        headers=seat.headers,
        json={
            "target_type": item_kind,
            "target_ids": [counter],
            "add_tags": [{"tag_id": tag.id}],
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


async def test_a_tag_merges_into_another_with_its_values_options_and_filters(
    client: AsyncClient, acting_user, session
):
    """The other tag gains its options by value and its values, the newest
    standing where a thing carries both; a layout naming it names the other,
    once, and a preset's filters follow; it goes to the trash. Merging into
    itself or across types is refused, and so is a member's merge."""
    from app.db.soft_delete_filter import select_including_deleted
    from app.models.tenant.property import PropertyType
    from app.models.tenant.tool_layout import ToolLayout

    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)

    def options(*values: str) -> list[dict]:
        return [{"value": value, "label": value.title()} for value in values]

    stage = await create_tag(
        session,
        a.guild,
        name="Stage",
        type=PropertyType.select,
        options=options("draft", "review"),
    )
    status = await create_tag(
        session,
        a.guild,
        name="Status",
        type=PropertyType.select,
        options=options("draft", "done"),
    )
    plain = await create_tag(session, a.guild)
    one, two = (
        await create_task(session, a.project),
        await create_task(session, a.project),
    )

    async def tag(task, tag_id: int, value: str) -> None:
        response = await client.put(
            a.g(f"/tags/values/task/{task.id}"),
            headers=a.headers,
            json={"tags": [{"tag_id": tag_id, "value": value}]},
        )
        assert response.status_code == 200, response.text

    await tag(one, stage.id, "review")
    await tag(two, status.id, "done")
    # Added after, so it is the newer value on the task carrying both.
    response = await client.post(
        a.g("/tags/bulk"),
        headers=a.headers,
        json={
            "target_type": "task",
            "target_ids": [two.id],
            "add_tags": [{"tag_id": stage.id, "value": "draft"}],
        },
    )
    assert response.status_code == 200, response.text
    laid_out = await client.put(
        a.g("/layouts"),
        params={"tool": "project", "tool_id": a.project.id},
        headers=a.headers,
        json={
            "kind": "table",
            "definition": {
                "columns": ["title", f"tag:{stage.id}", f"tag:{status.id}"],
                "presets": [
                    {
                        "slug": "staged",
                        "name": "Staged",
                        "filters": {
                            "tag_ids": [stage.id],
                            "properties": [
                                {"tag_id": stage.id, "op": "eq", "value": "review"}
                            ],
                        },
                    }
                ],
            },
        },
    )
    assert laid_out.status_code == 200, laid_out.text

    for source, target, code, detail in (
        (stage, stage, 400, "TAG_MERGE_INTO_ITSELF"),
        (stage, plain, 400, "TAG_MERGE_TYPES_DIFFER"),
    ):
        refused = await client.post(
            a.g(f"/tags/{source.id}/merge"),
            headers=a.headers,
            json={"tag_id": target.id},
        )
        assert refused.status_code == code, refused.text
        assert refused.json()["code"] == detail
    # Two tags on nothing, which every member sees.
    spare = await create_tag(session, a.guild)
    member = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    refused = await client.post(
        member.g(f"/tags/{plain.id}/merge"),
        headers=member.headers,
        json={"tag_id": spare.id},
    )
    assert refused.status_code == 403, refused.text

    merged = await client.post(
        a.g(f"/tags/{stage.id}/merge"), headers=a.headers, json={"tag_id": status.id}
    )
    assert merged.status_code == 200, merged.text
    assert [o["value"] for o in merged.json()["options"]] == ["draft", "done", "review"]

    ids = {"one": one.id, "two": two.id, "into": status.id, "gone": stage.id}
    project_id = a.project.id
    session.expire_all()
    values = await session.exec(
        select(TagValue.entity_id, TagValue.tag_id, TagValue.value_text)
    )
    assert sorted(values.all()) == sorted(
        [(ids["one"], ids["into"], "review"), (ids["two"], ids["into"], "draft")]
    )
    trashed = await session.scalar(
        select_including_deleted(Tag.deleted_at).where(Tag.id == ids["gone"])
    )
    assert trashed is not None
    definition = (
        await session.exec(
            select(ToolLayout.definition).where(
                ToolLayout.tool == "project", ToolLayout.tool_id == project_id
            )
        )
    ).one()
    assert definition["columns"] == ["title", f"tag:{ids['into']}"]
    filters = definition["presets"][0]["filters"]
    assert filters["tag_ids"] == [ids["into"]]
    assert filters["properties"] == [
        {"tag_id": ids["into"], "op": "eq", "value": "review"}
    ]


async def test_an_initiatives_tag_is_its_managers_to_set_up_and_moves_between_places(
    client: AsyncClient, acting_user, session
):
    """A member of an initiative makes a tag there, and a name is its place's
    alone; only its managers reshape it, though a member may add an option.
    A move first counts what it takes the tag off, takes the right to set up
    both places, and takes the tag off what the new place does not reach."""
    from app.testing import assign_tag, create_project

    manager = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    member = await acting_user(
        guild_role=CommunityRole.member,
        guild=manager.guild,
        initiative=manager.initiative,
        initiative_role="member",
    )
    outsider = await acting_user(guild_role=CommunityRole.member, guild=manager.guild)
    elsewhere = await create_initiative(session, manager.guild, manager.user)
    home = manager.initiative

    made = await client.post(
        member.g("/tags"),
        headers=member.headers,
        json={
            "name": "Stage",
            "initiative_id": home.id,
            "type": "select",
            "options": [{"value": "draft", "label": "Draft"}],
        },
    )
    assert made.status_code == 201, made.text
    stage = made.json()
    assert stage["initiative_id"] == home.id
    # The same name is free in another place, and taken in this one.
    elsewhere_too = await client.post(
        manager.g("/tags"),
        headers=manager.headers,
        json={"name": "stage", "initiative_id": elsewhere.id},
    )
    assert elsewhere_too.status_code == 201, elsewhere_too.text
    taken = await client.post(
        manager.g("/tags"),
        headers=manager.headers,
        json={"name": "STAGE", "initiative_id": home.id},
    )
    assert taken.status_code == 409
    refused = await client.post(
        outsider.g("/tags"),
        headers=outsider.headers,
        json={"name": "Not mine", "initiative_id": home.id},
    )
    assert refused.status_code == 403, refused.text

    url = f"/tags/{stage['id']}"
    renamed = await client.patch(
        member.g(url), headers=member.headers, json={"name": "Phase"}
    )
    assert renamed.status_code == 403, renamed.text
    assert renamed.json()["code"] == "INITIATIVE_MANAGER_REQUIRED"
    picked = await client.patch(
        member.g(url),
        headers=member.headers,
        json={"options": [{"value": "done", "label": "Done"}]},
    )
    assert picked.status_code == 200, picked.text
    assert [o["value"] for o in picked.json()["options"]] == ["draft", "done"]
    renamed = await client.patch(
        manager.g(url), headers=manager.headers, json={"name": "Phase"}
    )
    assert renamed.status_code == 200, renamed.text

    tag = (await session.exec(select(Tag).where(Tag.id == stage["id"]))).one()
    here = await create_task(session, manager.project)
    await assign_tag(session, here, tag, commit=True, value_text="draft")
    there = await create_task(
        session, await create_project(session, elsewhere, manager.user)
    )
    await assign_tag(session, there, tag, commit=True, value_text="done")

    preview = await client.get(
        manager.g(f"{url}/move-preview"),
        headers=manager.headers,
        params={"initiative_id": elsewhere.id},
    )
    assert preview.json() == {"leaving": 1}, preview.text
    # Only an admin sets up the community's tags.
    refused = await client.patch(
        manager.g(url), headers=manager.headers, json={"to_community": True}
    )
    assert refused.status_code == 403, refused.text
    moved = await client.patch(
        manager.g(url),
        headers=manager.headers,
        json={"initiative_id": elsewhere.id, "name": "Stage"},
    )
    assert moved.status_code == 409, moved.text  # taken there
    moved = await client.patch(
        manager.g(url), headers=manager.headers, json={"initiative_id": elsewhere.id}
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["initiative_id"] == elsewhere.id
    there_id = there.id
    session.expire_all()
    carried = await session.exec(
        select(TagValue.entity_id).where(TagValue.tag_id == stage["id"])
    )
    assert carried.all() == [there_id]


async def test_a_tag_is_seen_by_everyone_in_its_place_whatever_it_is_on(
    client: AsyncClient, acting_user, session
):
    """A community's tag is listed for every member, on something they cannot
    see or only on something in the trash, and its page shows them nothing it
    is on. An initiative's tag is there for its own people alone, in the list
    and in search. A dropdown tag counts each choice apart."""
    from app.models.tenant.property import PropertyType
    from app.testing import assign_tag

    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    outsider = await acting_user(
        guild_role=CommunityRole.member, guild=a.guild, initiative=True
    )
    hidden = await create_tag(session, a.guild, name="Hidden")
    trashed = await create_tag(session, a.guild, name="Trashed")
    await create_tag(session, a.guild, name="Inside", initiative=a.initiative)
    await create_tag(session, a.guild, name="Unused")
    stage = await create_tag(
        session,
        a.guild,
        name="Stage",
        type=PropertyType.multi_select,
        options=[
            {"value": "draft", "label": "Draft"},
            {"value": "done", "label": "Done"},
        ],
    )
    task, other = (
        await create_task(session, a.project),
        await create_task(session, a.project),
    )
    await assign_tag(session, task, hidden, commit=True)
    await assign_tag(session, task, stage, commit=True, value_json=["draft", "done"])
    await assign_tag(session, other, stage, commit=True, value_json=["draft"])
    binned = await create_task(session, a.project)
    await assign_tag(session, binned, trashed, commit=True)
    gone = await client.delete(a.g(f"/tasks/{binned.id}"), headers=a.headers)
    assert gone.status_code == 204, gone.text

    async def names(actor) -> set[str]:
        response = await client.get(actor.g("/tags"), headers=actor.headers)
        assert response.status_code == 200, response.text
        return {t["name"] for t in response.json()["items"]}

    listed = await client.get(a.g("/tags"), headers=a.headers)
    uses = {t["name"]: t["uses"] for t in listed.json()["items"]}
    assert (uses["Hidden"], uses["Unused"], uses["Stage"]) == (1, 0, 2)
    everyones = {"Hidden", "Trashed", "Unused", "Stage"}
    assert everyones | {"Inside"} <= await names(a)
    seen = await names(outsider)
    assert everyones <= seen and "Inside" not in seen
    carried = await client.get(
        outsider.g(f"/tags/{hidden.id}/counts"), headers=outsider.headers
    )
    assert carried.json()["counts"] == {}, carried.text

    for choice, count in (("draft", 2), ("done", 1)):
        counts = await client.get(
            a.g(f"/tags/{stage.id}/counts"),
            headers=a.headers,
            params={"choice": choice},
        )
        assert counts.json()["counts"] == {"task": count}, (choice, counts.text)
