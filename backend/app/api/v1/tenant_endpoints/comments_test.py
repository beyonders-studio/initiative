"""Endpoint tests for comments across every commentable surface."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete as sa_delete
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.messages import CommentMessages
from app.core.tools import Tool
from app.models.platform.guild import CommunityRole
from app.models.tenant.resource_grant import ResourceAccessLevel, ResourceGrant
from app.testing import (
    create_comment,
    create_resource_grant,
    create_task,
    create_wiki_page,
    guild_of,
    switch_tools,
    thread_path,
)

# One factory per tool, uniform (session, initiative, creator) shape. The
# canonical registry rather than a copy of it: that one is checked against the
# Tool enum at import time, so a new tool cannot reach the per-tool walk
# without a factory behind it.
from app.testing.factories import TOOL_FACTORIES
from app.testing.schema_harness import route_session_to_guild


async def _tool_entity(session, tool: Tool, initiative, creator):
    """A tool entity whose only grant is the creator's owner grant, so each
    test states the sharing it needs explicitly (some factories seed an
    all-members read grant). Toggleable tools are switched on for the
    initiative first."""
    await switch_tools(session, initiative, {tool: True})
    entity = await TOOL_FACTORIES[tool](session, initiative, creator)
    await route_session_to_guild(session, guild_of(initiative))
    await session.exec(
        sa_delete(ResourceGrant).where(
            ResourceGrant.resource_type == tool.value,
            ResourceGrant.resource_id == entity.id,
            ResourceGrant.level != ResourceAccessLevel.owner,
        )
    )
    await session.commit()
    return entity


async def test_every_tool_carries_one_comment_surface(client, session, acting_user):
    """For each tool: the creator posts, reads and edits a comment, and the
    edit returns the whole comment. A member needs a grant on the entity, at
    any level, to read and post. ``PUT /tools/{tool}/{tool_id}/comments`` sets
    ``comments_enabled``, which the entity's read reports; off, the thread,
    posting and the recent feed refuse it, and on again the thread is whole.
    A tool switched off for the initiative refuses its threads."""
    a = await acting_user(guild_role=CommunityRole.member, initiative=True)
    b = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    outsider = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    admin = await acting_user(guild_role=CommunityRole.admin, guild=a.guild)

    def post(actor, tool, entity, content):
        return client.post(
            a.g("/comments"),
            headers=actor.headers,
            json={
                "subject_type": tool.value,
                "subject_id": entity.id,
                "content": content,
            },
        )

    entities = {}
    for tool in Tool:
        entity = entities[tool] = await _tool_entity(
            session, tool, a.initiative, a.user
        )
        thread = a.g(thread_path(tool.value, entity.id))
        switch = a.g(f"/tools/{tool.value}/{entity.id}/comments")
        detail_path = a.g(f"/{tool.route_segment}/{entity.id}")

        created = await post(a, tool, entity, "First!")
        assert created.status_code == 201, (tool, created.text)
        body = created.json()
        assert (body["subject_type"], body["subject_id"]) == (tool.value, entity.id)
        listed = await client.get(thread, headers=a.headers)
        assert listed.status_code == 200, (tool, listed.text)
        assert [c["id"] for c in listed.json()["comments"]] == [body["id"]], tool

        edited = await client.patch(
            a.g(f"/comments/{body['id']}"), headers=a.headers, json={"content": "After"}
        )
        assert edited.status_code == 200, (tool, edited.text)
        edit = edited.json()
        assert edit["content"] == "After", tool
        assert edit["author"] is not None and edit["author"]["id"] == a.user.id, tool
        assert (edit["subject_type"], edit["subject_id"]) == (tool.value, entity.id)
        listed = await client.get(thread, headers=a.headers)
        assert [c["content"] for c in listed.json()["comments"]] == ["After"], tool

        # No grant: 403. Outside the initiative: 404. The guild admin: 200.
        denied = await client.get(thread, headers=b.headers)
        assert denied.status_code == 403, tool
        assert denied.json()["code"] == CommentMessages.PERMISSION_DENIED, tool
        assert (await post(b, tool, entity, "Hi")).status_code == 403, tool
        hidden = await client.get(thread, headers=outsider.headers)
        assert hidden.status_code == 404, tool
        assert (await client.get(thread, headers=admin.headers)).status_code == 200
        posted = await post(admin, tool, entity, "Hello")
        assert posted.status_code == 201, (tool, posted.text)

        # A read grant reads and posts; setting the switch needs write.
        await create_resource_grant(
            session, entity, user=b.user, level=ResourceAccessLevel.read
        )
        assert (await client.get(thread, headers=b.headers)).status_code == 200, tool
        posted = await post(b, tool, entity, "Hi")
        assert posted.status_code == 201, (tool, posted.text)
        flipped = await client.put(
            switch, headers=b.headers, json={"comments_enabled": False}
        )
        assert flipped.status_code == 403, (tool, flipped.text)

        detail = await client.get(detail_path, headers=a.headers)
        assert detail.status_code == 200, (tool, detail.text)
        assert detail.json()["comments_enabled"] is True, tool
        off = await client.put(
            switch, headers=a.headers, json={"comments_enabled": False}
        )
        assert off.status_code == 200, (tool, off.text)
        assert off.json() == {"comments_enabled": False}, tool
        detail = await client.get(detail_path, headers=a.headers)
        assert detail.json()["comments_enabled"] is False, tool

        listed = await client.get(thread, headers=a.headers)
        assert listed.status_code == 403, tool
        assert listed.json()["code"] == CommentMessages.COMMENTS_DISABLED, tool
        blocked = await post(a, tool, entity, "Later")
        assert blocked.status_code == 403, tool
        assert blocked.json()["code"] == CommentMessages.COMMENTS_DISABLED, tool
        recent = await client.get(a.g("/comments/recent"), headers=a.headers)
        assert recent.status_code == 200, tool
        assert not any(
            e["entity_type"] == tool.value and e["entity_id"] == entity.id
            for e in recent.json()["items"]
        ), tool

        # Nothing was deleted: turning it back on restores the thread whole.
        on = await client.put(
            switch, headers=a.headers, json={"comments_enabled": True}
        )
        assert on.status_code == 200, tool
        listed = await client.get(thread, headers=a.headers)
        assert listed.status_code == 200, tool
        assert sorted(c["content"] for c in listed.json()["comments"]) == [
            "After",
            "Hello",
            "Hi",
        ], tool

    for tool, entity in entities.items():
        await switch_tools(session, a.initiative, {tool: False})
        listed = await client.get(
            a.g(thread_path(tool.value, entity.id)), headers=a.headers
        )
        assert listed.status_code == 403, tool


async def test_a_comment_names_a_subject_and_parent_that_are_there(
    client, session, acting_user
):
    """A reply on another subject than its parent's is 400; a subject that
    does not exist is 404; a comment naming no subject is 422."""
    a = await acting_user(guild_role=CommunityRole.member, initiative=True)
    group = await _tool_entity(session, Tool.calendar, a.initiative, a.user)
    other = await _tool_entity(session, Tool.calendar, a.initiative, a.user)
    project = await _tool_entity(session, Tool.project, a.initiative, a.user)

    root = await client.post(
        a.g("/comments"),
        headers=a.headers,
        json={"subject_type": "calendar", "subject_id": group.id, "content": "Root"},
    )
    assert root.status_code == 201
    for subject_id, status_code in ((other.id, 400), (group.id, 201)):
        reply = await client.post(
            a.g("/comments"),
            headers=a.headers,
            json={
                "subject_type": "calendar",
                "subject_id": subject_id,
                "content": "Reply",
                "parent_comment_id": root.json()["id"],
            },
        )
        assert reply.status_code == status_code, reply.text
        if status_code == 400:
            assert reply.json()["code"] == CommentMessages.PARENT_MISMATCH

    missing = {"subject_type": "project", "subject_id": project.id + 10_000}
    posted = await client.post(
        a.g("/comments"), headers=a.headers, json={**missing, "content": "Hi"}
    )
    assert posted.status_code == 404
    listed = await client.get(a.g("/comments"), headers=a.headers, params=missing)
    assert listed.status_code == 404

    # A subject named not at all is malformed; a kind nothing is said on
    # is not found.
    for subject, status_code in (
        ({}, 422),
        ({"subject_type": "tag", "subject_id": project.id}, 404),
    ):
        refused = await client.post(
            a.g("/comments"), headers=a.headers, json={**subject, "content": "Hi"}
        )
        assert refused.status_code == status_code, subject


async def test_the_recent_feed_follows_the_tools_and_their_switches(
    client, session, acting_user
):
    """The recent feed lists a tool's thread and a task's with their subject.
    Comments off on a project leave its tasks' threads open. Switching a tool
    off removes its threads from the feed."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    group = await _tool_entity(session, Tool.calendar, a.initiative, a.user)
    task = await create_task(session, a.project)

    for kind, subject_id, content in (
        ("calendar", group.id, "On the calendar"),
        ("task", task.id, "On the task"),
    ):
        posted = await client.post(
            a.g("/comments"),
            headers=a.headers,
            json={"subject_type": kind, "subject_id": subject_id, "content": content},
        )
        assert posted.status_code == 201, posted.text
        body = posted.json()
        assert (body["subject_type"], body["subject_id"]) == (kind, subject_id)

    recent = await client.get(a.g("/comments/recent"), headers=a.headers)
    assert recent.status_code == 200, recent.text
    by_type = {e["entity_type"]: e for e in recent.json()["items"]}
    assert by_type["calendar"]["entity_id"] == group.id
    assert by_type["calendar"]["entity_name"] == group.name
    assert by_type["calendar"]["initiative_id"] == a.initiative.id
    assert by_type["task"]["entity_id"] == task.id
    assert by_type["task"]["project_id"] == a.project.id

    off = await client.put(
        a.g(f"/tools/{Tool.project.value}/{a.project.id}/comments"),
        headers=a.headers,
        json={"comments_enabled": False},
    )
    assert off.status_code == 200, off.text
    posted = await client.post(
        a.g("/comments"),
        headers=a.headers,
        json={
            "subject_type": "task",
            "subject_id": task.id,
            "content": "Still talking",
        },
    )
    assert posted.status_code == 201, posted.text
    listed = await client.get(a.g(thread_path("task", task.id)), headers=a.headers)
    assert listed.status_code == 200
    assert sorted(c["content"] for c in listed.json()["comments"]) == [
        "On the task",
        "Still talking",
    ]

    await switch_tools(session, a.initiative, {Tool.calendar: False})
    recent = await client.get(a.g("/comments/recent"), headers=a.headers)
    assert recent.status_code == 200
    assert not any(e["entity_type"] == "calendar" for e in recent.json()["items"])
    assert any(e["entity_type"] == "task" for e in recent.json()["items"])


