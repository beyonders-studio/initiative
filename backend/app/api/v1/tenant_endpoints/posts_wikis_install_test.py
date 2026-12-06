"""Posts, wikis and collections as an installed plug-in calls them.

Each test installs a plug-in the way a community does (``install_plugin``: placed in
initiative A and not in B, granted scopes by the seat), seals an installation
token for it, and calls the routes that name a scope: the list, read, create
and update of posts and wikis, a post's pin, a wiki's pages, and a
collection's files under the files scopes.
"""

from __future__ import annotations

import io
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlmodel import select

from app.core.messages import PluginMessages
from app.core.relationships import RelationshipType
from app.core.tools import Tool
from app.db import post_commit
from app.db.soft_delete_filter import select_including_deleted
from app.main import plugin_openapi
from app.models.tenant.collection import Collection
from app.models.tenant.post import Post
from app.models.tenant.resource_grant import ResourceAccessLevel, ResourceGrant
from app.testing import (
    create_post,
    create_post_poll,
    create_relationship,
    create_resource_grant,
    create_wiki,
    create_wiki_page,
    guild_of,
    guild_url,
    lexical_body,
    png_bytes,
    route_session_to_guild,
    switch_tools,
)
from app.testing.plugin_clients import (
    assert_names_nobody,
    install_headers,
    install_plugin,
    lift_person_and_guild_ids,
)


@dataclass(frozen=True)
class _Tool:
    """What the tests below vary per tool."""

    plural: str
    #: What a grant on one calls it.
    resource_type: str
    #: Makes one open to its initiative's members, as its seat.
    make: Callable[..., Awaitable[Any]]
    #: A change the tool's PATCH takes, and the field it shows up in.
    patch: dict[str, Any]


TOOLS = [
    _Tool("posts", "post", create_post, {"name": "Renamed"}),
    _Tool("wikis", "wiki", create_wiki, {"name": "Renamed"}),
]


async def _switch_on(session: Any, tool: _Tool, *initiatives: Any) -> None:
    """Turn ``tool`` on in each of ``initiatives``."""
    await route_session_to_guild(session, guild_of(initiatives[0]))
    for initiative in initiatives:
        await switch_tools(session, initiative, {Tool(tool.resource_type): True})


def test_the_plugin_file_lists_wiki_pages_collections_and_uploads():
    operations = {
        operation["operationId"]: operation
        for item in plugin_openapi()["paths"].values()
        for operation in item.values()
    }
    assert operations["list_wiki_pages"]["x-plugin-scope"] == "wikis:read"
    assert operations["read_wiki_page"]["x-plugin-scope"] == "wikis:read"
    assert operations["create_wiki_page"]["x-plugin-scope"] == "wikis:write"
    assert operations["list_collections"]["x-plugin-scope"] == "files:read"
    assert operations["list_collection_files"]["x-plugin-scope"] == "files:read"
    assert operations["create_collection"]["x-plugin-scope"] == "files:write"
    assert operations["upload_file"]["x-plugin-scope"] == "files:write"
    assert operations["upload_file_version"]["x-plugin-scope"] == "files:write"


