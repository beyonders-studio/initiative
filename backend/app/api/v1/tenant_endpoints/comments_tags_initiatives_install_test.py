"""Comments, tags, links, initiatives and property definitions, called by an
installed plug-in on the real-role client.

Each test installs a plug-in the way a community does (``install_plugin``: placed in
initiative A and not in B, granted scopes by the seat), seals an installation
token for it, and calls the routes these four routers let a plug-in reach. A
request acts on the scopes both its token and the install's grant hold, so a
test grants a set once and seals tokens with parts of it.
"""

from __future__ import annotations

from typing import Any

from sqlmodel import select

from app.core.messages import PluginMessages, RelationshipMessages
from app.core.relationships import RelationshipType
from app.core.search import SearchEntityType
from app.models.platform.guild import CommunityRole
from app.models.platform.notification import Notification
from app.models.tenant._mixins import ActorKind
from app.models.tenant.comment import Comment
from app.models.tenant.project import Project
from app.models.tenant.relationship import EntityRelationship
from app.models.tenant.tag import Tag, TagValue
from app.testing import (
    create_comment,
    create_file,
    create_project,
    create_property_definition,
    create_tag,
    drain_notices,
    guild_url,
    route_session_to_guild,
    thread_path,
)
from app.testing.plugin_clients import (
    assert_names_nobody,
    install_headers,
    install_plugin,
    lift_person_and_guild_ids,
    share_with_members,
)


async def _open_files(session: Any, installed: Any) -> tuple[Any, Any]:
    """A file open to A's members and one open to B's, both the seat's."""
    in_a = await create_file(
        session, installed.placed, installed.seat.user, name="Open in A"
    )
    await share_with_members(session, in_a, installed.placed.id)
    in_b = await create_file(
        session, installed.unplaced, installed.seat.user, name="Open in B"
    )
    await share_with_members(session, in_b, installed.unplaced.id)
    return in_a, in_b


# ---------------------------------------------------------------------------
# Comments
# ---------------------------------------------------------------------------


async def test_reads_the_comments_on_what_it_can_read(
    client, session, acting_user, role_session
):
    """Reading a thread needs ``comments:read`` and the parent's read scope,
    and names the author by the install's reference. ``comments:read`` alone
    does not post."""
    await lift_person_and_guild_ids(session)
    scopes = ["comments:read", "files:read"]
    installed = await install_plugin(session, acting_user, role_session, granted=scopes)
    in_a, in_b = await _open_files(session, installed)
    on_a = await create_comment(
        session, installed.seat.user, file=in_a, content="Seen in A"
    )
    on_b = await create_comment(
        session, installed.seat.user, file=in_b, content="Seen in B"
    )
    headers = install_headers(installed, scopes)
    guild_id = installed.guild.id

    listed = await client.get(
        guild_url(guild_id, thread_path("file", in_a.id)), headers=headers
    )
    assert listed.status_code == 200, listed.text
    [comment] = listed.json()["comments"]
    assert comment["content"] == "Seen in A"
    assert comment["reactions"] == []
    # The author is named by the install's own reference for them.
    assert isinstance(comment["created_by"], str)
    assert comment["author"]["id"] == comment["created_by"]
    assert_names_nobody(listed.text, [installed.seat.user.id, guild_id])

    read = await client.get(
        guild_url(guild_id, f"/comments/{on_a.id}"), headers=headers
    )
    assert read.status_code == 200, read.text
    assert read.json()["created_by"] == comment["created_by"]
    assert_names_nobody(read.text, [installed.seat.user.id, guild_id])

    other = await client.get(
        guild_url(guild_id, thread_path("file", in_b.id)), headers=headers
    )
    assert other.status_code == 404, other.text
    other_one = await client.get(
        guild_url(guild_id, f"/comments/{on_b.id}"), headers=headers
    )
    assert other_one.status_code == 404, other_one.text

    without_parent = await client.get(
        guild_url(guild_id, thread_path("file", in_a.id)),
        headers=install_headers(installed, ["comments:read"]),
    )
    assert without_parent.status_code == 404, without_parent.text

    posted = await client.post(
        guild_url(guild_id, "/comments"),
        headers=headers,
        json={"subject_type": "file", "subject_id": in_a.id, "content": "Hello"},
    )
    assert posted.status_code == 403, posted.text
    assert posted.json()["code"] == PluginMessages.SCOPE_REQUIRED