async def test_guild_calendar_comments_reach_every_member(client, session, acting_user):
    """A guild calendar names no initiative; its everyone-grant reads as the
    whole guild, so any member can join its thread — same rule, wider room."""
    from app.testing import create_guild_calendar

    admin = await acting_user(guild_role=CommunityRole.admin)
    calendar = await create_guild_calendar(session, admin.guild, admin.user)
    member = await acting_user(guild_role=CommunityRole.member, guild=admin.guild)

    posted = await client.post(
        admin.g("/comments"),
        headers=member.headers,
        json={
            "subject_type": "calendar",
            "subject_id": calendar.id,
            "content": "Game night?",
        },
    )
    assert posted.status_code == 201, posted.text

    listed = await client.get(
        admin.g(thread_path("calendar", calendar.id)),
        headers=member.headers,
    )
    assert listed.status_code == 200
    assert [c["content"] for c in listed.json()["comments"]] == ["Game night?"]


async def test_a_comment_is_its_authors_to_change(
    client, session, acting_user, reading_as
):
    """Only the author changes a comment. In the database, another member who
    can edit the task and the community's admin cannot rewrite it or trash it
    on its own, and a comment they write is recorded as theirs; the edit route
    refuses them with AUTHOR_ONLY_EDIT. The author's edit returns the whole
    comment, author and reactions included. Deleting the task trashes the
    comment with it, and the guild admin and the member who trashed it read
    the task with ``include_deleted``."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    task = await create_task(session, a.project)
    comment = await create_comment(session, a.user, task=task)
    other = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    await create_resource_grant(
        session, a.project, user=other.user, level=ResourceAccessLevel.write
    )
    admin = await acting_user(guild_role=CommunityRole.admin, guild=a.guild)
    params = {"id": comment.id, "task": task.id, "author": a.user.id}
    rewrite = text("UPDATE comments SET content = 'Not what I said' WHERE id = :id")
    trash = text(
        "UPDATE comments SET deleted_at = now(),"
        " deleted_by = NULLIF(current_setting('app.current_user_id'), '')::int,"
        " deleted_by_kind = 'member'"
        " WHERE id = :id"
    )
    forge = text(
        "INSERT INTO comments"
        " (subject_type, subject_id, content, created_by, created_by_kind,"
        " created_at, updated_at)"
        " VALUES ('task', :task, 'Said for you', :author, 'member', now(), now())"
        " RETURNING created_by"
    )

    for outsider in (other, admin):
        asking = await reading_as(outsider.user.id, a.guild.id)
        with pytest.raises(DBAPIError, match="only its author changes a comment"):
            await asking.exec(rewrite, params=params)
        await asking.rollback()
        await asking.exec(trash, params=params)
        with pytest.raises(DBAPIError, match="goes to the trash with what it is on"):
            await asking.commit()
        await asking.rollback()
        written = await asking.exec(forge, params=params)
        assert written.scalar_one() == outsider.user.id
        await asking.rollback()
    asking = await reading_as(a.user.id, a.guild.id)
    assert (await asking.exec(rewrite, params=params)).rowcount == 1
    await asking.rollback()

    denied = await client.patch(
        a.g(f"/comments/{comment.id}"), headers=other.headers, json={"content": "Yours"}
    )
    assert denied.status_code == 403
    assert denied.json()["code"] == CommentMessages.AUTHOR_ONLY_EDIT

    reacted = await client.put(
        a.g(f"/reactions/comment/{comment.id}"), headers=a.headers, json={"emoji": "🎉"}
    )
    assert reacted.status_code == 200, reacted.text
    edited = await client.patch(
        a.g(f"/comments/{comment.id}"), headers=a.headers, json={"content": "After"}
    )
    assert edited.status_code == 200, edited.text
    body = edited.json()
    assert body["content"] == "After"
    assert body["author"] is not None
    assert (body["subject_type"], body["subject_id"]) == ("task", task.id)
    assert [(g["emoji"], g["count"]) for g in body["reactions"]] == [("🎉", 1)]

    deleted = await client.delete(a.g(f"/tasks/{task.id}"), headers=other.headers)
    assert deleted.status_code in (200, 204), deleted.text
    # A trashed row reads to the guild admin and to whoever trashed it. The
    # test client reuses a session across requests, so every plain read runs
    # before the reads that set ``include_deleted`` on it.
    for reader in (admin, other):
        gone = await client.get(a.g(f"/tasks/{task.id}"), headers=reader.headers)
        assert gone.status_code == 404, "a trashed task should be hidden by default"
    for reader in (admin, other):
        found = await client.get(
            a.g(f"/tasks/{task.id}"),
            params={"include_deleted": "true"},
            headers=reader.headers,
        )
        assert found.status_code == 200, found.text
        assert found.json()["id"] == task.id


async def test_a_thread_pages_by_conversation(client, session, acting_user):
    """A page is ``limit`` conversations, newest first, each carrying every
    reply under it however late or deep; the cursor walks the rest with
    nothing skipped or repeated."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    task = await create_task(session, a.project)
    start = datetime(2026, 1, 1, tzinfo=UTC)
    roots = [
        await create_comment(
            session, a.user, task=task, created_at=start + timedelta(minutes=minute)
        )
        for minute in range(5)
    ]
    # Written in the same instant as the newest: the id decides between them.
    twin = await create_comment(
        session, a.user, task=task, created_at=start + timedelta(minutes=4)
    )
    reply = await create_comment(
        session,
        a.user,
        task=task,
        parent_comment_id=roots[0].id,
        created_at=start + timedelta(hours=1),
    )
    nested = await create_comment(
        session,
        a.user,
        task=task,
        parent_comment_id=reply.id,
        created_at=start + timedelta(hours=2),
    )

    pages = []
    params = {"subject_type": "task", "subject_id": task.id, "limit": 2}
    while True:
        listed = await client.get(a.g("/comments"), headers=a.headers, params=params)
        assert listed.status_code == 200, listed.text
        body = listed.json()
        pages.append([c["id"] for c in body["comments"]])
        if body["next_cursor"] is None:
            break
        params["cursor"] = body["next_cursor"]

    assert pages == [
        [roots[4].id, twin.id],
        [roots[2].id, roots[3].id],
        [roots[0].id, roots[1].id, reply.id, nested.id],
    ]


