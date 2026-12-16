"""Endpoint tests for emoji reactions.

The gate under test is the one the design turns on: a reaction is reached
through the thing it is on. Reacting is answering rather than editing, so
reaching the target is the whole gate — read access shows the chips AND adds
one. What stops a reaction is a switch: a thread turned off, or a notice not
taking them.
"""

import pytest
from sqlalchemy import delete as sa_delete

from app.core.messages import ReactionMessages
from app.core.tools import Tool
from app.models.platform.guild import CommunityRole
from app.models.tenant._mixins import ActorKind
from app.models.tenant.resource_grant import ResourceAccessLevel, ResourceGrant
from app.schemas.tenant.reaction import SUGGESTED_EMOJI
from app.services.tenant.reactions import MAX_REACTIONS_PER_USER
from app.testing import (
    create_comment,
    create_post,
    create_project,
    create_reaction,
    create_resource_grant,
    create_task,
    drain_notices,
    guild_of,
    switch_tools,
    thread_path,
)
from app.testing.schema_harness import route_session_to_guild

THUMBS = "\N{THUMBS UP SIGN}"
PARTY = "\N{PARTY POPPER}"


async def _posts_enabled(session, initiative) -> None:
    """Posts are off on a fresh initiative, so a notice test turns them on."""
    await switch_tools(session, initiative, {Tool.post: True})


async def _strip_grants(session, tool: Tool, entity):
    """Leave only the creator's owner grant, so each test states the sharing
    it needs."""
    await route_session_to_guild(session, guild_of(entity))
    await session.exec(
        sa_delete(ResourceGrant).where(
            ResourceGrant.resource_type == tool.value,
            ResourceGrant.resource_id == entity.id,
            ResourceGrant.level != ResourceAccessLevel.owner,
        )
    )
    await session.commit()


async def _comment_on_task(client, actor, task_id: int, content: str = "Hello") -> int:
    created = await client.post(
        actor.g("/comments"),
        headers=actor.headers,
        json={"subject_type": "task", "subject_id": task_id, "content": content},
    )
    assert created.status_code == 201, created.text
    return created.json()["id"]