async def test_posts_as_itself_and_the_notices_name_the_plugin(
    client, session, acting_user, role_session
):
    await lift_person_and_guild_ids(session)
    scopes = ["comments:write", "files:read"]
    installed = await install_plugin(session, acting_user, role_session, granted=scopes)
    member = await acting_user(
        guild_role=CommunityRole.member,
        guild=installed.guild,
        initiative=installed.placed,
        initiative_role="member",
    )
    in_a, in_b = await _open_files(session, installed)
    theirs = await create_comment(session, member.user, file=in_a, content="A question")
    headers = install_headers(installed, scopes)
    guild_id = installed.guild.id

    posted = await client.post(
        guild_url(guild_id, "/comments"),
        headers=headers,
        json={
            "subject_type": "file",
            "subject_id": in_a.id,
            "content": "An answer",
            "parent_comment_id": theirs.id,
        },
    )
    assert posted.status_code == 201, posted.text
    body = posted.json()
    assert body["created_by"] is None
    assert body["author"] is None
    assert body["parent_comment_id"] == theirs.id
    assert_names_nobody(posted.text, [installed.seat.user.id, member.user.id, guild_id])

    await route_session_to_guild(session, guild_id)
    stored = await session.get(Comment, body["id"])
    assert stored is not None and (stored.created_by, stored.created_by_kind) == (
        installed.plugin.id,
        ActorKind.plugin,
    )

    # The member it answered hears of the reply, and the file's owner of
    # the comment: both from the plug-in, by its name.
    await drain_notices()
    notices = (
        await session.exec(
            select(Notification).where(
                Notification.user_id.in_([member.user.id, installed.seat.user.id])
            )
        )
    ).all()
    by_person = {n.user_id: n for n in notices}
    assert by_person[member.user.id].data["replier_name"] == installed.plugin.name
    assert by_person[member.user.id].data["replier_id"] is None
    owner_notice = by_person[installed.seat.user.id]
    assert owner_notice.data["commenters"] == [
        {"id": None, "name": installed.plugin.name}
    ]

    elsewhere = await client.post(
        guild_url(guild_id, "/comments"),
        headers=headers,
        json={"subject_type": "file", "subject_id": in_b.id, "content": "Not here"},
    )
    assert elsewhere.status_code == 404, elsewhere.text


# ---------------------------------------------------------------------------
# Tags
# ---------------------------------------------------------------------------


async def test_lists_makes_and_applies_tags_under_the_scopes_it_holds(
    client, session, acting_user, role_session
):
    """Listing tags needs ``tags:read`` and names the community by reference.
    Making one needs ``tags:write`` and records the plug-in as its author; a
    name the community already has is 409. Bulk tagging needs ``tags:write``
    and ``files:write``, as setting a value does, and write access to the
    file; ``relationships:write`` is not asked."""
    await lift_person_and_guild_ids(session)
    full = ["tags:write", "files:write"]
    installed = await install_plugin(
        session,
        acting_user,
        role_session,
        granted=["tags:read", "relationships:write", *full],
    )
    guild_id = installed.guild.id
    url = guild_url(guild_id, "/tags")
    await create_tag(session, installed.guild, name="alpha")
    await create_tag(session, installed.guild, name="beta")

    listed = await client.get(url, headers=install_headers(installed, ["tags:read"]))
    assert listed.status_code == 200, listed.text
    assert [t["name"] for t in listed.json()["items"]] == ["alpha", "beta"]
    assert all(isinstance(t["community_id"], str) for t in listed.json()["items"])
    assert_names_nobody(listed.text, [installed.seat.user.id, guild_id])

    body = {"name": "v1.2.0", "color": "#2563eb"}
    refused = await client.post(
        url, headers=install_headers(installed, ["tags:read"]), json=body
    )
    assert refused.status_code == 403
    assert refused.json()["code"] == PluginMessages.SCOPE_REQUIRED
    writing = install_headers(installed, ["tags:write"])
    made = await client.post(url, headers=writing, json=body)
    assert made.status_code == 201, made.text
    assert made.json()["name"] == "v1.2.0"
    await route_session_to_guild(session, guild_id)
    tag = await session.get(Tag, made.json()["id"])
    assert tag is not None and tag.created_by_kind == ActorKind.plugin
    again = await client.post(url, headers=writing, json={**body, "name": "V1.2.0"})
    assert again.status_code == 409

    triaged = await create_tag(session, installed.guild, name="triaged")
    in_a, in_b = await _open_files(session, installed)

    def bulk(scopes, file_id):
        return client.post(
            guild_url(guild_id, "/tags/bulk"),
            headers=install_headers(installed, scopes),
            json={
                "target_type": "file",
                "target_ids": [file_id],
                "add_tags": [{"tag_id": triaged.id}],
            },
        )

    for scopes in (
        ["tags:read"],
        ["tags:write"],
        ["tags:write", "relationships:write"],
    ):
        tagged = await bulk(scopes, in_a.id)
        assert tagged.status_code == 403, (scopes, tagged.text)
        assert tagged.json()["code"] == PluginMessages.SCOPE_REQUIRED, scopes

    # Open to A's members to read, which is not to write.
    readable = await bulk(full, in_a.id)
    assert readable.status_code == 403, readable.text
    elsewhere = await bulk(full, in_b.id)
    assert elsewhere.status_code == 404, elsewhere.text

    created = await client.post(
        guild_url(guild_id, "/files"),
        headers=install_headers(installed, full),
        json={"name": "Its own", "initiative_id": installed.placed.id},
    )
    assert created.status_code == 201, created.text
    file_id = created.json()["id"]
    tagged = await bulk(full, file_id)
    assert tagged.status_code == 200, tagged.text
    assert tagged.json() == {"updated_count": 1}

    await route_session_to_guild(session, guild_id)
    on_file = await session.exec(
        select(TagValue.tag_id).where(
            TagValue.entity_type == SearchEntityType.file.value,
            TagValue.entity_id == file_id,
        )
    )
    assert on_file.all() == [triaged.id]


