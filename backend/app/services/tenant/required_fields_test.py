"""Required fields: a page layout marks fields a person must fill in.

A person adding an item gives each one, and cannot empty one once it is
filled; an item that lacks one keeps it until a person fills it. A plug-in
acting as itself, an import and a repeating task's next one are not held to
it.
"""

from typing import Any

from httpx2 import AsyncClient
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.messages import ToolLayoutMessages
from app.core.tools import Tool
from app.models.platform.guild import CommunityRole
from app.models.tenant.property import PropertyType
from app.services.tenant import task_types as task_types_service
from app.testing import (
    create_calendar,
    create_calendar_event,
    create_collection,
    create_file,
    create_post,
    create_project,
    create_property_definition,
    create_resource_grant,
    create_tag,
    create_task,
    guild_url,
    route_session_to_guild,
    switch_tools,
)
from app.testing.plugin_clients import install_headers, install_plugin

MISSING = ToolLayoutMessages.REQUIRED_FIELDS_MISSING


def _required(field: str) -> dict[str, Any]:
    return {"type": "field", "props": {"field": field, "required": True}}


async def _require(
    client: AsyncClient,
    a: Any,
    params: dict[str, Any],
    kind: str,
    *side: dict[str, Any],
    task_type_id: int | None = None,
) -> None:
    """Lay out ``kind``'s page with ``side`` as its side column."""
    payload: dict[str, Any] = {"kind": kind, "definition": {"side": list(side)}}
    if task_type_id is not None:
        payload["task_type_id"] = task_type_id
    saved = await client.put(
        a.g("/layouts"), params=params, json=payload, headers=a.headers
    )
    assert saved.status_code == 200, saved.text


async def _task_type(session: AsyncSession, a: Any, project_id: int) -> int:
    await route_session_to_guild(session, a.guild.id)
    type_id = (await task_types_service.list_types(session, project_id))[0].id
    assert type_id is not None
    return type_id


async def _require_on_tasks(
    client: AsyncClient, session: AsyncSession, a: Any, *side: dict[str, Any]
) -> int:
    """Require ``side`` on the project's task page; its type's id."""
    type_id = await _task_type(session, a, a.project.id)
    await _require(
        client,
        a,
        {"tool": "project", "tool_id": a.project.id},
        "task",
        *side,
        task_type_id=type_id,
    )
    return type_id


def _refused(response: Any, *fields: str) -> None:
    assert response.status_code == 400, response.text
    assert response.json()["code"] == MISSING
    assert response.json()["params"]["fields"].split("\n") == list(fields)


# -- The layout ---------------------------------------------------------------


