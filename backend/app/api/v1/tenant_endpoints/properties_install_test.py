"""The custom property routes an installed plug-in calls.

``PUT /properties/{target}/{id}`` answers to the write scope of the tool that
governs the item, and a person-valued property names the person by the
install's own reference for them, on the way in and on the way out. The
definitions answer to ``properties``, and are read with any tool's scope too.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from app.core.messages import InitiativeMessages, PluginMessages, PropertyMessages
from app.core.tools import Tool
from app.models.tenant.metadata import MetadataType
from app.services.marketplace import plugin_refs
from app.testing import (
    create_guild_plugin,
    create_property_definition,
    guild_of,
    guild_url,
    route_session_to_guild,
    switch_tools,
)
from app.testing.plugin_clients import (
    assert_names_nobody,
    install_headers,
    install_plugin,
    lift_person_and_guild_ids,
)


async def _file(client: Any, session: Any, installed: Any, headers: dict) -> int:
    created = await client.post(
        guild_url(installed.guild.id, "/files"),
        headers=headers,
        json={"name": "The plug-in's", "initiative_id": installed.placed.id},
    )
    assert created.status_code == 201, created.text
    return created.json()["id"]


async def _task(client: Any, session: Any, installed: Any, headers: dict) -> int:
    project = await client.post(
        guild_url(installed.guild.id, "/projects"),
        headers=headers,
        json={"name": "The plug-in's", "initiative_id": installed.placed.id},
    )
    assert project.status_code == 201, project.text
    task = await client.post(
        guild_url(installed.guild.id, "/tasks"),
        headers=headers,
        json={"project_id": project.json()["id"], "title": "The plug-in's"},
    )
    assert task.status_code == 201, task.text
    return task.json()["id"]


async def _event(client: Any, session: Any, installed: Any, headers: dict) -> int:
    await route_session_to_guild(session, guild_of(installed.placed))
    await switch_tools(session, installed.placed, {Tool.calendar: True})
    calendar = await client.post(
        guild_url(installed.guild.id, "/calendars"),
        headers=headers,
        json={"name": "The plug-in's", "initiative_id": installed.placed.id},
    )
    assert calendar.status_code == 201, calendar.text
    start = datetime.now(UTC).replace(microsecond=0) + timedelta(days=1)
    event = await client.post(
        guild_url(installed.guild.id, "/calendar-events"),
        headers=headers,
        json={
            "calendar_id": calendar.json()["id"],
            "title": "The plug-in's",
            "start_at": start.isoformat(),
            "end_at": (start + timedelta(hours=1)).isoformat(),
        },
    )
    assert event.status_code == 201, event.text
    return event.json()["id"]


#: Per target: the tool's scopes, how to make an item the install may write,
#: and the route it is read from.
_KINDS = {
    "file": ("files", _file, "/files"),
    "task": ("projects", _task, "/tasks"),
    "calendar_event": ("calendars", _event, "/calendar-events"),
}


async def test_values_need_the_tools_write_and_name_people_by_reference(
    client, session, acting_user, role_session
):
    """Setting a value needs the write scope of the tool that governs the
    item, and a plug-in signs for nobody. A person-valued property is set
    and read by the install's reference for them, while a person reads the
    row id it is stored as, and a signature's signer is that same reference;
    a person named any other way is a 422. A file list filter names a person
    by reference too."""
    await lift_person_and_guild_ids(session)
    # The person has to be a member of the item's initiative, which the
    # service reads from the roster.
    scopes = [
        *(
            f"{tool}:{level}"
            for tool, _, _ in _KINDS.values()
            for level in ("read", "write")
        ),
        "initiatives:read",
        "members:read",
    ]
    installed = await install_plugin(session, acting_user, role_session, granted=scopes)
    headers = install_headers(installed, scopes)
    guild_id = installed.guild.id
    hidden_ids = [installed.seat.user.id, guild_id]
    note, owner, approved = [
        await create_property_definition(
            session, installed.placed, name=name, type=type_
        )
        for name, type_ in (
            ("Note", MetadataType.text),
            ("Owner", MetadataType.user_reference),
            ("Approved", MetadataType.signature),
        )
    ]
    # What the install calls the seat, a member of the initiative it is
    # placed in.
    members = await client.get(guild_url(guild_id, "/users/search"), headers=headers)
    assert members.status_code == 200, members.text
    [seat] = members.json()["items"]
    assert isinstance(seat["id"], str)
    seat_ref = seat["id"]

    items = {}
    for kind, (tool, make, route) in _KINDS.items():
        item_id = items[kind] = await make(client, session, installed, headers)
        url = guild_url(guild_id, f"/properties/{kind}/{item_id}")
        path = guild_url(guild_id, f"{route}/{item_id}")
        body = {"values": [{"property_id": note.id, "value": "Set by the plug-in"}]}

        read_only = await client.put(
            url, headers=install_headers(installed, [f"{tool}:read"]), json=body
        )
        assert read_only.status_code == 403, (kind, read_only.text)
        assert read_only.json()["code"] == PluginMessages.SCOPE_REQUIRED
        written = await client.put(url, headers=headers, json=body)
        assert written.status_code == 200, (kind, written.text)
        [value] = written.json()["items"]
        assert value["property_id"] == note.id
        assert value["value"] == "Set by the plug-in"
        signed = await client.put(
            url,
            headers=headers,
            json={"values": [{"property_id": approved.id, "value": "A plug-in"}]},
        )
        assert signed.status_code == 403, (kind, signed.text)
        assert signed.json()["code"] == PropertyMessages.SIGNER_ONLY

        written = await client.put(
            url,
            headers=headers,
            json={"values": [{"property_id": owner.id, "value": seat_ref}]},
        )
        assert written.status_code == 200, (kind, written.text)
        [value] = written.json()["items"]
        assert value["value"]["id"] == seat_ref
        assert_names_nobody(written.text, hidden_ids)
        read = await client.get(path, headers=headers)
        assert read.status_code == 200, (kind, read.text)
        [value] = read.json()["properties"]
        assert value["value"]["id"] == seat_ref
        assert_names_nobody(read.text, hidden_ids)
        # A person reads the same value as the row id it is stored as.
        as_person = await client.get(path, headers=installed.seat.headers)
        assert as_person.status_code == 200, (kind, as_person.text)
        [value] = as_person.json()["properties"]
        assert value["value"]["id"] == installed.seat.user.id
        signed = await client.put(
            url,
            headers=installed.seat.headers,
            json={
                "values": [{"property_id": approved.id, "value": "Seat"}],
                "merge": True,
            },
        )
        assert signed.status_code == 200, (kind, signed.text)
        read = await client.get(path, headers=headers)
        values = {p["property_id"]: p["value"] for p in read.json()["properties"]}
        assert values[approved.id]["user"]["id"] == seat_ref
        assert_names_nobody(read.text, hidden_ids)

    other = await create_guild_plugin(
        session,
        installed.guild,
        installed.seat.user,
        definition={
            "plugin_kind": "service",
            "service": {"public_id": "tests.token-client-two", "protocol": 1},
        },
        listing_uid="TOKENCLIENT002",
    )
    # The seat, as another install knows them.
    foreign = await plugin_refs.ensure_plugin_ref(
        guild_id=guild_id,
        public_id=other.definition["service"]["public_id"],
        user_id=installed.seat.user.id,
    )
    file_id = items["file"]
    for named in (foreign, installed.seat.user.id, "uplu_" + "x" * 32):
        response = await client.put(
            guild_url(guild_id, f"/properties/file/{file_id}"),
            headers=headers,
            json={"values": [{"property_id": owner.id, "value": named}]},
        )
        assert response.status_code == 422, (named, response.text)
        assert response.json()["code"] == PluginMessages.REFERENCE_UNKNOWN

    def _filters(op: str, value: Any) -> dict:
        return {
            "conditions": json.dumps(
                [
                    {
                        "field": "property_values",
                        "op": op,
                        "value": {"property_id": owner.id, "value": value},
                    }
                ]
            )
        }

    files = guild_url(guild_id, "/files")
    named = await client.get(files, headers=headers, params=_filters("eq", seat_ref))
    assert named.status_code == 200, named.text
    assert [f["id"] for f in named.json()["items"]] == [file_id]
    for unknown in (installed.seat.user.id, "uplu_" + "x" * 32):
        refused = await client.get(
            files, headers=headers, params=_filters("eq", unknown)
        )
        assert refused.status_code == 422, (unknown, refused.text)
        assert refused.json()["code"] == PluginMessages.REFERENCE_UNKNOWN
    # Asking whether anyone is set names nobody.
    unset = await client.get(files, headers=headers, params=_filters("is_null", True))
    assert unset.status_code == 200, unset.text
    # A person filters by the row id as before.
    as_person = await client.get(
        files,
        headers=installed.seat.headers,
        params=_filters("eq", installed.seat.user.id),
    )
    assert as_person.status_code == 200, as_person.text


async def test_definitions_are_read_with_any_tool_and_written_with_their_owners(
    client, session, acting_user, role_session
):
    """The initiative's definitions are read with any tool's scope and
    written with ``properties``: placed in the initiative, the install
    creates and adds options as a member does; reshaping or removing one is
    a manager's. A collection's metadata is written with the files scope, and
    a project's with the projects scope, as are its values on the project's
    tasks."""
    scopes = ["files:write", "projects:write", "properties:write"]
    installed = await install_plugin(session, acting_user, role_session, granted=scopes)
    guild_id = installed.guild.id
    url = guild_url(guild_id, "/property-definitions")
    stage = await create_property_definition(
        session,
        installed.placed,
        name="Stage",
        type=MetadataType.select,
        options=[{"value": "draft", "label": "Draft"}],
    )

    by_tool = await client.get(
        url, headers=install_headers(installed, ["projects:read"])
    )
    assert by_tool.status_code == 200, by_tool.text
    [listed] = by_tool.json()["items"]
    assert listed["id"] == stage.id
    assert [option["value"] for option in listed["options"]] == ["draft"]
    unrelated = await client.get(
        url, headers=install_headers(installed, ["members:read"])
    )
    assert unrelated.status_code == 403, unrelated.text

    body = {
        "initiative_id": installed.placed.id,
        "name": "Client",
        "type": "select",
        "options": [{"value": "acme", "label": "Acme"}],
    }
    refused = await client.post(
        url, headers=install_headers(installed, ["properties:read"]), json=body
    )
    assert refused.status_code == 403, refused.text
    assert refused.json()["code"] == PluginMessages.SCOPE_REQUIRED
    properties = install_headers(installed, ["properties:write"])
    created = await client.post(url, headers=properties, json=body)
    assert created.status_code == 201, created.text
    definition_url = f"{url}/{created.json()['id']}"
    added = await client.patch(
        definition_url,
        headers=properties,
        json={"options": [{"value": "globex", "label": "Globex"}]},
    )
    assert added.status_code == 200, added.text
    assert [o["value"] for o in added.json()["definition"]["options"]] == [
        "acme",
        "globex",
    ]
    renamed = await client.patch(
        definition_url, headers=properties, json={"name": "Customer"}
    )
    assert renamed.status_code == 403, renamed.text
    assert renamed.json()["code"] == InitiativeMessages.MANAGER_REQUIRED

    files = install_headers(installed, ["files:write"])
    file_id = await _file(client, session, installed, files)
    collection = await client.post(
        guild_url(guild_id, "/collections"),
        headers=files,
        json={
            "initiative_id": installed.placed.id,
            "name": "The plug-in's",
            "file_ids": [file_id],
        },
    )
    assert collection.status_code == 201, collection.text
    collection_id = collection.json()["id"]
    body = {
        "initiative_id": installed.placed.id,
        "collection_id": collection_id,
        "name": "Score",
        "type": "scale",
    }
    refused = await client.post(url, headers=properties, json=body)
    assert refused.status_code == 403, refused.text
    assert refused.json()["code"] == PluginMessages.SCOPE_REQUIRED
    created = await client.post(url, headers=files, json=body)
    assert created.status_code == 201, created.text
    written = await client.put(
        guild_url(guild_id, f"/collections/{collection_id}/files/{file_id}/metadata"),
        headers=files,
        json={"values": [{"property_id": created.json()["id"], "value": 42}]},
    )
    assert written.status_code == 200, written.text
    assert [v["value"] for v in written.json()["items"]] == [42]

    projects = install_headers(installed, ["projects:write"])
    project = await client.post(
        guild_url(guild_id, "/projects"),
        headers=projects,
        json={"name": "The plug-in's", "initiative_id": installed.placed.id},
    )
    assert project.status_code == 201, project.text
    project_id = project.json()["id"]
    task = await client.post(
        guild_url(guild_id, "/tasks"),
        headers=projects,
        json={"project_id": project_id, "title": "The plug-in's"},
    )
    assert task.status_code == 201, task.text
    body = {
        "initiative_id": installed.placed.id,
        "project_id": project_id,
        "name": "Points",
        "type": "number",
    }
    refused = await client.post(url, headers=properties, json=body)
    assert refused.status_code == 403, refused.text
    assert refused.json()["code"] == PluginMessages.SCOPE_REQUIRED
    created = await client.post(url, headers=projects, json=body)
    assert created.status_code == 201, created.text
    written = await client.put(
        guild_url(guild_id, f"/properties/task/{task.json()['id']}"),
        headers=projects,
        json={"values": [{"property_id": created.json()["id"], "value": 8}]},
    )
    assert written.status_code == 200, written.text
    assert [(v["value"], v["project_id"]) for v in written.json()["items"]] == [
        (8, project_id)
    ]