async def test_a_wiki_thread_belongs_to_the_page(client, session, acting_user):
    """Each wiki page has its own thread, separate from the wiki's, and the
    recent feed names the page. A page's thread takes the wiki's grants and
    the wiki's ``comments_enabled`` switch."""
    a = await acting_user(guild_role=CommunityRole.member, initiative=True)
    wiki = await _tool_entity(session, Tool.wiki, a.initiative, a.user)
    rota = await create_wiki_page(session, wiki, a.user, title="Rota")
    rules = await create_wiki_page(session, wiki, a.user, title="Rules")
    b = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    rota_thread = a.g(thread_path("wiki_page", rota.id))

    denied = await client.get(rota_thread, headers=b.headers)
    assert denied.status_code == 403
    assert denied.json()["code"] == CommentMessages.PERMISSION_DENIED

    for page, said in ((rota, "Who is on Tuesday?"), (rules, "Rule 3 is stale")):
        posted = await client.post(
            a.g("/comments"),
            headers=a.headers,
            json={"subject_type": "wiki_page", "subject_id": page.id, "content": said},
        )
        assert posted.status_code == 201, posted.text
        assert posted.json()["subject_id"] == page.id

    listed = await client.get(rota_thread, headers=a.headers)
    assert listed.status_code == 200, listed.text
    assert [c["content"] for c in listed.json()["comments"]] == ["Who is on Tuesday?"]

    # The wiki's own thread is a different thread, and empty.
    wiki_thread = await client.get(a.g(thread_path("wiki", wiki.id)), headers=a.headers)
    assert wiki_thread.status_code == 200
    assert wiki_thread.json()["comments"] == []
    assert wiki_thread.json()["next_cursor"] is None

    # The feed names the page, not the wiki it is filed in.
    recent = await client.get(a.g("/comments/recent"), headers=a.headers)
    pages = [e for e in recent.json()["items"] if e["entity_type"] == "wiki_page"]
    assert {e["entity_id"] for e in pages} == {rota.id, rules.id}
    assert {e["entity_name"] for e in pages} == {"Rota", "Rules"}
    assert all(e["initiative_id"] == a.initiative.id for e in pages)

    await create_resource_grant(
        session, wiki, user=b.user, level=ResourceAccessLevel.read
    )
    allowed = await client.get(rota_thread, headers=b.headers)
    assert allowed.status_code == 200, allowed.text
    posted = await client.post(
        a.g("/comments"),
        headers=b.headers,
        json={
            "subject_type": "wiki_page",
            "subject_id": rota.id,
            "content": "Joining in",
        },
    )
    assert posted.status_code == 201, posted.text

    off = await client.put(
        a.g(f"/tools/{Tool.wiki.value}/{wiki.id}/comments"),
        headers=a.headers,
        json={"comments_enabled": False},
    )
    assert off.status_code == 200, off.text
    listed = await client.get(rota_thread, headers=a.headers)
    assert listed.status_code == 403
    assert listed.json()["code"] == CommentMessages.COMMENTS_DISABLED
    posted = await client.post(
        a.g("/comments"),
        headers=a.headers,
        json={"subject_type": "wiki_page", "subject_id": rota.id, "content": "After"},
    )
    assert posted.status_code == 403
    recent = await client.get(a.g("/comments/recent"), headers=a.headers)
    assert not [e for e in recent.json()["items"] if e["entity_type"] == "wiki_page"]


