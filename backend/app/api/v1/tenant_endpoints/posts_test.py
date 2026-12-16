"""Tests for the post endpoints — CRUD, the board's order, pinning, scheduling,
and the authorization gates (feature gate, role create gate, DAC levels).

The post-specific concerns beyond the usual tool contract are the three things
the board owns: what order notices come back in, who may lift one above the
others, and when a notice becomes something other people can see.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx2 import AsyncClient
from sqlalchemy import text
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.errors import CodedError
from app.core.tools import Tool
from app.models.platform.guild import CommunityRole
from app.models.platform.notification import Notification, NotificationType
from app.models.tenant.post import Post
from app.models.tenant.resource_grant import ResourceAccessLevel
from app.schemas.tenant.post import MAX_POST_TEXT_CHARS
from app.testing import (
    Actor,
    create_comment,
    create_post,
    create_resource_grant,
    drain_notices,
    grant_role_permission,
    lexical_body,
    refusal_body,
    route_as,
    strip_non_owner_grants,
    switch_tools,
)


async def _posts_enabled(session: AsyncSession, initiative) -> None:
    await switch_tools(session, initiative, {Tool.post: True})


async def _joins(acting_user, actor: Actor, **overrides: Any) -> Actor:
    """Another account in the same guild and initiative as ``actor``."""
    return await acting_user(
        **{
            "guild_role": CommunityRole.member,
            "guild": actor.guild,
            "initiative": actor.initiative,
            **overrides,
        }
    )


async def _draft(session: AsyncSession, actor: Actor, **fields: Any) -> Post:
    """A notice written but scheduled for tomorrow, so it is not up yet."""
    return await create_post(
        session,
        actor.initiative,
        actor.user,
        published_at=None,
        scheduled_for=datetime.now(UTC) + timedelta(days=1),
        **{"name": "Embargoed", **fields},
    )


@pytest.fixture
async def board(acting_user, session) -> Actor:
    """A guild admin with an initiative whose board is switched on."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    await _posts_enabled(session, a.initiative)
    return a


@dataclass
class _DraftScene:
    """A notice that is not up yet, whoever wrote it, and somebody else in the
    initiative it is not up for."""

    author: Actor
    reader: Actor
    draft: Post


@pytest.fixture
async def draft_scene(acting_user, session) -> _DraftScene:
    """An embargoed notice and the two people around it.

    The author is an ordinary member, not a guild admin, so what keeps the
    draft theirs is the notice's own grants. The reader is somebody else in
    the same initiative, so the notice's default sharing already reaches
    them — being shared with is not the same as being up.
    """
    author = await acting_user(guild_role=CommunityRole.member, initiative=True)
    reader = await _joins(acting_user, author)
    await _posts_enabled(session, author.initiative)
    return _DraftScene(
        author=author, reader=reader, draft=await _draft(session, author)
    )


async def _notifications_for(
    session: AsyncSession, user_id: int, ntype: NotificationType
) -> list[Notification]:
    await drain_notices()
    await session.exec(text("SET search_path TO public"))
    result = await session.exec(
        select(Notification).where(
            Notification.user_id == user_id,
            Notification.type == ntype,
        )
    )
    return list(result.all())