async def test_a_reaction_toggles_and_rides_with_its_comment(
    client, session, acting_user
):
    """A PUT adds a reaction and the same PUT takes it back. Groups hold the
    order they were first reacted in and count people, with "reacted" answered
    for the caller; the thread, an edit's reply and the recent feed all carry
    them. A duplicate add converges, the per-person ceiling holds against a row
    that slipped in, and text is not an emoji."""
    from sqlmodel import select

    from app.core.reactions import ReactionTarget
    from app.models.tenant.reaction import Reaction

    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    b = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    await create_resource_grant(
        session, a.project, user=b.user, level=ResourceAccessLevel.write
    )
    task = await create_task(session, a.project)
    comment_id = await _comment_on_task(client, a, task.id)
    url = a.g(f"/reactions/comment/{comment_id}")

    added = await client.put(url, headers=a.headers, json={"emoji": THUMBS})
    assert added.status_code == 200, added.text
    body = added.json()
    assert body["target_type"] == "comment"
    assert body["target_id"] == comment_id
    assert body["groups"] == [
        {
            "emoji": THUMBS,
            "count": 1,
            "reacted": True,
            "users": [body["groups"][0]["users"][0]],
        }
    ]
    assert body["groups"][0]["users"][0]["id"] == a.user.id
    removed = await client.put(url, headers=a.headers, json={"emoji": THUMBS})
    assert removed.status_code == 200, removed.text
    assert removed.json()["groups"] == []

    for emoji in (PARTY, THUMBS):
        seen = await client.put(url, headers=a.headers, json={"emoji": emoji})
    assert [g["emoji"] for g in seen.json()["groups"]] == [PARTY, THUMBS]
    theirs = await client.put(url, headers=b.headers, json={"emoji": THUMBS})
    assert theirs.status_code == 200, theirs.text

    listed = await client.get(a.g(thread_path("task", task.id)), headers=a.headers)
    assert listed.status_code == 200
    [comment] = listed.json()["comments"]
    group = next(g for g in comment["reactions"] if g["emoji"] == THUMBS)
    assert group["count"] == 2
    # "reacted" is answered for the caller, not for whoever reacted last.
    assert group["reacted"] is True
    assert {u["id"] for u in group["users"]} == {a.user.id, b.user.id}

    # The edit reply is what the client writes back into its cache.
    edited = await client.patch(
        a.g(f"/comments/{comment_id}"),
        headers=a.headers,
        json={"content": "Hello, again"},
    )
    assert edited.status_code == 200, edited.text
    assert [g["emoji"] for g in edited.json()["reactions"]] == [PARTY, THUMBS]
    feed = await client.get(a.g("/comments/recent"), headers=a.headers)
    assert feed.status_code == 200, feed.text
    [entry] = [e for e in feed.json()["items"] if e["comment_id"] == comment_id]
    assert [g["emoji"] for g in entry["reactions"]] == [PARTY, THUMBS]
    assert entry["reactions"][0]["reacted"] is True

    refused = await client.put(url, headers=a.headers, json={"emoji": "<b>gotcha</b>"})
    assert refused.status_code == 422
    suggested = await client.get(a.g("/reactions/suggested"), headers=a.headers)
    assert suggested.status_code == 200
    assert suggested.json()["items"] == list(SUGGESTED_EMOJI)

    # A row already there from a request that got in first: toggling takes it
    # back with no error and no second row.
    converging = await _comment_on_task(
        client, a, (await create_task(session, a.project)).id
    )
    await route_session_to_guild(session, a.guild.id)
    session.add(
        Reaction(
            target_type=ReactionTarget.comment.value,
            target_id=converging,
            emoji=THUMBS,
            created_by=a.user.id,
            created_by_kind=ActorKind.member,
        )
    )
    await session.commit()
    again = await client.put(
        a.g(f"/reactions/comment/{converging}"),
        headers=a.headers,
        json={"emoji": THUMBS},
    )
    assert again.status_code == 200, again.text
    assert again.json()["groups"] == []
    await route_session_to_guild(session, a.guild.id)
    rows = (
        await session.exec(select(Reaction).where(Reaction.target_id == converging))
    ).all()
    assert rows == []

    # The cap is counted after the insert, so rows added behind the request
    # count, going over rolls the request back, and reaching the cap is allowed.
    # Keycap digits and regional indicators are two runs of distinct emoji.
    capped = await _comment_on_task(
        client, a, (await create_task(session, a.project)).id
    )
    await route_session_to_guild(session, a.guild.id)
    filler = [f"{n}️⃣" for n in range(10)] + [
        chr(0x1F1E6 + n) for n in range(MAX_REACTIONS_PER_USER - 11)
    ]
    for emoji in filler:
        session.add(
            Reaction(
                target_type=ReactionTarget.comment.value,
                target_id=capped,
                emoji=emoji,
                created_by=a.user.id,
                created_by_kind=ActorKind.member,
            )
        )
    await session.commit()
    capped_url = a.g(f"/reactions/comment/{capped}")
    last = await client.put(capped_url, headers=a.headers, json={"emoji": THUMBS})
    assert last.status_code == 200, last.text
    over = await client.put(capped_url, headers=a.headers, json={"emoji": PARTY})
    assert over.status_code == 400
    assert over.json()["code"] == ReactionMessages.TOO_MANY
    await route_session_to_guild(session, a.guild.id)
    held = (
        await session.exec(select(Reaction).where(Reaction.target_id == capped))
    ).all()
    assert len(held) == MAX_REACTIONS_PER_USER, "the refused row was not rolled back"