async def test_the_thread_says_who_may_delete_and_the_route_agrees(
    client, session, acting_user
):
    """The thread's ``can_remove`` matches the delete route: only the author
    deletes a comment. ``can_moderate`` is true for the community admin and an
    initiative role with full access, and false for a manager or a writer."""
    owner = await acting_user(
        guild_role=CommunityRole.admin, initiative=True, project=True
    )
    actors = {
        name: await acting_user(
            guild_role=CommunityRole.member,
            guild=owner.guild,
            initiative=owner.initiative,
            initiative_role=role,
        )
        for name, role in (
            ("author", "member"),
            ("writer", "member"),
            ("manager", "project_manager"),
            ("moderator", "moderator"),
        )
    }
    actors["admin"] = owner
    await create_resource_grant(
        session,
        owner.project,
        all_initiative_members=True,
        level=ResourceAccessLevel.write,
    )
    task = await create_task(session, owner.project)
    comment = await create_comment(session, actors["author"].user, task=task)

    # The author is last because the author's delete succeeds.
    for reader, removes, moderates in (
        ("admin", False, True),
        ("moderator", False, True),
        ("manager", False, False),
        ("writer", False, False),
        ("author", True, False),
    ):
        actor = actors[reader]
        listed = await client.get(
            actor.g(thread_path("task", task.id)), headers=actor.headers
        )
        assert listed.status_code == 200, (reader, listed.text)
        (shown,) = listed.json()["comments"]
        assert shown["can_remove"] is removes, reader
        assert listed.json()["can_moderate"] is moderates, reader

        deleted = await client.delete(
            actor.g(f"/comments/{comment.id}"), headers=actor.headers
        )
        if removes:
            assert deleted.status_code == 204, (reader, deleted.text)
        else:
            assert deleted.status_code == 403, (reader, deleted.text)
            assert deleted.json()["code"] == CommentMessages.AUTHOR_ONLY_DELETE