# ---------------------------------------------------------------------------
# Links
# ---------------------------------------------------------------------------


async def test_links_two_items_under_the_scopes_it_holds(
    client, session, acting_user, role_session
):
    """Making a link needs ``relationships:write`` and the write scope of each
    end's tool, and records the plug-in as its author. An install names no
    person on a link, and nothing outside the initiatives it is placed in."""
    await lift_person_and_guild_ids(session)
    full = ["relationships:write", "files:write", "projects:write"]
    installed = await install_plugin(session, acting_user, role_session, granted=full)
    guild_id = installed.guild.id
    writing = install_headers(installed, full)
    doc = await client.post(
        guild_url(guild_id, "/files"),
        headers=writing,
        json={"name": "Its doc", "initiative_id": installed.placed.id},
    )
    assert doc.status_code == 201, doc.text
    project = await client.post(
        guild_url(guild_id, "/projects"),
        headers=writing,
        json={"name": "Its work", "initiative_id": installed.placed.id},
    )
    assert project.status_code == 201, project.text
    task = await client.post(
        guild_url(guild_id, "/tasks"),
        headers=writing,
        json={"project_id": project.json()["id"], "title": "Its task"},
    )
    assert task.status_code == 201, task.text
    doc_id, task_id = doc.json()["id"], task.json()["id"]

    def link(scopes, target, relationship_type="attached"):
        return client.post(
            guild_url(guild_id, "/relationships"),
            headers=install_headers(installed, scopes),
            json={
                "source": {"type": "file", "id": doc_id},
                "relationship_type": relationship_type,
                "target": target,
            },
        )

    on_task = {"type": "task", "id": task_id}
    for scopes in (
        ["files:write", "projects:write"],
        ["relationships:write"],
        ["relationships:write", "files:write"],
    ):
        refused = await link(scopes, on_task)
        assert refused.status_code == 403, (scopes, refused.text)
        assert refused.json()["code"] == PluginMessages.SCOPE_REQUIRED, scopes

    person = await link(full, {"type": "user", "id": installed.seat.user.id})
    assert person.status_code == 400, person.text

    _, in_b = await _open_files(session, installed)
    unplaced = await link(full, {"type": "file", "id": in_b.id})
    assert unplaced.status_code == 404, unplaced.text
    assert unplaced.json()["code"] == RelationshipMessages.ENDPOINT_NOT_FOUND

    depends = await link(full, on_task, "depends_on")
    assert depends.status_code == 201, depends.text

    made = await link(full, on_task)
    assert made.status_code == 201, made.text
    assert made.json()["other"]["type"] == "task"
    assert made.json()["other"]["id"] == task_id
    await route_session_to_guild(session, guild_id)
    edge = await session.get(EntityRelationship, made.json()["id"])
    assert edge is not None and edge.created_by_kind == ActorKind.plugin
    assert edge.relationship_type == RelationshipType.attached.value


