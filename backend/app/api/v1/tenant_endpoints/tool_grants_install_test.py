"""Sharing, called by an installed plug-in on the real-role client.

An install changes a resource's sharing through the same route a person
does, under ``sharing:write``, with the tool's write scope and the roster
reads a share makes, and only where its rung on the resource would let a
person share. ``sharing:read`` is what shows it a resource's grants.
"""

from __future__ import annotations

import json
from typing import Any

from sqlmodel import select

from app.core.messages import PluginMessages
from app.core.tools import Tool
from app.models.tenant.resource_grant import ResourceAccessLevel, ResourceGrant
from app.testing import (
    create_project,
    create_resource_grant,
    guild_url,
    route_session_to_guild,
)
from app.testing.plugin_clients import (
    assert_names_nobody,
    install_headers,
    install_plugin,
    lift_person_and_guild_ids,
)

SHARE = ["projects:write", "sharing:write", "members:read", "initiatives:read"]


async def _open_project(session: Any, installed: Any, level: str = "read") -> Any:
    """A project of the seat's, shared with every member of the install's
    initiative at ``level``."""
    project = await create_project(
        session, installed.placed, installed.seat.user, name="The seat's"
    )
    await create_resource_grant(
        session, project, all_initiative_members=True, level=ResourceAccessLevel(level)
    )
    return project


async def _seat_ref(client: Any, session: Any, installed: Any, headers: dict) -> str:
    """What the install calls the seat, from the owner of a project it reads."""
    project = await _open_project(session, installed)
    read = await client.get(
        guild_url(installed.guild.id, f"/projects/{project.id}"), headers=headers
    )
    assert read.status_code == 200, read.text
    return read.json()["owner_id"]


async def _own_project(client: Any, installed: Any, headers: dict, **extra) -> Any:
    return await client.post(
        guild_url(installed.guild.id, "/projects"),
        headers=headers,
        json={"name": "The plug-in's", "initiative_id": installed.placed.id, **extra},
    )


async def _grant_rows(
    session: Any, guild_id: int, resource_id: int, tool: Tool = Tool.project
) -> set[tuple]:
    await route_session_to_guild(session, guild_id)
    rows = (
        await session.exec(
            select(ResourceGrant).where(
                ResourceGrant.resource_type == tool.value,
                ResourceGrant.resource_id == resource_id,
            )
        )
    ).all()
    return {
        (g.level, g.user_id, g.plugin_install_id, g.all_initiative_members)
        for g in rows
    }