class TestSuggestionConversations:
    """What a document's editors say about a suggestion in its text: said to
    its editors, kept out of its thread, and closed to its readers."""

    @staticmethod
    def _said(file, content: str = "Why this word?", **extra) -> dict:
        return {
            "subject_type": Tool.file.value,
            "subject_id": file.id,
            "content": content,
            "audience": "editors",
            "suggestion_id": "c0ffee",
            **extra,
        }

    @staticmethod
    def _conversations(file) -> str:
        return f"{thread_path(Tool.file.value, file.id)}&audience=editors"

    async def test_editors_talk_about_a_suggestion_apart_from_the_thread(
        self, client, session, acting_user
    ):
        a = await acting_user(guild_role=CommunityRole.member, initiative=True)
        file = await _tool_entity(session, Tool.file, a.initiative, a.user)
        b = await acting_user(
            guild_role=CommunityRole.member,
            guild=a.guild,
            initiative=a.initiative,
            initiative_role="member",
        )
        await create_resource_grant(
            session, file, user=b.user, level=ResourceAccessLevel.write
        )

        posted = await client.post(
            a.g("/comments"), headers=b.headers, json=self._said(file)
        )
        assert posted.status_code == 201, posted.text
        assert posted.json()["suggestion_id"] == "c0ffee"

        said = await client.get(a.g(self._conversations(file)), headers=a.headers)
        assert said.status_code == 200, said.text
        assert [c["id"] for c in said.json()["comments"]] == [posted.json()["id"]]
        thread = await client.get(
            a.g(thread_path(Tool.file.value, file.id)), headers=a.headers
        )
        assert thread.json()["comments"] == []

    async def test_a_reader_neither_reads_nor_says_one(
        self, client, session, acting_user
    ):
        a = await acting_user(guild_role=CommunityRole.member, initiative=True)
        file = await _tool_entity(session, Tool.file, a.initiative, a.user)
        posted = await client.post(
            a.g("/comments"), headers=a.headers, json=self._said(file)
        )
        assert posted.status_code == 201, posted.text
        reader = await acting_user(
            guild_role=CommunityRole.member,
            guild=a.guild,
            initiative=a.initiative,
            initiative_role="member",
        )
        await create_resource_grant(
            session, file, user=reader.user, level=ResourceAccessLevel.read
        )

        said = await client.get(a.g(self._conversations(file)), headers=reader.headers)
        assert said.status_code == 403
        assert said.json()["code"] == CommentMessages.PERMISSION_DENIED
        # Its row policy hides it however it is asked for: by id, the reader is
        # told only that something in their initiative refused them.
        one = await client.get(
            a.g(f"/comments/{posted.json()['id']}"), headers=reader.headers
        )
        assert one.status_code == 403
        assert one.json()["code"] == CommentMessages.PERMISSION_DENIED
        refused = await client.post(
            a.g("/comments"), headers=reader.headers, json=self._said(file)
        )
        assert refused.status_code == 403

    async def test_editors_resolve_and_reopen_a_conversation_on_words(
        self, client, session, acting_user
    ):
        a = await acting_user(guild_role=CommunityRole.member, initiative=True)
        file = await _tool_entity(session, Tool.file, a.initiative, a.user)
        editor, reader = [
            await acting_user(
                guild_role=CommunityRole.member,
                guild=a.guild,
                initiative=a.initiative,
                initiative_role="member",
            )
            for _ in range(2)
        ]
        await create_resource_grant(
            session, file, user=editor.user, level=ResourceAccessLevel.write
        )
        await create_resource_grant(
            session, file, user=reader.user, level=ResourceAccessLevel.read
        )

        async def say(**extra):
            return await client.post(
                a.g("/comments"), headers=a.headers, json=self._said(file, **extra)
            )

        async def change(actor, comment_id: int, **body):
            return await client.patch(
                a.g(f"/comments/{comment_id}"), headers=actor.headers, json=body
            )

        posted = await say(quote="if a <b> then")
        assert posted.status_code == 201, posted.text
        first = posted.json()
        assert (first["quote"], first["resolved_at"]) == ("if a <b> then", None)

        for misplaced in (
            await say(quote="these words", parent_comment_id=first["id"]),
            await say(quote="these words", audience="members", suggestion_id=None),
        ):
            assert misplaced.status_code == 400, misplaced.text
            assert misplaced.json()["code"] == CommentMessages.QUOTE_NOT_ALLOWED

        resolved = await change(editor, first["id"], resolved=True)
        assert resolved.status_code == 200, resolved.text
        assert resolved.json()["resolved_at"] is not None
        assert resolved.json()["updated_at"] is None
        # Its words are still its author's alone.
        rewritten = await change(editor, first["id"], content="Mine", resolved=False)
        assert rewritten.status_code == 403
        assert rewritten.json()["code"] == CommentMessages.AUTHOR_ONLY_EDIT
        # The reader is not shown it, so there is nothing for them to reopen.
        refused = await change(reader, first["id"], resolved=False)
        assert refused.status_code == 404, refused.text
        said = await client.get(a.g(self._conversations(file)), headers=a.headers)
        assert said.json()["comments"][0]["resolved_at"] is not None
        reopened = await change(editor, first["id"], resolved=False)
        assert reopened.status_code == 200, reopened.text
        assert reopened.json()["resolved_at"] is None

        # A reply, and a suggestion's conversation, have nothing to resolve.
        for other in (
            await say(parent_comment_id=first["id"]),
            await say(suggestion_id="decade"),
        ):
            assert other.status_code == 201, other.text
            unresolvable = await change(editor, other.json()["id"], resolved=True)
            assert unresolvable.status_code == 400, unresolvable.text
            assert unresolvable.json()["code"] == CommentMessages.NOT_RESOLVABLE

    @pytest.mark.parametrize(
        "change",
        [
            {"suggestion_id": None},
            {"audience": "members"},
            {"subject_type": "task"},
        ],
    )
    async def test_only_a_word_to_editors_names_a_suggestion(
        self, client, session, acting_user, change
    ):
        a = await acting_user(
            guild_role=CommunityRole.member, initiative=True, project=True
        )
        file = await _tool_entity(session, Tool.file, a.initiative, a.user)
        payload = self._said(file, **change)
        if change.get("subject_type") == "task":
            payload["subject_id"] = (await create_task(session, a.project)).id

        refused = await client.post(a.g("/comments"), headers=a.headers, json=payload)

        assert refused.status_code == 400, refused.text
        assert refused.json()["code"] == CommentMessages.NOT_ON_A_SUGGESTION
        if change.get("subject_type") == "task":
            # Nor is there a conversation on a suggestion of a task to read.
            listed = await client.get(
                a.g("/comments"),
                headers=a.headers,
                params={
                    "subject_type": "task",
                    "subject_id": payload["subject_id"],
                    "audience": "editors",
                },
            )
            assert listed.status_code == 400, listed.text
            assert listed.json()["code"] == CommentMessages.NOT_ON_A_SUGGESTION