async def test_the_read_scopes_read_what_is_open_to_its_initiative(
    client, session, acting_user, role_session
):
    """With a tool's read scope an install lists and reads the rows open to the
    initiative it is placed in, named by its own references, and nothing in
    another initiative; changing anything needs the write scope. A post it
    reads carries nobody's own state, and a wiki's pages and a page's body are
    read with the wiki scope alone. A filter names whoever pinned a post by
    reference, on the posts list and across a link from another list."""
    await lift_person_and_guild_ids(session)
    installed = await install_plugin(
        session,
        acting_user,
        role_session,
        granted=["posts:read", "wikis:read", "relationships:read"],
    )
    seat = installed.seat
    guild_id = installed.guild.id
    for tool in TOOLS:
        await _switch_on(session, tool, installed.placed, installed.unplaced)

    for tool in TOOLS:
        # Both are open to their initiative's members (the factory's default).
        in_a = await tool.make(session, installed.placed, seat.user, name="In A")
        in_b = await tool.make(session, installed.unplaced, seat.user, name="In B")
        headers = install_headers(installed, [f"{tool.plural}:read"])

        listed = await client.get(
            guild_url(guild_id, f"/{tool.plural}/"), headers=headers
        )
        assert listed.status_code == 200, listed.text
        assert [row["name"] for row in listed.json()["items"]] == ["In A"]
        assert_names_nobody(listed.text, [seat.user.id, guild_id])

        read = await client.get(
            guild_url(guild_id, f"/{tool.plural}/{in_a.id}"), headers=headers
        )
        assert read.status_code == 200, read.text
        body = read.json()
        assert body["name"] == "In A"
        assert body["can"]["edit"] is False
        # The seat is named by this install's reference, and the community by
        # its own.
        assert isinstance(body["created_by"], str)
        assert isinstance(body["community_id"], str)
        assert listed.json()["items"][0]["created_by"] == body["created_by"]
        assert_names_nobody(read.text, [seat.user.id, guild_id])

        other = await client.get(
            guild_url(guild_id, f"/{tool.plural}/{in_b.id}"), headers=headers
        )
        assert other.status_code == 404, other.text

        # A person reading the same row is served row ids, as always.
        person = await client.get(
            guild_url(guild_id, f"/{tool.plural}/{in_a.id}"), headers=seat.headers
        )
        assert person.status_code == 200, person.text
        assert person.json()["created_by"] == seat.user.id
        assert person.json()["community_id"] == guild_id

        attempts = [
            (
                "POST",
                f"/{tool.plural}/",
                {"name": "New", "initiative_id": seat.initiative.id},
            ),
            ("PATCH", f"/{tool.plural}/{in_a.id}", tool.patch),
        ]
        if tool.plural == "posts":
            attempts.append(("PUT", f"/posts/{in_a.id}/pin", {"pinned": True}))
        if tool.plural == "wikis":
            attempts.append(("POST", f"/wikis/{in_a.id}/pages", {}))
        for method, path, payload in attempts:
            response = await client.request(
                method, guild_url(guild_id, path), headers=headers, json=payload
            )
            assert response.status_code == 403, (method, path, response.text)
            assert response.json()["detail"] == PluginMessages.SCOPE_REQUIRED

    # Reactions, read markers and ballots are people's own rows, so a post an
    # installed plug-in reads carries the empty form of each.
    post = await create_post(session, installed.placed, seat.user, name="Asks")
    await create_post_poll(session, post)
    headers = install_headers(installed, ["posts:read"])
    for path in ("/posts/", f"/posts/{post.id}", "/posts/?unread=true"):
        response = await client.get(guild_url(guild_id, path), headers=headers)
        assert response.status_code == 200, (path, response.text)
        body = response.json()
        row = (
            next(item for item in body["items"] if item["name"] == "Asks")
            if "items" in body
            else body
        )
        assert row["name"] == "Asks"
        assert row["is_read"] is False
        assert row["read_count"] == 0
        assert row["reactions"] == []
        assert row["poll"]["options"][0]["text"] == "Tuesday"
        assert_names_nobody(response.text, [seat.user.id, guild_id])

    wiki_headers = install_headers(installed, ["wikis:read"])
    post_headers = install_headers(installed, ["posts:read"])
    listed_wiki = await create_wiki(session, installed.placed, seat.user)
    await create_wiki_page(session, listed_wiki, seat.user, title="Start here")
    path = guild_url(guild_id, f"/wikis/{listed_wiki.id}/pages")
    listed = await client.get(path, headers=wiki_headers)
    assert listed.status_code == 200, listed.text
    (page,) = listed.json()["items"]
    assert page["title"] == "Start here"
    assert isinstance(page["created_by"], str)
    assert_names_nobody(listed.text, [seat.user.id, guild_id])
    refused = await client.get(path, headers=post_headers)
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == PluginMessages.SCOPE_REQUIRED

    read_wiki = await create_wiki(session, installed.placed, seat.user)
    content = lexical_body("Over to ", mentioning=seat.user.id, name="The Seat")
    content["root"]["children"].append(
        {"type": "image", "src": f"/uploads/{guild_id}/shot.png", "altText": "shot"}
    )
    page = await create_wiki_page(
        session, read_wiki, seat.user, title="Start here", content=content
    )
    path = guild_url(guild_id, f"/wiki-pages/{page.id}")
    read = await client.get(path, headers=wiki_headers)
    assert read.status_code == 200, read.text
    body = read.json()
    assert body["title"] == "Start here"
    assert isinstance(body["created_by"], str)
    assert isinstance(body["community_id"], str)
    # The mention names the seat by this install's reference, and the stored
    # picture comes without its path.
    [_, node] = body["content"]["root"]["children"][0]["children"]
    assert (node["mentionUserId"], node["mentionName"], node["text"]) == (
        body["created_by"],
        "",
        "",
    )
    assert body["content"]["root"]["children"][1]["src"] == ""
    assert "/uploads/" not in read.text
    assert "The Seat" not in read.text
    assert_names_nobody(read.text, [seat.user.id, guild_id])
    refused = await client.get(path, headers=post_headers)
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == PluginMessages.SCOPE_REQUIRED

    pinned = await create_post(
        session,
        installed.placed,
        seat.user,
        name="Pinned",
        pinned_at=datetime.now(UTC),
        pinned_by=seat.user.id,
    )
    beside = await create_wiki(session, installed.placed, seat.user, name="Beside")
    await create_relationship(
        session,
        installed.guild,
        source=("wiki", beside.id),
        target=("post", pinned.id),
        relationship_type=RelationshipType.related_to,
    )
    reading = install_headers(
        installed, ["posts:read", "wikis:read", "relationships:read"]
    )
    posts = await client.get(guild_url(guild_id, "/posts/"), headers=reading)
    [seat_ref] = {row["pinned_by"] for row in posts.json()["items"] if row["pinned_by"]}

    async def names(path: str, conditions: list) -> list[str]:
        response = await client.get(
            guild_url(guild_id, path),
            headers=reading,
            params={"conditions": json.dumps(conditions)},
        )
        assert response.status_code == 200, response.text
        return [row["name"] for row in response.json()["items"]]

    by_pinner = [{"field": "pinned_by", "op": "in_", "value": [seat_ref]}]
    assert await names("/posts/", by_pinner) == ["Pinned"]
    to_pinned = {"kind": "post", "type": "related_to", "conditions": by_pinner}
    assert await names("/wikis/", [{"linked": to_pinned}]) == ["Beside"]