async def test_reaching_the_target_is_the_whole_gate_and_switches_close_it(
    client, session, acting_user
):
    """A grant on the parent shows the chips and adds one; a co-member without
    one is refused, and the target is not found from another initiative or
    another community. A thread turned off refuses reactions; a notice's own
    switch refuses new ones and stops serving the ones already there until it
    is back on, and only somebody who can edit the notice flips it."""
    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    await _strip_grants(session, Tool.project, a.project)
    shared, unshared = [
        await acting_user(
            guild_role=CommunityRole.member,
            guild=a.guild,
            initiative=a.initiative,
            initiative_role="member",
        )
        for _ in range(2)
    ]
    await create_resource_grant(
        session, a.project, user=shared.user, level=ResourceAccessLevel.read
    )
    elsewhere = await acting_user(
        guild_role=CommunityRole.member, guild=a.guild, initiative=True
    )
    stranger = await acting_user(guild_role=CommunityRole.member)
    task = await create_task(session, a.project)
    comment_id = await _comment_on_task(client, a, task.id)
    url = a.g(f"/reactions/comment/{comment_id}")
    await client.put(url, headers=a.headers, json={"emoji": THUMBS})

    listed = await client.get(a.g(thread_path("task", task.id)), headers=shared.headers)
    assert listed.status_code == 200
    [comment] = listed.json()["comments"]
    assert comment["reactions"][0]["count"] == 1
    # "reacted" answers for the caller, who has not reacted here.
    assert comment["reactions"][0]["reacted"] is False
    added = await client.put(url, headers=shared.headers, json={"emoji": PARTY})
    assert added.status_code == 200, added.text
    assert {g["emoji"] for g in added.json()["groups"]} == {THUMBS, PARTY}

    no_grant = await client.put(url, headers=unshared.headers, json={"emoji": THUMBS})
    assert no_grant.status_code == 403
    other_initiative = await client.put(
        url, headers=elsewhere.headers, json={"emoji": THUMBS}
    )
    assert other_initiative.status_code == 404
    assert other_initiative.json()["code"] == ReactionMessages.TARGET_NOT_FOUND
    # Addressed at the stranger's own community, where the id names nothing.
    other_guild = await client.put(
        stranger.g(f"/reactions/comment/{comment_id}"),
        headers=stranger.headers,
        json={"emoji": THUMBS},
    )
    assert other_guild.status_code == 404

    project = await create_project(session, a.initiative, a.user)
    created = await client.post(
        a.g("/comments"),
        headers=a.headers,
        json={"subject_type": "project", "subject_id": project.id, "content": "before"},
    )
    assert created.status_code == 201
    await route_session_to_guild(session, guild_of(project))
    project.comments_enabled = False
    session.add(project)
    await session.commit()
    thread_off = await client.put(
        a.g(f"/reactions/comment/{created.json()['id']}"),
        headers=a.headers,
        json={"emoji": THUMBS},
    )
    assert thread_off.status_code == 403

    await _posts_enabled(session, a.initiative)
    post = await create_post(session, a.initiative, a.user)
    await _strip_grants(session, Tool.post, post)
    await create_resource_grant(
        session, post, user=shared.user, level=ResourceAccessLevel.read
    )
    switch = a.g(f"/posts/{post.id}/reactions")
    reader_flip = await client.put(
        switch, headers=shared.headers, json={"reactions_enabled": False}
    )
    assert reader_flip.status_code == 403
    allowed = await client.put(
        a.g(f"/reactions/post/{post.id}"), headers=a.headers, json={"emoji": THUMBS}
    )
    assert allowed.status_code == 200, allowed.text
    off = await client.put(switch, headers=a.headers, json={"reactions_enabled": False})
    assert off.status_code == 200, off.text
    assert off.json()["reactions_enabled"] is False
    disabled = await client.put(
        a.g(f"/reactions/post/{post.id}"), headers=a.headers, json={"emoji": PARTY}
    )
    assert disabled.status_code == 409
    assert disabled.json()["code"] == ReactionMessages.DISABLED
    read = await client.get(a.g(f"/posts/{post.id}"), headers=a.headers)
    assert read.status_code == 200, read.text
    assert read.json()["reactions_enabled"] is False
    assert read.json()["reactions"] == []
    back_on = await client.put(
        switch, headers=a.headers, json={"reactions_enabled": True}
    )
    assert back_on.status_code == 200
    again = await client.get(a.g(f"/posts/{post.id}"), headers=a.headers)
    assert [g["emoji"] for g in again.json()["reactions"]] == [THUMBS]