async def test_an_install_shares_what_it_owns_with_the_scopes_it_carries(
    client, session, acting_user, role_session
):
    """It shares what it owns, and what it creates as it creates it. Sharing
    asks ``sharing:write``, the tool's write scope and the roster reads too,
    and a create naming grants without ``sharing:write`` shares nothing.
    Writing a project is not the rung to share it: sharing is the owner's, as
    deleting is. ``sharing:read`` is what shows it a resource's grants; who
    owns it is reported either way."""
    await lift_person_and_guild_ids(session)
    installed = await install_plugin(
        session,
        acting_user,
        role_session,
        granted=[*SHARE, "projects:read", "sharing:read"],
    )
    headers = install_headers(installed, SHARE)
    gid = installed.guild.id
    seat_ref = await _seat_ref(client, session, installed, headers)
    created = await _own_project(client, installed, headers)
    assert created.status_code == 201, created.text
    project_id = created.json()["id"]
    grants_url = guild_url(gid, f"/projects/{project_id}/grants")

    shared = await client.put(
        grants_url,
        headers=headers,
        json=[
            {"all_initiative_members": True, "level": "write"},
            {"user_id": seat_ref, "level": "read"},
        ],
    )
    assert shared.status_code == 200, shared.text
    reported = {
        (g["level"], g["user_id"], g["plugin_install_id"], g["all_initiative_members"])
        for g in shared.json()["grants"]
    }
    assert reported == {
        ("owner", None, installed.plugin.id, False),
        ("write", None, None, True),
        ("read", seat_ref, None, False),
    }
    assert_names_nobody(shared.text, [installed.seat.user.id, gid])
    assert await _grant_rows(session, gid, project_id) == {
        (ResourceAccessLevel.owner, None, installed.plugin.id, False),
        (ResourceAccessLevel.write, None, None, True),
        (ResourceAccessLevel.read, installed.seat.user.id, None, False),
    }

    for scopes in (
        ["projects:write", "members:read", "initiatives:read"],
        [s for s in SHARE if s != "members:read"],
        [*(s for s in SHARE if s != "projects:write"), "projects:read"],
    ):
        refused = await client.put(
            grants_url,
            headers=install_headers(installed, scopes),
            json=[{"all_initiative_members": True, "level": "read"}],
        )
        assert refused.status_code == 403, (scopes, refused.text)
        assert refused.json()["code"] == PluginMessages.SCOPE_REQUIRED, scopes

    project = await _open_project(session, installed, level="write")
    before = await _grant_rows(session, gid, project.id)
    refused = await client.put(
        guild_url(gid, f"/projects/{project.id}/grants"),
        headers=headers,
        json=[{"all_initiative_members": True, "level": "write"}],
    )
    assert refused.status_code == 403, refused.text
    denied, body = Tool.project.owner_required(), refused.json()
    assert (body["code"], body["params"]) == (denied.code, denied.params)
    assert await _grant_rows(session, gid, project.id) == before

    created = await _own_project(
        client,
        installed,
        headers,
        grants=[{"all_initiative_members": True, "level": "read"}],
    )
    assert created.status_code == 201, created.text
    assert await _grant_rows(session, gid, created.json()["id"]) == {
        (ResourceAccessLevel.owner, None, installed.plugin.id, False),
        (ResourceAccessLevel.read, None, None, True),
    }
    refused = await _own_project(
        client,
        installed,
        install_headers(installed, ["projects:write"]),
        grants=[{"all_initiative_members": True, "level": "read"}],
    )
    assert refused.status_code == 403, refused.text
    assert refused.json()["code"] == PluginMessages.SHARING_NOT_AVAILABLE

    project = await _open_project(session, installed)
    for sees in (False, True):
        read = await client.get(
            guild_url(gid, f"/projects/{project.id}"),
            headers=install_headers(
                installed, ["projects:read", *(["sharing:read"] if sees else [])]
            ),
        )
        assert read.status_code == 200, read.text
        body = read.json()
        assert bool(body["grants"]) is sees
        assert isinstance(body["owner_id"], str)


async def test_an_install_shares_an_upload_with_a_person_it_names(
    client, session, acting_user, role_session
):
    """An upload's sharing is read with its request, as a create's body is, so
    a person in it is the install's reference for them; their row id names
    nobody."""
    await lift_person_and_guild_ids(session)
    scopes = [*SHARE, "files:write"]
    installed = await install_plugin(session, acting_user, role_session, granted=scopes)
    headers = install_headers(installed, scopes)
    gid = installed.guild.id
    seat_ref = await _seat_ref(client, session, installed, headers)

    def upload(person: Any):
        return client.post(
            guild_url(gid, "/files/upload"),
            headers=headers,
            data={
                "name": "Map",
                "initiative_id": str(installed.placed.id),
                "grants": json.dumps([{"user_id": person, "level": "read"}]),
            },
            files={"file": ("map.txt", b"Vallaki", "text/plain")},
        )

    shared = await upload(seat_ref)
    assert shared.status_code == 201, shared.text
    assert await _grant_rows(session, gid, shared.json()["id"], Tool.file) == {
        (ResourceAccessLevel.owner, None, installed.plugin.id, False),
        (ResourceAccessLevel.read, installed.seat.user.id, None, False),
    }
    refused = await upload(installed.seat.user.id)
    assert refused.status_code == 422, refused.text
