"""Deleting and duplicating a tool, proved once for every tool.

``DELETE /{tool}/{id}`` is mounted from the resource-access registry
(``tenant_endpoints/tool_lifecycle.py``), so the cases walk the ``Tool`` enum
and a new tool is exercised here the moment it exists. What goes into the trash
with it is ``soft_delete_test``'s; restoring it is ``trash_test``'s.

``POST /{tool}/{id}/duplicate`` is mounted for every tool in
``tool_copy.TOOL_COPIERS``, and its shared steps are proved here per tool; what
each tool carries inside it is that tool's own test. So is the duplicate of a
row inside a tool (``resource_access.SUB_TOOLS``), which each sub-tool routes
itself.
"""

import pytest
from httpx2 import AsyncClient
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.resource_access import SUB_TOOLS, governing_tool, parent_column
from app.api.tool_copy import TOOL_COPIERS
from app.api.v1.tenant_endpoints.tool_lists import TOOL_LISTS
from app.core.tools import Tool
from app.models.platform.guild import CommunityRole
from app.models.tenant.calendar_event import CalendarEvent
from app.models.tenant.collection import Collection
from app.models.tenant.comment import Comment
from app.models.tenant.form import FormResponse
from app.models.tenant.resource_grant import ResourceAccessLevel
from app.models.tenant.task import Task
from app.models.tenant.wiki import WikiPage
from app.services.tenant.lifecycle_tree import CASCADE_CHILDREN
from app.services.tenant.tags import TAG_LINKS
from app.testing import (
    assign_tag,
    create_calendar_event,
    create_initiative,
    create_resource_grant,
    create_tag,
    create_task,
    create_tool_entity,
    create_wiki_page,
    enable_all_tools,
    grant_role_permission,
    refusal_body,
    route_session_to_guild,
)


async def _members(acting_user, a, count: int):
    """``count`` plain members of ``a``'s initiative."""
    return [
        await acting_user(
            guild_role=CommunityRole.member,
            guild=a.guild,
            initiative=a.initiative,
            initiative_role="member",
        )
        for _ in range(count)
    ]


async def test_only_the_owner_deletes_a_tool_and_the_room_is_told(
    client: AsyncClient, session: AsyncSession, acting_user, monkeypatch
):
    """Writing to a tool is not enough to delete it."""
    from app.services.content_sockets import sockets

    a = await acting_user(guild_role=CommunityRole.member, initiative=True)
    (b,) = await _members(acting_user, a, 1)
    await enable_all_tools(session, a.initiative)
    signalled: list[tuple] = []
    monkeypatch.setattr(sockets, "signal", lambda *args: signalled.append(args))

    for tool in Tool:
        entity = await create_tool_entity(session, tool, a.initiative, a.user)
        await create_resource_grant(
            session, entity, level=ResourceAccessLevel.write, user=b.user
        )
        path = f"/{tool.route_segment}/{entity.id}"

        refused = await client.delete(b.g(path), headers=b.headers)
        assert refused.status_code == 403, (tool, refused.text)
        still = await client.get(a.g(path), headers=a.headers)
        assert still.status_code == 200, tool

        signalled.clear()
        response = await client.delete(a.g(path), headers=a.headers)
        assert response.status_code == 204, (tool, response.text)
        assert signalled == [(a.guild.id, tool, entity.id, "deleted")]
        gone = await client.get(a.g(path), headers=a.headers)
        assert gone.status_code == 404, tool