async def test_the_author_hears_one_rolled_up_line_that_reactions_can_unsay(
    client, session, acting_user
):
    """Reacting to your own comment tells nobody. Somebody else's reaction
    writes one bell line and one queued digest line; more reactions roll into
    the unread line, counting people, and taking them back unsays it and
    withdraws the queued line. Once read, the line takes no more."""
    from sqlmodel import select

    from app.models.platform.notification import Notification, NotificationType
    from app.models.tenant.batched_notice import BatchedNotice
    from app.services.platform import user_notifications

    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    b, c = [
        await acting_user(
            guild_role=CommunityRole.member,
            guild=a.guild,
            initiative=a.initiative,
            initiative_role="member",
        )
        for _ in range(2)
    ]
    for reactor in (b, c):
        await create_resource_grant(
            session, a.project, user=reactor.user, level=ResourceAccessLevel.write
        )
    task = await create_task(session, a.project)
    comment_id = await _comment_on_task(client, a, task.id)
    url = a.g(f"/reactions/comment/{comment_id}")

    async def _bell():
        await drain_notices()
        session.expunge_all()
        return (
            await session.exec(
                select(Notification).where(
                    Notification.user_id == a.user.id,
                    Notification.type == NotificationType.comment_reaction,
                )
            )
        ).all()

    async def _queued():
        await route_session_to_guild(session, a.guild.id)
        return (
            await session.exec(
                select(BatchedNotice).where(BatchedNotice.user_id == a.user.id)
            )
        ).all()

    own = await client.put(url, headers=a.headers, json={"emoji": THUMBS})
    assert own.status_code == 200, own.text
    await drain_notices()
    everyone = (
        await session.exec(
            select(Notification).where(
                Notification.type == NotificationType.comment_reaction
            )
        )
    ).all()
    assert everyone == []
    await client.put(url, headers=a.headers, json={"emoji": THUMBS})

    reacted = await client.put(url, headers=b.headers, json={"emoji": THUMBS})
    assert reacted.status_code == 200, reacted.text
    [line] = await _bell()
    assert line.data["emoji"] == THUMBS
    [queued] = await _queued()
    assert queued.emoji == THUMBS

    await client.put(url, headers=b.headers, json={"emoji": PARTY})
    [line] = await _bell()
    assert line.data["count"] == 2
    # Take the party popper back: the line keeps the other one and says so.
    await client.put(url, headers=b.headers, json={"emoji": PARTY})
    [line] = await _bell()
    assert line.data["count"] == 1
    assert [entry["emoji"] for entry in line.data["reactions"]] == [THUMBS]
    # Take the last one back and the line has nothing left to say.
    await client.put(url, headers=b.headers, json={"emoji": THUMBS})
    assert await _bell() == []
    assert await _queued() == []
    # Reacted and taken back before anything was delivered: nothing is left.
    for _ in range(2):
        await client.put(url, headers=b.headers, json={"emoji": THUMBS})
    assert await _bell() == []

    for reactor, emoji in ((b, THUMBS), (c, PARTY), (c, THUMBS)):
        reacted = await client.put(url, headers=reactor.headers, json={"emoji": emoji})
        assert reacted.status_code == 200, reacted.text
    [line] = await _bell()
    data = line.data
    assert data["count"] == 3
    # Two people, three gestures — the sentence counts people.
    assert data["reactor_count"] == 2
    assert set(data["reactor_ids"]) == {b.user.id, c.user.id}
    assert [entry["emoji"] for entry in data["reactions"]] == [THUMBS, PARTY, THUMBS]
    # The top-level fields name the most recent reaction.
    assert data["emoji"] == THUMBS
    assert data["reactor_id"] == c.user.id

    await user_notifications.mark_all_notifications_read(session, user_id=a.user.id)
    await session.commit()
    await client.put(url, headers=b.headers, json={"emoji": PARTY})
    assert len(await _bell()) == 2


async def test_a_reaction_is_its_reactors_to_change(session, acting_user, reading_as):
    """Another member and the community's admin see someone's reaction but
    neither take it off nor add one in their name in the database: what they
    add is theirs."""
    from sqlalchemy.exc import DBAPIError
    from sqlmodel import select

    from app.models.tenant.reaction import Reaction

    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    task = await create_task(session, a.project)
    comment = await create_comment(session, a.user, task=task)
    await create_reaction(session, a.user, comment=comment)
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

    for outsider in (other, admin):
        asking = await reading_as(outsider.user.id, a.guild.id)
        assert (await asking.exec(select(Reaction.created_by))).all() == [a.user.id]
        gone = await asking.exec(sa_delete(Reaction))
        assert gone.rowcount == 0
        mine = Reaction(
            target_type="comment",
            target_id=comment.id,
            emoji=PARTY,
            created_by=a.user.id,
            created_by_kind=ActorKind.member,
        )
        asking.add(mine)
        await asking.flush()
        await asking.refresh(mine)
        assert mine.created_by == outsider.user.id
        mine.created_by = a.user.id
        asking.add(mine)
        with pytest.raises(DBAPIError, match="an author does not change"):
            await asking.flush()


async def test_purging_a_post_takes_what_names_it(client, session, acting_user):
    """Reactions on the post and on its comments, and opens of it, go with the
    post: they name it by id, and nothing could remove them once it is gone.
    They are a member's own, which the admin purging never reaches, and the
    purge takes them all the same."""
    from sqlmodel import select

    from app.models.tenant.personal_item import PersonalItem
    from app.models.tenant.reaction import Reaction

    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    await _posts_enabled(session, a.initiative)
    post = await create_post(session, a.initiative, a.user)
    comment = await create_comment(session, a.user, post=post)
    b = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    for path in (
        f"/reactions/post/{post.id}",
        f"/reactions/comment/{comment.id}",
    ):
        resp = await client.put(a.g(path), headers=b.headers, json={"emoji": THUMBS})
        assert resp.status_code == 200, resp.text
    viewed = await client.put(
        a.g(f"/personal-items/view/post/{post.id}"), headers=b.headers
    )
    assert viewed.status_code == 200, viewed.text

    trashed = await client.delete(a.g(f"/posts/{post.id}"), headers=a.headers)
    assert trashed.status_code in (200, 204), trashed.text
    purged = await client.delete(a.g(f"/trash/post/{post.id}/purge"), headers=a.headers)
    assert purged.status_code == 204, purged.text

    await route_session_to_guild(session, a.guild.id)
    assert (await session.exec(select(Reaction))).all() == []
    assert (await session.exec(select(PersonalItem))).all() == []