async def test_the_write_scopes_make_rows_the_install_owns(
    client, session, acting_user, role_session
):
    """What an install creates is its own: it shares nothing, owns the row by
    an owner grant naming the install, and edits it. It writes the pages of a
    wiki it may write, pins the posts it may write (its own, or one shared with
    it at write), and uploads pictures into a collection with the files
    scopes. It may not delete the collection, and emptying it archives it."""
    await lift_person_and_guild_ids(session)
    installed = await install_plugin(
        session,
        acting_user,
        role_session,
        granted=["posts:write", "wikis:write", "files:read", "files:write"],
    )
    seat = installed.seat
    guild_id = installed.guild.id

    for tool in TOOLS:
        await _switch_on(session, tool, installed.placed)
        headers = install_headers(installed, [f"{tool.plural}:write"])
        create = {"name": "Made by the plug-in", "initiative_id": installed.placed.id}

        # It shares nothing: an explicit grant list is refused.
        shared = await client.post(
            guild_url(guild_id, f"/{tool.plural}/"),
            headers=headers,
            json={
                **create,
                "grants": [{"all_initiative_members": True, "level": "read"}],
            },
        )
        assert shared.status_code == 403, shared.text
        assert shared.json()["detail"] == PluginMessages.SHARING_NOT_AVAILABLE

        created = await client.post(
            guild_url(guild_id, f"/{tool.plural}/"), headers=headers, json=create
        )
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["created_by"] is None
        assert isinstance(body["community_id"], str)
        assert body["can"]["delete"] is True
        assert_names_nobody(created.text, [seat.user.id, guild_id])

        await route_session_to_guild(session, guild_id)
        grants = (
            await session.exec(
                select(ResourceGrant).where(
                    ResourceGrant.resource_type == tool.resource_type,
                    ResourceGrant.resource_id == body["id"],
                )
            )
        ).all()
        assert [(g.level, g.plugin_install_id, g.user_id) for g in grants] == [
            (ResourceAccessLevel.owner, installed.plugin.id, None)
        ]

        updated = await client.patch(
            guild_url(guild_id, f"/{tool.plural}/{body['id']}"),
            headers=headers,
            json=tool.patch,
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["name"] == "Renamed"
        assert_names_nobody(updated.text, [seat.user.id, guild_id])

    headers = install_headers(installed, ["wikis:write"])
    wiki = await client.post(
        guild_url(guild_id, "/wikis/"),
        headers=headers,
        json={"name": "Runbook", "initiative_id": installed.placed.id},
    )
    assert wiki.status_code == 201, wiki.text
    pages = guild_url(guild_id, f"/wikis/{wiki.json()['id']}/pages")
    created = await client.post(pages, headers=headers, json={"title": "Start"})
    assert created.status_code == 201, created.text
    assert created.json()["created_by"] is None
    page_path = guild_url(guild_id, f"/wiki-pages/{created.json()['id']}")
    under = await client.post(pages, headers=headers, json={"title": "Under"})
    assert under.status_code == 201, under.text
    updated = await client.patch(page_path, headers=headers, json={"title": "Begin"})
    assert updated.status_code == 200, updated.text
    assert updated.json()["title"] == "Begin"
    moved = await client.post(
        guild_url(guild_id, f"/wiki-pages/{under.json()['id']}/move"),
        headers=headers,
        json={"parent_page_id": created.json()["id"]},
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["parent_page_id"] == created.json()["id"]
    for response in (created, updated, moved):
        assert_names_nobody(response.text, [seat.user.id, guild_id])

    headers = install_headers(installed, ["posts:write"])
    notice = await client.post(
        guild_url(guild_id, "/posts/"),
        headers=headers,
        json={"name": "Notice", "initiative_id": installed.placed.id},
    )
    assert notice.status_code == 201, notice.text
    pinned = await client.put(
        guild_url(guild_id, f"/posts/{notice.json()['id']}/pin"),
        headers=headers,
        json={"pinned": True},
    )
    assert pinned.status_code == 200, pinned.text
    assert pinned.json()["is_pinned"] is True
    assert pinned.json()["pinned_by"] is None
    assert_names_nobody(pinned.text, [seat.user.id, guild_id])
    # One of the seat's, open to A's members at read: it reads it, and does
    # not pin it.
    theirs = await create_post(session, installed.placed, seat.user, name="Theirs")
    refused = await client.put(
        guild_url(guild_id, f"/posts/{theirs.id}/pin"),
        headers=headers,
        json={"pinned": True},
    )
    assert refused.status_code == 403, refused.text
    # Shared with the plug-in at write, it does.
    await create_resource_grant(
        session,
        theirs,
        plugin_install_id=installed.plugin.id,
        level=ResourceAccessLevel.write,
    )
    allowed = await client.put(
        guild_url(guild_id, f"/posts/{theirs.id}/pin"),
        headers=headers,
        json={"pinned": True},
    )
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["is_pinned"] is True
    assert isinstance(allowed.json()["created_by"], str)
    assert_names_nobody(allowed.text, [seat.user.id, guild_id])
    await route_session_to_guild(session, guild_id)
    row = await session.get(Post, theirs.id, populate_existing=True)
    assert row is not None and row.pinned_at is not None and row.pinned_by is None

    headers = install_headers(installed, ["files:read", "files:write"])

    def picture() -> dict:
        return {"file": ("shot.png", io.BytesIO(png_bytes()), "image/png")}

    uploaded = await client.post(
        guild_url(guild_id, "/files/upload"),
        headers=headers,
        files=picture(),
        data={"name": "Harbour", "initiative_id": str(installed.placed.id)},
    )
    assert uploaded.status_code == 201, uploaded.text
    file_id = uploaded.json()["id"]
    version = await client.post(
        guild_url(guild_id, f"/files/{file_id}/versions"),
        headers=headers,
        files=picture(),
    )
    assert version.status_code == 201, version.text
    assert version.json()["version_number"] == 2
    made = await client.post(
        guild_url(guild_id, "/collections/"),
        headers=headers,
        json={
            "name": "Shots",
            "initiative_id": installed.placed.id,
            "file_ids": [file_id],
        },
    )
    assert made.status_code == 201, made.text
    collection_id = made.json()["id"]
    listed = await client.get(
        guild_url(guild_id, f"/collections/{collection_id}/files"),
        headers=install_headers(installed, ["files:read"]),
    )
    assert listed.status_code == 200, listed.text
    assert [row["id"] for row in listed.json()["items"]] == [file_id]
    for response in (uploaded, version, made, listed):
        assert "/uploads/" not in response.text
        assert_names_nobody(response.text, [seat.user.id, guild_id])
    refused = await client.get(
        guild_url(guild_id, f"/collections/{collection_id}"),
        headers=install_headers(installed, ["wikis:read"]),
    )
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == PluginMessages.SCOPE_REQUIRED
    deleted = await client.delete(
        guild_url(guild_id, f"/collections/{collection_id}"), headers=headers
    )
    assert deleted.status_code == 401, deleted.text
    emptied = await client.delete(
        guild_url(guild_id, f"/collections/{collection_id}/files"),
        headers=headers,
        params={"file_ids": [file_id]},
    )
    assert emptied.status_code == 204, emptied.text
    await post_commit.settle_all()
    await route_session_to_guild(session, guild_id)
    kept = (
        await session.exec(
            select_including_deleted(Collection)
            .where(Collection.id == collection_id)
            .execution_options(populate_existing=True)
        )
    ).one()
    assert kept.deleted_at is None
    assert kept.archived_at is not None