# ---------------------------------------------------------------------------
# Initiatives and property definitions
# ---------------------------------------------------------------------------


async def test_reads_the_initiatives_it_is_placed_in_and_their_properties(
    client, session, acting_user, role_session
):
    """Placed in A and not B, it reads A and lists only A's property
    definitions. Reading initiatives needs ``initiatives:read``; the member
    count and roster need ``members:read``, which names people by
    reference."""
    await lift_person_and_guild_ids(session)
    installed = await install_plugin(
        session,
        acting_user,
        role_session,
        granted=[
            "initiatives:read",
            "members:read",
            "comments:read",
            "projects:read",
            "projects:write",
        ],
    )
    headers = install_headers(installed, ["initiatives:read"])
    guild_id = installed.guild.id
    seat_id = installed.seat.user.id
    made = await client.post(
        guild_url(guild_id, "/projects"),
        headers=install_headers(installed, ["projects:write"]),
        json={"name": "Its work", "initiative_id": installed.placed.id},
    )
    assert made.status_code == 201, made.text
    await route_session_to_guild(session, guild_id)
    its_own = await session.get(Project, made.json()["id"])
    await create_property_definition(
        session, installed.placed, name="Estimate", project=its_own
    )
    elsewhere = await create_project(session, installed.unplaced, installed.seat.user)
    await create_property_definition(
        session, installed.unplaced, name="Hidden", project=elsewhere
    )

    listed = await client.get(guild_url(guild_id, "/initiatives"), headers=headers)
    assert listed.status_code == 200, listed.text
    [only] = listed.json()["items"]
    assert only["id"] == installed.placed.id
    assert isinstance(only["community_id"], str)
    # Neither the list nor one initiative's read names a roster.
    assert "members" not in only
    assert_names_nobody(listed.text, [seat_id, guild_id])

    placed = guild_url(guild_id, f"/initiatives/{installed.placed.id}")
    read = await client.get(placed, headers=headers)
    assert read.status_code == 200, read.text
    assert read.json()["name"] == installed.placed.name
    # Who is in it is the members scope's to read, the headcount included.
    assert (read.json()["member_count"], read.json()["role_display_name"]) == (
        0,
        None,
    )
    assert_names_nobody(read.text, [seat_id, guild_id])

    other = await client.get(
        guild_url(guild_id, f"/initiatives/{installed.unplaced.id}"), headers=headers
    )
    assert other.status_code == 404, other.text
    whole_guild = await client.get(
        guild_url(guild_id, "/initiatives?scope=community"), headers=headers
    )
    assert whole_guild.status_code == 403, whole_guild.text

    with_members = install_headers(installed, ["initiatives:read", "members:read"])
    read = await client.get(placed, headers=with_members)
    assert read.status_code == 200, read.text
    assert read.json()["member_count"] == 1
    roster = await client.get(
        guild_url(guild_id, "/users/search"),
        headers=with_members,
        params={"initiative_id": installed.placed.id},
    )
    assert roster.status_code == 200, roster.text
    [member] = roster.json()["items"]
    assert isinstance(member["id"], str)
    assert_names_nobody(roster.text, [seat_id, guild_id])

    unscoped = await client.get(
        guild_url(guild_id, "/initiatives"),
        headers=install_headers(installed, ["comments:read"]),
    )
    assert unscoped.status_code == 403, unscoped.text
    assert unscoped.json()["code"] == PluginMessages.SCOPE_REQUIRED

    reading = install_headers(installed, ["projects:read"])
    defined = await client.get(
        guild_url(
            guild_id, f"/property-definitions?initiative_id={installed.placed.id}"
        ),
        headers=reading,
    )
    assert defined.status_code == 200, defined.text
    assert [d["name"] for d in defined.json()["items"]] == ["Estimate"]
    narrowed = await client.get(
        guild_url(
            guild_id, f"/property-definitions?initiative_id={installed.unplaced.id}"
        ),
        headers=reading,
    )
    assert narrowed.status_code == 200, narrowed.text
    assert narrowed.json()["items"] == []