async def test_only_what_a_person_fills_in_and_items_carry_can_be_required(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """A title, a type, a plug-in's field, a status or a checkbox are never
    asked of a person, and a property only of the items that carry it: a
    collection's properties are what its file page requires. A file joins the collection with
    it and cannot empty it; the file already in it lacks it, and may still be
    changed."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    first = await create_file(session, a.initiative, a.user)
    second = await create_file(session, a.initiative, a.user)
    checkbox = await create_tag(
        session, a.guild, initiative=a.initiative, type=PropertyType.checkbox
    )
    collection = await create_collection(session, a.initiative, a.user, files=[first])
    credit = await create_property_definition(
        session, a.initiative, name="Credit", collection=collection
    )
    type_id = await _task_type(session, a, a.project.id)

    not_allowed = "TOOL_LAYOUTS_KIND_NOT_ALLOWED"
    cases = {
        "a title": (_required("title"), not_allowed),
        "a type": (_required("type"), not_allowed),
        "a plug-in's field": (_required("plugin:3:ci.state"), not_allowed),
        "a status": ({"type": "status", "props": {"required": True}}, not_allowed),
        "a checkbox": (_required(f"tag:{checkbox.id}"), None),
        "a collection's properties": (_required(f"property:{credit.id}"), None),
    }
    saved: dict[str, tuple[int, Any]] = {}
    for case, (part, detail) in cases.items():
        response = await client.put(
            a.g("/layouts"),
            params={"tool": "project", "tool_id": a.project.id},
            json={
                "kind": "task",
                "task_type_id": type_id,
                "definition": {"side": [part]},
            },
            headers=a.headers,
        )
        if response.status_code != 400 or (
            detail is not None and response.json()["code"] != detail
        ):
            saved[case] = (response.status_code, response.json())
    assert not saved, saved

    await _require(
        client,
        a,
        {"tool": "collection", "tool_id": collection.id},
        "file",
        _required(f"property:{credit.id}"),
    )
    url = a.g(f"/collections/{collection.id}/files")

    refused = await client.post(url, json={"file_ids": [second.id]}, headers=a.headers)
    _refused(refused, "Credit")

    added = await client.post(
        url,
        json={
            "file_ids": [second.id],
            "properties": [{"property_id": credit.id, "value": "Ada"}],
        },
        headers=a.headers,
    )
    assert added.status_code == 200, added.text

    cleared = await client.put(
        f"{url}/{second.id}/properties", json={"values": []}, headers=a.headers
    )
    _refused(cleared, "Credit")
    kept = await client.put(
        f"{url}/{first.id}/properties", json={"values": []}, headers=a.headers
    )
    assert kept.status_code == 200, kept.text


# -- Tasks --------------------------------------------------------------------


async def test_a_task_is_held_to_what_its_type_requires(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """A filled required field cannot be emptied. A task made before keeps what
    it lacks: it is edited as before, and its repeat makes the next one without
    it. A person adding a task gives each required field, and a required
    checklist takes one item, one at a time or in bulk. A required tag in the
    trash requires nothing."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    size = await create_tag(
        session, a.guild, initiative=a.initiative, name="Size", type=PropertyType.text
    )
    recurring = (
        await client.post(
            a.g("/tasks"),
            json={
                "project_id": a.project.id,
                "title": "Water the plants",
                "due_date": "2099-01-01T09:00:00Z",
                "recurrence": "FREQ=WEEKLY",
            },
            headers=a.headers,
        )
    ).json()
    filled = await create_task(session, a.project, description="Filled")
    await create_resource_grant(session, a.project, all_initiative_members=True)
    await client.put(
        a.g(f"/tags/values/task/{filled.id}"),
        json={"tags": [{"tag_id": size.id, "value": "Large"}]},
        headers=a.headers,
    )
    page = (_required("description"), _required(f"tag:{size.id}"))
    type_id = await _require_on_tasks(client, session, a, *page)

    cleared = await client.patch(
        a.g(f"/tasks/{filled.id}"), json={"description": "  "}, headers=a.headers
    )
    _refused(cleared, "description")
    taken_off = await client.put(
        a.g(f"/tags/values/task/{filled.id}"), json={"tags": []}, headers=a.headers
    )
    _refused(taken_off, "Size")
    in_bulk = await client.post(
        a.g("/tags/bulk"),
        json={
            "target_type": "task",
            "target_ids": [filled.id],
            "add_tags": [],
            "remove_tag_ids": [size.id],
        },
        headers=a.headers,
    )
    _refused(in_bulk, "Size")
    changed = await client.patch(
        a.g(f"/tasks/{filled.id}"),
        json={"description": "Still here"},
        headers=a.headers,
    )
    assert changed.status_code == 200, changed.text

    renamed = await client.patch(
        a.g(f"/tasks/{recurring['id']}"),
        json={"title": "Water them"},
        headers=a.headers,
    )
    assert renamed.status_code == 200, renamed.text
    done = await client.patch(
        a.g(f"/tasks/{recurring['id']}"),
        json={"status_category": "done"},
        headers=a.headers,
    )
    assert done.status_code == 200, done.text
    listed = await client.get(
        a.g("/tasks"), params={"project_id": a.project.id}, headers=a.headers
    )
    # The repeating task, the filled one, and the repeat's next one.
    assert len(listed.json()["items"]) == 3, listed.text

    await _require_on_tasks(
        client, session, a, *page, {"type": "dates", "props": {"required": True}}
    )
    task = {"project_id": a.project.id, "title": "Plan"}
    refused = await client.post(a.g("/tasks"), json=task, headers=a.headers)
    _refused(refused, "description", "Size", "dates")
    added = await client.post(
        a.g("/tasks"),
        json={
            **task,
            "description": "What and why",
            "due_date": "2099-01-01T09:00:00Z",
            "tags": [{"tag_id": size.id, "value": "Large"}],
        },
        headers=a.headers,
    )
    assert added.status_code == 201, added.text

    await _require_on_tasks(client, session, a, _required("checklist"))
    packing = {"project_id": a.project.id, "title": "Pack"}
    empty = await client.post(
        a.g("/tasks"), json={**packing, "checklist": []}, headers=a.headers
    )
    _refused(empty, "checklist")
    packed = await client.post(
        a.g("/tasks"),
        json={**packing, "checklist": [{"text": "Tent"}]},
        headers=a.headers,
    )
    assert packed.status_code == 201, packed.text
    emptied = await client.patch(
        a.g(f"/tasks/{packed.json()['id']}"),
        json={"checklist": []},
        headers=a.headers,
    )
    _refused(emptied, "checklist")

    await _require_on_tasks(client, session, a, *page)
    trashed = await client.delete(a.g(f"/tags/{size.id}"), headers=a.headers)
    assert trashed.status_code == 204, trashed.text
    # The page still saves as it is, and asks only for what remains.
    await _require(
        client,
        a,
        {"tool": "project", "tool_id": a.project.id},
        "task",
        *page,
        task_type_id=type_id,
    )
    refused = await client.post(a.g("/tasks"), json=task, headers=a.headers)
    _refused(refused, "description")