async def test_a_notice_is_written_and_edited_within_its_limits(
    client: AsyncClient, board: Actor, session
):
    """Posting seeds the author's owner grant and puts the notice up. The
    length ceiling is inclusive and holds on an edit too; every instant needs
    an offset; a schedule already past posts it now; a published notice cannot
    be rescheduled; and a board switched off takes nothing."""
    created = await client.post(
        board.g("/posts/"),
        headers=board.headers,
        json={
            "name": "Server maintenance Sunday",
            "initiative_id": board.initiative.id,
            "body": lexical_body("We are upgrading at 9am."),
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["name"] == "Server maintenance Sunday"
    assert body["can"]["delete"] is True
    assert body["is_pinned"] is False
    assert body["pinned_at"] is None
    assert body["excerpt"] == "We are upgrading at 9am."
    post_id = body["id"]

    updated = await client.patch(
        board.g(f"/posts/{post_id}"),
        headers=board.headers,
        json={"name": "Final", "body": lexical_body("Rewritten.")},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["name"] == "Final"
    assert updated.json()["excerpt"] == "Rewritten."

    # A board is read, not studied: something longer than this is a file.
    for length, status, detail in (
        (MAX_POST_TEXT_CHARS, 201, None),
        (MAX_POST_TEXT_CHARS + 1, 422, "POST_BODY_TOO_LONG"),
    ):
        response = await client.post(
            board.g("/posts/"),
            headers=board.headers,
            json={
                "name": "War and Peace",
                "initiative_id": board.initiative.id,
                "body": lexical_body("x" * length),
            },
        )
        assert response.status_code == status, (length, response.text)
        assert response.json().get("code") == detail
    grown = await client.patch(
        board.g(f"/posts/{post_id}"),
        headers=board.headers,
        json={"body": lexical_body("x" * (MAX_POST_TEXT_CHARS + 1))},
    )
    assert grown.status_code == 422
    assert grown.json()["code"] == "POST_BODY_TOO_LONG"

    naive = "2099-10-20T12:00:00"
    draft = await _draft(session, board)
    new = {"name": "With a deadline", "initiative_id": board.initiative.id}
    poll = {"options": [{"text": "Yes"}, {"text": "No"}], "closes_at": naive}
    for method, path, payload in (
        ("POST", "/posts/", {**new, "scheduled_for": naive}),
        ("POST", "/posts/", {**new, "poll": poll}),
        ("PUT", f"/posts/{post_id}/pin", {"pinned": True, "expires_at": naive}),
        ("PATCH", f"/posts/{draft.id}", {"scheduled_for": naive}),
    ):
        response = await client.request(
            method, board.g(path), headers=board.headers, json=payload
        )
        assert response.status_code == 422, (path, response.text)
    for offset in ("Z", "+02:00"):
        response = await client.post(
            board.g("/posts/"),
            headers=board.headers,
            json={
                "name": "Scheduled",
                "initiative_id": board.initiative.id,
                "scheduled_for": f"2099-10-20T12:00:00{offset}",
            },
        )
        assert response.status_code == 201, (offset, response.text)
        assert datetime.fromisoformat(
            response.json()["scheduled_for"]
        ) == datetime.fromisoformat(f"2099-10-20T12:00:00{offset}")

    # An instant that has already gone is somebody asking for it now.
    backdated = await client.post(
        board.g("/posts/"),
        headers=board.headers,
        json={
            "name": "Backdated",
            "initiative_id": board.initiative.id,
            "body": lexical_body("Now."),
            "scheduled_for": (datetime.now(UTC) - timedelta(minutes=5)).isoformat(),
        },
    )
    assert backdated.status_code == 201
    assert backdated.json()["is_published"] is True
    assert backdated.json()["scheduled_for"] is None

    # Publication is not reversible: the people it was announced to were told.
    rescheduled = await client.patch(
        board.g(f"/posts/{post_id}"),
        headers=board.headers,
        json={"scheduled_for": (datetime.now(UTC) + timedelta(days=1)).isoformat()},
    )
    assert rescheduled.status_code == 409
    assert rescheduled.json()["code"] == "POST_ALREADY_PUBLISHED"

    # The factory switches every tool on, so the board is switched off here.
    await switch_tools(session, board.initiative, {Tool.post: False})
    switched_off = await client.post(
        board.g("/posts/"),
        headers=board.headers,
        json={"name": "Nope", "initiative_id": board.initiative.id},
    )
    assert switched_off.status_code == 403
    assert switched_off.json() == refusal_body(Tool.post.disabled())


async def test_the_board_lists_whole_signed_notices_with_their_talk(
    client: AsyncClient, board: Actor, session
):
    """A board renders its notices, so the list carries whole posts — body,
    author, live comment count and reaction chips — unlike every other tool
    list, and pages in fives because each row is an editor the client mounts."""
    from app.services.tenant.soft_delete import soft_delete_entity

    busy = await create_post(
        session,
        board.initiative,
        board.user,
        name="Busy",
        body=lexical_body("All clear."),
    )
    quiet = await create_post(session, board.initiative, board.user, name="Quiet")
    await create_comment(session, board.user, post=busy)
    await create_comment(session, board.user, post=busy)
    trashed = await create_comment(session, board.user, post=quiet)
    await soft_delete_entity(
        session, trashed, deleted_by_user_id=board.user.id, retention_days=30
    )
    await session.commit()
    toggled = await client.put(
        board.g(f"/reactions/post/{busy.id}"),
        headers=board.headers,
        json={"emoji": "🎉"},
    )
    assert toggled.status_code == 200, toggled.text

    listing = await client.get(board.g("/posts/"), headers=board.headers)
    assert listing.status_code == 200
    items = {p["name"]: p for p in listing.json()["items"]}
    item = items["Busy"]
    assert item["body"]["root"]["children"][0]["children"][0]["text"] == "All clear."
    assert item["excerpt"] == "All clear."
    assert {name: p["comment_count"] for name, p in items.items()} == {
        "Busy": 2,
        "Quiet": 0,
    }
    assert [(g["emoji"], g["count"], g["reacted"]) for g in item["reactions"]] == [
        ("🎉", 1, True)
    ]
    author = item["author"]
    assert author["id"] == board.user.id
    assert author["username"] == board.user.username
    assert "profile_decorations" in author
    assert "presence" in author

    detail = await client.get(board.g(f"/posts/{busy.id}"), headers=board.headers)
    assert detail.status_code == 200
    assert detail.json()["body"] == item["body"]
    assert detail.json()["reactions"] == item["reactions"]
    cleared = await client.get(board.g(f"/posts/{quiet.id}"), headers=board.headers)
    assert cleared.json()["comment_count"] == 0

    for i in range(5):
        await create_post(session, board.initiative, board.user, name=f"Notice {i}")
    paged = await client.get(board.g("/posts/"), headers=board.headers)
    assert paged.status_code == 200
    payload = paged.json()
    assert payload["page_size"] == 5
    assert len(payload["items"]) == 5
    assert payload["total_count"] == 7
    assert payload["has_next"] is True
    too_big = await client.get(board.g("/posts/?page_size=200"), headers=board.headers)
    assert too_big.status_code == 422


async def test_the_board_orders_live_pins_first_then_by_publication(
    client: AsyncClient, board: Actor, session
):
    """Live pins on top, then newest first by when a notice went up. A lapsed
    pin reads exactly like no pin, and pinning it again is a new pin; naming a
    ``sort_by`` opts out of the pinned band."""
    base = datetime(2026, 1, 1, tzinfo=UTC)
    old = await create_post(
        session,
        board.initiative,
        board.user,
        name="Old",
        created_at=base,
        published_at=base,
        pinned_at=base,
        pinned_by=board.user.id,
        pin_expires_at=base + timedelta(days=1),
    )
    await create_post(
        session,
        board.initiative,
        board.user,
        name="New",
        created_at=base + timedelta(days=2),
        published_at=base + timedelta(days=2),
    )

    listing = await client.get(board.g("/posts/"), headers=board.headers)
    items = listing.json()["items"]
    assert [p["name"] for p in items] == ["New", "Old"]
    # The record of the lapsed pin survives; only its force has gone.
    lapsed = next(p for p in items if p["name"] == "Old")
    assert lapsed["is_pinned"] is False
    assert lapsed["pinned_at"] is not None
    assert lapsed["pinned_by"] == old.pinned_by

    repinned = await client.put(
        board.g(f"/posts/{old.id}/pin"), headers=board.headers, json={"pinned": True}
    )
    assert repinned.status_code == 200, repinned.text
    assert datetime.fromisoformat(repinned.json()["pinned_at"]) > base
    assert repinned.json()["is_pinned"] is True
    assert repinned.json()["pin_expires_at"] is None
    reordered = await client.get(board.g("/posts/"), headers=board.headers)
    assert [p["name"] for p in reordered.json()["items"]] == ["Old", "New"]

    by_name = await client.get(board.g("/posts/?sort_by=name"), headers=board.headers)
    assert [p["name"] for p in by_name.json()["items"]] == ["New", "Old"]

    # Written last week and published today leads written yesterday.
    now = datetime.now(UTC)
    await create_post(
        session,
        board.initiative,
        board.user,
        name="Written yesterday",
        created_at=now - timedelta(days=1),
        published_at=now - timedelta(days=1),
    )
    await create_post(
        session,
        board.initiative,
        board.user,
        name="Written last week, up today",
        created_at=now - timedelta(days=7),
        published_at=now,
    )
    dated = await client.get(board.g("/posts/"), headers=board.headers)
    assert [p["name"] for p in dated.json()["items"]] == [
        "Old",
        "Written last week, up today",
        "Written yesterday",
        "New",
    ]


async def test_a_plain_member_reads_and_reacts_but_cannot_post_pin_or_delete(
    client: AsyncClient, acting_user, board: Actor, session
):
    """Reading a notice is enough to react to it. Posting takes the role's
    create permission, deleting takes ownership, and pinning takes initiative
    authority: owning the post is not enough. The read gate runs before the
    manager check, and the roster waits only on who can open the notice."""
    b = await _joins(acting_user, board, initiative_role="member")
    shared = await create_post(session, board.initiative, board.user, name="Shared")
    hidden = await create_post(session, board.initiative, board.user, name="Private")
    await strip_non_owner_grants(session, hidden, board.user.id)
    own = await create_post(session, board.initiative, b.user, name="Theirs")

    refused = await client.post(
        b.g("/posts/"),
        headers=b.headers,
        json={"name": "Unauthorized", "initiative_id": board.initiative.id},
    )
    assert refused.status_code == 403
    denied, body = Tool.post.create_denied(), refused.json()
    assert (body["code"], body["params"]) == (denied.code, denied.params)

    listing = await client.get(b.g("/posts/"), headers=b.headers)
    assert listing.status_code == 200
    assert {p["name"] for p in listing.json()["items"]} == {"Shared", "Theirs"}

    reacted = await client.put(
        b.g(f"/reactions/post/{shared.id}"), headers=b.headers, json={"emoji": "👍"}
    )
    assert reacted.status_code == 200, reacted.text
    unseen = await client.put(
        b.g(f"/reactions/post/{hidden.id}"), headers=b.headers, json={"emoji": "👍"}
    )
    assert unseen.status_code in (403, 404), unseen.text

    denied = await client.put(
        b.g(f"/posts/{own.id}/pin"), headers=b.headers, json={"pinned": True}
    )
    assert denied.status_code == 403
    assert denied.json()["code"] == "POST_PIN_MANAGER_REQUIRED"
    unreadable = await client.put(
        b.g(f"/posts/{hidden.id}/pin"), headers=b.headers, json={"pinned": True}
    )
    assert unreadable.status_code in (403, 404)
    assert unreadable.json()["code"] != "POST_PIN_MANAGER_REQUIRED"

    pinned = await client.put(
        board.g(f"/posts/{own.id}/pin"), headers=board.headers, json={"pinned": True}
    )
    assert pinned.status_code == 200
    assert pinned.json()["is_pinned"] is True
    assert pinned.json()["pinned_by"] == board.user.id
    # An end date on a live pin changes the end date and keeps the pin's time.
    with_expiry = await client.put(
        board.g(f"/posts/{own.id}/pin"),
        headers=board.headers,
        json={
            "pinned": True,
            "expires_at": (datetime.now(UTC) + timedelta(days=3)).isoformat(),
        },
    )
    assert with_expiry.status_code == 200
    assert with_expiry.json()["pinned_at"] == pinned.json()["pinned_at"]
    assert with_expiry.json()["pin_expires_at"] is not None
    past = await client.put(
        board.g(f"/posts/{own.id}/pin"),
        headers=board.headers,
        json={
            "pinned": True,
            "expires_at": (datetime.now(UTC) - timedelta(days=1)).isoformat(),
        },
    )
    assert past.status_code == 422
    assert past.json()["code"] == "POST_PIN_EXPIRY_IN_PAST"
    unpinned = await client.put(
        board.g(f"/posts/{own.id}/pin"), headers=board.headers, json={"pinned": False}
    )
    assert unpinned.status_code == 200
    assert unpinned.json()["pinned_at"] is None
    assert unpinned.json()["pinned_by"] is None
    assert unpinned.json()["pin_expires_at"] is None
    assert unpinned.json()["is_pinned"] is False

    not_theirs = await client.delete(b.g(f"/posts/{shared.id}"), headers=b.headers)
    assert not_theirs.status_code == 403
    deleted = await client.delete(board.g(f"/posts/{shared.id}"), headers=board.headers)
    assert deleted.status_code == 204

    roster_post = await create_post(
        session, board.initiative, board.user, name="Roster"
    )
    waiting = await client.get(
        board.g(f"/posts/{roster_post.id}/reads"), headers=board.headers
    )
    assert [row["id"] for row in waiting.json()["unread"]] == [b.user.id]
    await grant_role_permission(
        session, board.initiative, Tool.post.view_permission, enabled=False
    )
    kept_off = await client.get(
        board.g(f"/posts/{roster_post.id}/reads"), headers=board.headers
    )
    assert kept_off.status_code == 200
    assert kept_off.json()["unread"] == []


async def test_publishing_tells_whoever_the_notice_is_shared_with(
    client: AsyncClient, acting_user, board: Actor, session
):
    """The fan-out follows the post's own grants, not the initiative roster,
    and never the author. A scheduled notice tells nobody until it is posted,
    and posting it twice is a double click that tells nobody twice."""
    named = await _joins(acting_user, board)
    bystander = await _joins(acting_user, board)
    published = NotificationType.post_published

    now = await client.post(
        board.g("/posts/"),
        headers=board.headers,
        json={
            "name": "Doors open at seven",
            "initiative_id": board.initiative.id,
            "body": lexical_body("Bring a chair."),
        },
    )
    assert now.status_code == 201
    assert now.json()["is_published"] is True
    assert len(await _notifications_for(session, named.user.id, published)) == 1
    assert len(await _notifications_for(session, bystander.user.id, published)) == 1
    assert await _notifications_for(session, board.user.id, published) == []

    private = await client.post(
        board.g("/posts/"),
        headers=board.headers,
        json={
            "name": "Just for you",
            "initiative_id": board.initiative.id,
            "body": lexical_body("A word in private."),
            "grants": [{"user_id": named.user.id, "level": "read"}],
        },
    )
    assert private.status_code == 201
    assert len(await _notifications_for(session, named.user.id, published)) == 2
    assert len(await _notifications_for(session, bystander.user.id, published)) == 1

    scheduled = await client.post(
        board.g("/posts/"),
        headers=board.headers,
        json={
            "name": "Tomorrow's news",
            "initiative_id": board.initiative.id,
            "body": lexical_body("Not yet."),
            "scheduled_for": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
        },
    )
    assert scheduled.status_code == 201
    payload = scheduled.json()
    assert payload["is_published"] is False
    assert payload["published_at"] is None
    assert payload["scheduled_for"] is not None
    assert len(await _notifications_for(session, named.user.id, published)) == 2
    assert len(await _notifications_for(session, bystander.user.id, published)) == 1

    for _ in range(2):
        cleared = await client.patch(
            board.g(f"/posts/{payload['id']}"),
            headers=board.headers,
            json={"scheduled_for": None},
        )
        assert cleared.status_code == 200
        assert cleared.json()["is_published"] is True
    assert len(await _notifications_for(session, named.user.id, published)) == 3
    assert len(await _notifications_for(session, bystander.user.id, published)) == 2


async def test_a_draft_reaches_nobody_but_whoever_could_edit_it(
    client: AsyncClient, draft_scene: _DraftScene, session, role_session
):
    """The draft leg is write access, not any access: the notice is already
    shared with the reader and every door still answers them as if it were not
    there — board, unread list, receipts, comments, reactions, export and
    counts. Its author, and anybody given write on it, keeps every door."""
    from app.services.export.adapters import ADAPTERS
    from app.services.export.adapters.post import PostAdapter

    author, reader, draft = draft_scene.author, draft_scene.reader, draft_scene.draft
    guild_id = author.guild.id

    mine = await client.get(author.g("/posts/"), headers=author.headers)
    theirs = await client.get(reader.g("/posts/"), headers=reader.headers)
    assert [p["id"] for p in mine.json()["items"]] == [draft.id]
    assert theirs.json()["items"] == []
    assert theirs.json()["total_count"] == 0
    unread = await client.get(
        reader.g("/posts/"), headers=reader.headers, params={"unread": "true"}
    )
    assert unread.json()["items"] == []
    marked = await client.post(
        reader.g("/posts/read"), headers=reader.headers, json={"post_ids": [draft.id]}
    )
    assert marked.json()["marked"] == 0

    for method, url, kwargs in (
        ("GET", reader.g(f"/posts/{draft.id}"), {}),
        (
            "GET",
            reader.g("/comments/"),
            {"params": {"subject_type": "post", "subject_id": draft.id}},
        ),
        (
            "POST",
            reader.g("/comments/"),
            {
                "json": {
                    "content": "Seen it",
                    "subject_type": "post",
                    "subject_id": draft.id,
                }
            },
        ),
        ("PUT", reader.g(f"/reactions/post/{draft.id}"), {"json": {"emoji": "👍"}}),
    ):
        response = await client.request(method, url, headers=reader.headers, **kwargs)
        assert response.status_code == 404, (method, url, response.text)

    # The export seam resolves an id the caller chose, on the request login
    # routed as the caller, so it asks the same question the board does.
    as_reader = await role_session("app_user")
    await route_as(as_reader, user_id=reader.user.id, guild_id=guild_id)
    with pytest.raises(CodedError) as refusal:
        await ADAPTERS["post"].fetch(as_reader, reader.user, guild_id, draft.id)
    assert refusal.value.status_code == 404

    assert (
        await client.get(author.g(f"/posts/{draft.id}"), headers=author.headers)
    ).status_code == 200
    assert (
        await client.put(
            author.g(f"/reactions/post/{draft.id}"),
            headers=author.headers,
            json={"emoji": "👍"},
        )
    ).status_code == 200
    as_author = await role_session("app_user")
    await route_as(as_author, user_id=author.user.id, guild_id=guild_id)
    assert await ADAPTERS["post"].fetch(as_author, author.user, guild_id, draft.id)

    # Counts and exports carry only what has gone up, for the author too.
    live = await create_post(session, author.initiative, author.user, name="Live one")
    counts = await client.get(
        reader.g("/tools/counts/by-initiative"), headers=reader.headers
    )
    assert counts.json()["counts"]["post"][str(author.initiative.id)] == 1
    assert await PostAdapter().initiative_ids(session, author.initiative.id) == [
        live.id
    ]

    await create_resource_grant(
        session, draft, level=ResourceAccessLevel.write, user=reader.user
    )
    as_editor = await client.get(reader.g("/posts/"), headers=reader.headers)
    assert {p["id"] for p in as_editor.json()["items"]} == {draft.id, live.id}


async def test_a_reader_marks_notices_read_and_unread_for_themselves(
    client: AsyncClient, acting_user, board: Actor, session
):
    """A receipt says this reader saw it and nothing about anybody else. Marking
    the same page twice is free, only a notice the board would show them can
    be marked, the author's own notice never counts as read, and unmarking is
    idempotent."""
    reader = await _joins(acting_user, board)
    other = await _joins(acting_user, board)
    first = await create_post(session, board.initiative, board.user, name="Read me")
    second = await create_post(
        session, board.initiative, board.user, name="Still to read"
    )
    hidden = await create_post(session, board.initiative, board.user, name="Not theirs")
    await strip_non_owner_grants(session, hidden, board.user.id)

    before = await client.get(reader.g("/posts/"), headers=reader.headers)
    assert {p["name"]: p["is_read"] for p in before.json()["items"]} == {
        "Read me": False,
        "Still to read": False,
    }

    body = {"post_ids": [first.id]}
    marked = await client.post(
        reader.g("/posts/read"), headers=reader.headers, json=body
    )
    assert marked.status_code == 200
    assert marked.json()["marked"] == 1
    again = await client.post(
        reader.g("/posts/read"), headers=reader.headers, json=body
    )
    assert again.json()["marked"] == 0
    # The reader is in the initiative, but the notice is not shared with them.
    unseen = await client.post(
        reader.g("/posts/read"), headers=reader.headers, json={"post_ids": [hidden.id]}
    )
    assert unseen.status_code == 200
    assert unseen.json()["marked"] == 0

    theirs = await client.get(reader.g("/posts/"), headers=reader.headers)
    others = await client.get(other.g("/posts/"), headers=other.headers)
    assert {p["name"]: p["is_read"] for p in theirs.json()["items"]} == {
        "Read me": True,
        "Still to read": False,
    }
    assert {p["name"]: p["is_read"] for p in others.json()["items"]} == {
        "Read me": False,
        "Still to read": False,
    }
    left = await client.get(
        reader.g("/posts/"), headers=reader.headers, params={"unread": "true"}
    )
    assert [p["name"] for p in left.json()["items"]] == ["Still to read"]
    assert left.json()["total_count"] == 1

    own = await client.post(
        board.g("/posts/read"),
        headers=board.headers,
        json={"post_ids": [first.id, second.id]},
    )
    assert own.json()["marked"] == 0
    counted = await client.get(board.g("/posts/"), headers=board.headers)
    assert {p["name"]: p["read_count"] for p in counted.json()["items"]} == {
        "Read me": 1,
        "Still to read": 0,
        "Not theirs": 0,
    }

    for _ in range(2):
        unmarked = await client.delete(
            reader.g(f"/posts/{first.id}/read"), headers=reader.headers
        )
        assert unmarked.status_code == 204
    after = await client.get(reader.g("/posts/"), headers=reader.headers)
    assert {p["name"]: p["is_read"] for p in after.json()["items"]} == {
        "Read me": False,
        "Still to read": False,
    }


async def test_the_roster_answers_against_who_the_notice_is_for_now(
    client: AsyncClient, acting_user, board: Actor, session
):
    """The roster says who read it and who has not, leaves the author off both
    sides, waits only on who it was shared with, and once the sharing goes a
    receipt left behind counts on neither side."""
    reader = await _joins(acting_user, board)
    waiting = await _joins(acting_user, board)
    post = await create_post(session, board.initiative, board.user, name="Roster")
    await client.post(
        reader.g("/posts/read"), headers=reader.headers, json={"post_ids": [post.id]}
    )

    roster = await client.get(board.g(f"/posts/{post.id}/reads"), headers=board.headers)
    assert roster.status_code == 200
    body = roster.json()
    assert [row["id"] for row in body["read"]] == [reader.user.id]
    assert body["read"][0]["read_at"] is not None
    assert [row["id"] for row in body["unread"]] == [waiting.user.id]

    created = await client.post(
        board.g("/posts/"),
        headers=board.headers,
        json={
            "name": "Just for you",
            "initiative_id": board.initiative.id,
            "body": lexical_body("A word."),
            "grants": [{"user_id": waiting.user.id, "level": "read"}],
        },
    )
    narrow = (
        await client.get(
            board.g(f"/posts/{created.json()['id']}/reads"), headers=board.headers
        )
    ).json()
    assert [row["id"] for row in narrow["unread"]] == [waiting.user.id]

    # The sharing goes; the receipt does not.
    await strip_non_owner_grants(session, post, board.user.id)
    listing = await client.get(board.g("/posts/"), headers=board.headers)
    counts = {p["name"]: p["read_count"] for p in listing.json()["items"]}
    assert counts["Roster"] == 0
    gone = (
        await client.get(board.g(f"/posts/{post.id}/reads"), headers=board.headers)
    ).json()
    assert gone["read"] == []
    assert gone["unread"] == []


async def test_a_guild_admin_can_mark_read_without_a_grant(
    client: AsyncClient, acting_user, session
):
    """A guild admin reaches every notice in their community without a grant
    row, so the board shows them one. Refusing the receipt would leave
    everything they read permanently unread."""
    author = await acting_user(guild_role=CommunityRole.member, initiative=True)
    admin = await _joins(acting_user, author, guild_role=CommunityRole.admin)
    await _posts_enabled(session, author.initiative)
    post = await create_post(
        session, author.initiative, author.user, name="Admin reads"
    )
    await strip_non_owner_grants(session, post, author.user.id)

    # The board shows it to them — the real request names its initiative,
    # which is the scope where a guild admin's authority answers.
    view = {"initiative_id": author.initiative.id}
    listing = await client.get(admin.g("/posts/"), headers=admin.headers, params=view)
    assert [p["id"] for p in listing.json()["items"]] == [post.id]

    # ...so marking it read has to work.
    marked = await client.post(
        admin.g("/posts/read"), headers=admin.headers, json={"post_ids": [post.id]}
    )
    assert marked.json()["marked"] == 1

    after = await client.get(admin.g("/posts/"), headers=admin.headers, params=view)
    assert [p["is_read"] for p in after.json()["items"]] == [True]