async def test_a_copy_takes_write_or_a_template_and_keeps_its_sharing_beside(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Copying takes write (or a template) and the right to create; a copy
    keeps its sharing beside the original and its tags anywhere; an
    initiative that keeps its content in is copied only beside itself."""
    a = await acting_user(guild_role=CommunityRole.member, initiative=True)
    reader, writer = await _members(acting_user, a, 2)
    await enable_all_tools(session, a.initiative)
    elsewhere = await enable_all_tools(
        session, await create_initiative(session, a.guild, a.user)
    )
    paths: dict[Tool, str] = {}

    async def copy(path: str, person, name: str | None = None) -> tuple[int, dict]:
        response = await client.post(path, headers=person.headers, json={"name": name})
        return response.status_code, response.json()

    for tool in TOOL_COPIERS:
        entity = await create_tool_entity(
            session, tool, a.initiative, a.user, name="Plan"
        )
        for person, level in ((reader, "read"), (writer, "write")):
            await create_resource_grant(
                session, entity, level=ResourceAccessLevel(level), user=person.user
            )
        await assign_tag(
            session, entity, await create_tag(session, a.guild), commit=True
        )
        path = paths[tool] = a.g(f"/{tool.route_segment}/{entity.id}/duplicate")

        assert await copy(path, reader) == (403, refusal_body(tool.write_required())), (
            tool
        )
        assert await copy(path, writer) == (403, refusal_body(tool.create_denied())), (
            tool
        )

        beside = await client.post(path, headers=a.headers)
        moved = await client.post(
            path, headers=a.headers, json={"target_initiative_id": elsewhere.id}
        )
        # A file's name may carry a sigil, as its filename may; no other may.
        sigil = await client.post(path, headers=a.headers, json={"name": "Plan #2"})
        if tool is Tool.file:
            assert sigil.status_code == 201, sigil.text
        else:
            assert sigil.json()["code"] == "RESERVED_SIGIL_IN_NAME", tool
        assert beside.status_code == 201, (tool, beside.text)
        assert moved.status_code == 201, (tool, moved.text)
        beside, moved = beside.json(), moved.json()
        assert (beside["name"], beside["initiative_id"]) == (
            "Plan (Copy)",
            a.initiative.id,
        )
        assert (moved["name"], moved["initiative_id"]) == ("Plan", elsewhere.id)
        assert any(g["user_id"] == writer.user.id for g in beside["grants"]), tool
        assert not any(g["user_id"] == writer.user.id for g in moved["grants"])
        assert len(beside["tags"]) == len(moved["tags"]) == 1, tool

        await grant_role_permission(session, a.initiative, f"create_{tool.plural}")
        assert (await copy(path, writer, "By the writer"))[0] == 201, tool
        if hasattr(entity, "is_template"):
            await route_session_to_guild(session, a.guild.id)
            entity.is_template = True
            session.add(entity)
            await session.commit()
            assert (await copy(path, reader, "From the template"))[0] == 201, tool

    await client.patch(
        a.g(f"/initiatives/{a.initiative.id}"),
        headers=a.headers,
        json={"keep_content_in": True},
    )
    for tool, path in paths.items():
        kept = await client.post(
            path, headers=a.headers, json={"target_initiative_id": elsewhere.id}
        )
        assert kept.json()["code"] == "INITIATIVE_CONTENT_KEPT_IN", (tool, kept.text)
        again = await client.post(path, headers=a.headers, json={"name": "Plan again"})
        assert again.status_code == 201, (tool, again.text)


@pytest.mark.always
def test_every_table_inside_a_tool_is_copied_or_left_on_purpose():
    """A table filed under a tool is either copied with it or, like its
    comments, stays with the original. A new one fails here until its copier
    says which."""
    from app.db.base import MODELS_BY_TABLE

    offenders = []
    for tool, copier in TOOL_COPIERS.items():
        children = CASCADE_CHILDREN.get(TOOL_LISTS[tool].model.__table__, ())
        inside = {MODELS_BY_TABLE[edge.table.name] for edge in children}
        if inside - {Comment} != (copier.copies | copier.leaves) & inside or not (
            copier.leaves <= inside
        ):
            offenders.append(tool)
    assert not offenders, offenders


#: Where each row inside a tool is addressed, and how one called ``name`` is made.
CHILDREN = {
    Task: ("tasks", lambda s, tool, user, name: create_task(s, tool, title=name)),
    CalendarEvent: (
        "calendar-events",
        lambda s, tool, user, name: create_calendar_event(s, tool, user, title=name),
    ),
    WikiPage: (
        "wiki-pages",
        lambda s, tool, user, name: create_wiki_page(s, tool, user, title=name),
    ),
    # Not duplicated: a collection is gathered, not copied, and a response is
    # a person's answers.
    Collection: None,
    FormResponse: None,
}


async def test_a_row_inside_a_tool_is_copied_beside_itself_by_its_writers(
    client: AsyncClient, session: AsyncSession, acting_user
):
    a = await acting_user(guild_role=CommunityRole.member, initiative=True)
    (reader,) = await _members(acting_user, a, 1)
    await enable_all_tools(session, a.initiative)
    # As long as the column takes, so the copy's name has to be shortened.
    name = "Plan" + "n" * 251

    for model in SUB_TOOLS:
        entry = CHILDREN[model]
        if entry is None:
            continue
        segment, make = entry
        column = SUB_TOOLS[model].name
        length = model.__table__.c[column].type.length
        expected = (name[: length - 7] if length else name) + " (Copy)"
        tool = await create_tool_entity(
            session, governing_tool(model.__tablename__), a.initiative, a.user
        )
        row = await make(session, tool, a.user, name)
        tagged = any(spec.entity is model for spec in TAG_LINKS.values())
        if tagged:
            await assign_tag(
                session, row, await create_tag(session, a.guild), commit=True
            )
        await create_resource_grant(
            session, tool, level=ResourceAccessLevel.read, user=reader.user
        )
        path = a.g(f"/{segment}/{row.id}/duplicate")

        refused = await client.post(path, headers=reader.headers)
        copied = await client.post(path, headers=a.headers)

        assert refused.status_code == 403, (model, refused.text)
        assert copied.status_code == 201, (model, copied.text)
        body = copied.json()
        assert body["id"] != row.id
        assert (body[column], body[parent_column(model)]) == (expected, tool.id)
        assert len(body.get("tags", [])) == int(tagged), model