# -- A change of type or project ------------------------------------------------


async def _types(session: AsyncSession, a: Any, project_id: int) -> list[int]:
    await route_session_to_guild(session, a.guild.id)
    ids = [t.id for t in await task_types_service.list_types(session, project_id)]
    assert all(each is not None for each in ids)
    return [each for each in ids if each is not None]


async def test_a_task_given_another_type_meets_its_page(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """The values it is given join the ones it held. Every task of a series
    given the type meets its page too: the description reaches every task of
    the series; one task's Size does not, so the first task would be of the
    type without it."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    size, note = [
        await create_property_definition(
            session, a.initiative, name=name, project=a.project
        )
        for name in ("Size", "Note")
    ]
    plain, _, other, *_ = await _types(session, a, a.project.id)
    await _require(
        client,
        a,
        {"tool": "project", "tool_id": a.project.id},
        "task",
        _required("description"),
        _required(f"property:{size.id}"),
        task_type_id=other,
    )
    task = (
        await client.post(
            a.g("/tasks"),
            json={
                "project_id": a.project.id,
                "title": "Sort the shed",
                "task_type_id": plain,
                "properties": [{"property_id": note.id, "value": "Mind the wasps"}],
            },
            headers=a.headers,
        )
    ).json()
    url = a.g(f"/tasks/{task['id']}")

    refused = await client.patch(url, json={"task_type_id": other}, headers=a.headers)
    _refused(refused, "description", "Size")

    retyped = await client.patch(
        url,
        json={
            "task_type_id": other,
            "description": "Everything off the floor",
            "properties": [{"property_id": size.id, "value": "Large"}],
            "merge_properties": True,
        },
        headers=a.headers,
    )
    assert retyped.status_code == 200, retyped.text
    assert retyped.json()["task_type_id"] == other
    held = {each["name"]: each["value"] for each in retyped.json()["properties"]}
    assert held == {"Size": "Large", "Note": "Mind the wasps"}

    first = (
        await client.post(
            a.g("/tasks"),
            json={
                "project_id": a.project.id,
                "title": "Water the plants",
                "task_type_id": plain,
                "due_date": "2099-01-01T09:00:00Z",
                "recurrence": "FREQ=WEEKLY",
            },
            headers=a.headers,
        )
    ).json()
    done = await client.patch(
        a.g(f"/tasks/{first['id']}"),
        json={"status_category": "done"},
        headers=a.headers,
    )
    assert done.status_code == 200, done.text
    listed = await client.get(
        a.g("/tasks"), params={"project_id": a.project.id}, headers=a.headers
    )
    nxt = next(
        each
        for each in listed.json()["items"]
        if each["id"] not in (first["id"], task["id"])
    )
    retype = {
        "task_type_id": other,
        "description": "Every pot, not just the big ones",
        "properties": [{"property_id": size.id, "value": "Large"}],
        "merge_properties": True,
    }

    every = await client.patch(
        a.g(f"/tasks/{nxt['id']}"), json={**retype, "scope": "all"}, headers=a.headers
    )
    _refused(every, "Size")

    alone = await client.patch(
        a.g(f"/tasks/{nxt['id']}"), json={**retype, "scope": "this"}, headers=a.headers
    )
    assert alone.status_code == 200, alone.text


async def test_a_moved_task_meets_its_page_in_the_destination(
    client: AsyncClient, session: AsyncSession, acting_user
):
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    there = await create_project(session, a.initiative, a.user, name="There")
    here_size = await create_property_definition(
        session, a.initiative, name="Size", project=a.project
    )
    there_size = await create_property_definition(
        session, a.initiative, name="Size", project=there
    )
    destination = (await _types(session, a, there.id))[0]
    await _require(
        client,
        a,
        {"tool": "project", "tool_id": there.id},
        "task",
        _required(f"property:{there_size.id}"),
        task_type_id=destination,
    )

    async def made(**fields: Any) -> int:
        response = await client.post(
            a.g("/tasks"),
            json={"project_id": a.project.id, "title": "Haul", **fields},
            headers=a.headers,
        )
        assert response.status_code == 201, response.text
        return response.json()["id"]

    # Its own project's Size is carried across by name and type.
    carried = await made(properties=[{"property_id": here_size.id, "value": "Small"}])
    moved = await client.post(
        a.g(f"/tasks/{carried}/move"),
        json={"target_project_id": there.id},
        headers=a.headers,
    )
    assert moved.status_code == 200, moved.text

    lacking = await made()
    refused = await client.post(
        a.g(f"/tasks/{lacking}/move"),
        json={"target_project_id": there.id},
        headers=a.headers,
    )
    _refused(refused, "Size")
    assert refused.json()["params"]["keys"] == f"property:{there_size.id}"

    given = await client.post(
        a.g(f"/tasks/{lacking}/move"),
        json={
            "target_project_id": there.id,
            "changes": {
                "properties": [{"property_id": there_size.id, "value": "Huge"}],
                "merge_properties": True,
            },
        },
        headers=a.headers,
    )
    assert given.status_code == 200, given.text
    assert given.json()["project_id"] == there.id


async def test_a_plugin_acting_as_itself_is_not_held_to_a_page(
    client: AsyncClient, session: AsyncSession, acting_user, role_session
):
    """It adds, retypes and moves a task without meeting a page a person is
    held to."""
    granted = ["projects:read", "projects:write"]
    installed = await install_plugin(
        session, acting_user, role_session, granted=granted
    )
    seat = installed.seat
    headers = install_headers(installed, granted)

    async def project(name: str) -> int:
        made = await client.post(
            guild_url(installed.guild.id, "/projects"),
            json={"name": name, "initiative_id": installed.placed.id},
            headers=headers,
        )
        assert made.status_code == 201, made.text
        return made.json()["id"]

    here, there = await project("Here"), await project("There")
    plain, _, other, *_ = await _types(session, seat, here)
    for project_id, type_id in (
        (here, plain),
        (here, other),
        (there, (await _types(session, seat, there))[0]),
    ):
        await _require(
            client,
            seat,
            {"tool": "project", "tool_id": project_id},
            "task",
            _required("description"),
            task_type_id=type_id,
        )
    task = {"project_id": here, "title": "Made by the plug-in"}

    made = await client.post(
        guild_url(installed.guild.id, "/tasks"), json=task, headers=headers
    )
    assert made.status_code == 201, made.text

    by_a_person = await client.post(seat.g("/tasks"), json=task, headers=seat.headers)
    _refused(by_a_person, "description")

    retyped = await client.patch(
        guild_url(installed.guild.id, f"/tasks/{made.json()['id']}"),
        json={"task_type_id": other},
        headers=headers,
    )
    assert retyped.status_code == 200, retyped.text
    moved = await client.post(
        guild_url(installed.guild.id, f"/tasks/{made.json()['id']}/move"),
        json={"target_project_id": there},
        headers=headers,
    )
    assert moved.status_code == 200, moved.text


# -- Events and posts -----------------------------------------------------------


async def _calendar(session: AsyncSession, a: Any) -> Any:
    await switch_tools(session, a.initiative, {Tool.calendar: True})
    return await create_calendar(session, a.initiative, a.user)


async def test_an_event_and_a_post_are_added_with_what_their_pages_require(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """An imported event, and a copy of one, are not held to the page: a copy
    is the event's own machinery, and keeps what it lacks. A post made before
    its tags were required is tagged and untagged as before."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    calendar = await _calendar(session, a)
    await _require(
        client,
        a,
        {"tool": "calendar", "initiative_id": a.initiative.id},
        "calendar_event",
        _required("location"),
        _required("attendees"),
    )
    event = {
        "calendar_id": calendar.id,
        "title": "Standup",
        "start_at": "2099-10-20T12:00:00Z",
        "end_at": "2099-10-20T13:00:00Z",
    }

    refused = await client.post(a.g("/calendar-events"), json=event, headers=a.headers)
    _refused(refused, "location", "attendees")

    added = await client.post(
        a.g("/calendar-events"),
        json={**event, "location": "Room 4", "attendee_ids": [a.user.id]},
        headers=a.headers,
    )
    assert added.status_code == 201, added.text

    emptied = await client.put(
        a.g(f"/calendar-events/{added.json()['id']}/attendees"),
        json=[],
        headers=a.headers,
    )
    _refused(emptied, "attendees")

    ics = (
        "BEGIN:VCALENDAR\r\n"
        "VERSION:2.0\r\n"
        "BEGIN:VEVENT\r\n"
        "UID:one@example.com\r\n"
        "SUMMARY:Imported\r\n"
        "DTSTART:20991020T120000Z\r\n"
        "DTEND:20991020T130000Z\r\n"
        "END:VEVENT\r\n"
        "END:VCALENDAR"
    )
    imported = await client.post(
        a.g("/calendar-events/import"),
        json={"calendar_id": calendar.id, "ics_content": ics},
        headers=a.headers,
    )
    assert imported.status_code == 200, imported.text
    assert imported.json()["events_created"] == 1, imported.text
    made = await create_calendar_event(session, calendar, a.user)
    copied = await client.post(
        a.g(f"/calendar-events/{made.id}/duplicate"), headers=a.headers
    )
    assert copied.status_code == 201, copied.text

    await switch_tools(session, a.initiative, {Tool.post: True})
    tag = await create_tag(session, a.guild)
    await _require(
        client,
        a,
        {"tool": "post", "initiative_id": a.initiative.id},
        "post",
        _required("tags"),
    )
    post = {"name": "Hello", "initiative_id": a.initiative.id}

    refused = await client.post(a.g("/posts"), json=post, headers=a.headers)
    _refused(refused, "tags")

    posted = await client.post(
        a.g("/posts"), json={**post, "tags": [{"tag_id": tag.id}]}, headers=a.headers
    )
    assert posted.status_code == 201, posted.text

    untagged = await client.put(
        a.g(f"/tags/values/post/{posted.json()['id']}"),
        json={"tags": []},
        headers=a.headers,
    )
    _refused(untagged, "tags")
    older = await create_post(session, a.initiative, a.user)
    untouched = await client.put(
        a.g(f"/tags/values/post/{older.id}"), json={"tags": []}, headers=a.headers
    )
    assert untouched.status_code == 200, untouched.text
