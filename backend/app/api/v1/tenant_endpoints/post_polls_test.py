"""Tests for the question a notice asks.

The poll's own concerns, beyond the tool contract the post already carries:
who may write the question versus who may answer it, what a rewrite is allowed
to change once somebody has answered, and how much of the answer each reader
is shown.
"""

from datetime import UTC, datetime, timedelta

import pytest
from httpx2 import AsyncClient
from sqlalchemy.exc import DBAPIError
from sqlmodel import delete, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.tools import Tool
from app.models.platform.guild import CommunityRole
from app.models.tenant.post_poll import PostPoll, PostPollVote
from app.models.tenant.post_read import PostRead
from app.testing import (
    create_post,
    create_post_poll,
    lexical_body,
    route_as,
    switch_tools,
)


async def _posts_enabled(session: AsyncSession, initiative) -> None:
    await switch_tools(session, initiative, {Tool.post: True})


def _poll_payload(**overrides):
    return {
        "question": "Which night works?",
        "options": [{"text": "Tuesday"}, {"text": "Thursday"}],
        **overrides,
    }


def _option_id(body: dict, text: str) -> int:
    return next(o["id"] for o in body["poll"]["options"] if o["text"] == text)


async def test_the_author_asks_the_question_and_rewrites_it_within_its_locks(
    client: AsyncClient, acting_user, session
):
    """A notice and its question are one submission, and asking is an edit of
    the notice. A question takes two distinct choices and an open deadline.
    Once answered, the choices and their order are fixed and a setting can be
    turned on but never off, while the wording stays editable and the lock is
    reported even when the numbers are hidden. The author's own notice is
    never unread and never counted. A copy is a draft whose lapsed poll opens
    when it is posted."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    await _posts_enabled(session, a.initiative)
    b = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )

    created = await client.post(
        a.g("/posts/"),
        headers=a.headers,
        json={
            "name": "Session night",
            "initiative_id": a.initiative.id,
            "body": lexical_body("Pick one."),
            "poll": _poll_payload(),
        },
    )
    assert created.status_code == 201, created.text
    poll = created.json()["poll"]
    assert poll["question"] == "Which night works?"
    assert [option["text"] for option in poll["options"]] == ["Tuesday", "Thursday"]
    assert [option["position"] for option in poll["options"]] == [0, 1]
    assert poll["total_voters"] == 0
    assert poll["has_voted"] is False
    assert poll["is_closed"] is False

    mine = await create_post(session, a.initiative, a.user, name="Mine")
    theirs = await create_post(session, a.initiative, b.user, name="Theirs")
    unread = await client.get(
        a.g("/posts/"),
        headers=a.headers,
        params={"initiative_id": a.initiative.id, "unread": True},
    )
    assert unread.status_code == 200, unread.text
    ids = [item["id"] for item in unread.json()["items"]]
    assert theirs.id in ids
    assert mine.id not in ids
    # The receipt on your own notice is refused, and it reads as read.
    marked = await client.post(
        a.g("/posts/read"), headers=a.headers, json={"post_ids": [mine.id]}
    )
    assert marked.status_code == 200, marked.text
    assert marked.json()["marked"] == 0
    read = await client.get(a.g(f"/posts/{mine.id}"), headers=a.headers)
    assert read.status_code == 200, read.text
    assert read.json()["poll"] is None
    assert read.json()["is_read"] is True
    assert read.json()["read_count"] == 0
    roster = await client.get(a.g(f"/posts/{mine.id}/reads"), headers=a.headers)
    assert roster.json()["read"] == []

    poll_url = a.g(f"/posts/{mine.id}/poll")
    past = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    for payload, detail in (
        (_poll_payload(options=[{"text": "Tuesday"}]), None),
        (_poll_payload(closes_at=past), "POST_POLL_CLOSES_IN_PAST"),
        (
            _poll_payload(options=[{"text": "Tuesday"}, {"text": " tuesday "}]),
            "POST_POLL_DUPLICATE_CHOICE",
        ),
    ):
        response = await client.put(poll_url, headers=a.headers, json=payload)
        assert response.status_code == 422, (payload, response.text)
        if detail is not None:
            assert response.json()["detail"] == detail
    not_theirs = await client.put(poll_url, headers=b.headers, json=_poll_payload())
    assert not_theirs.status_code == 403

    asked = await create_post(session, a.initiative, a.user, name="Asked")
    await create_post_poll(session, asked)
    asked_url = a.g(f"/posts/{asked.id}")
    seen = (await client.get(asked_url, headers=a.headers)).json()["poll"]
    assert seen["is_locked"] is False
    read = await client.get(asked_url, headers=b.headers)
    tuesday = _option_id(read.json(), "Tuesday")
    voted = await client.put(
        f"{asked_url}/poll/vote", headers=b.headers, json={"option_ids": [tuesday]}
    )
    assert voted.status_code == 200, voted.text
    # A ballot cast for one choice must not become a ballot for another, and
    # the order is what the voter saw.
    for options in (
        [{"text": "Tuesday"}, {"text": "Friday"}],
        [{"text": "Thursday"}, {"text": "Tuesday"}],
    ):
        changed = await client.put(
            f"{asked_url}/poll", headers=a.headers, json=_poll_payload(options=options)
        )
        assert changed.status_code == 409, options
        assert changed.json()["detail"] == "POST_POLL_HAS_VOTES"
    reworded = await client.put(
        f"{asked_url}/poll",
        headers=a.headers,
        json=_poll_payload(question="Which evening suits?"),
    )
    assert reworded.status_code == 200, reworded.text
    body = reworded.json()["poll"]
    assert body["question"] == "Which evening suits?"
    # A rewrite that keeps the choices keeps the option rows and their ballots.
    assert body["total_voters"] == 1
    assert [option["id"] for option in body["options"]] == [
        tuesday,
        _option_id(read.json(), "Thursday"),
    ]
    assert next(o for o in body["options"] if o["id"] == tuesday)["vote_count"] == 1

    for setting, detail in (
        ("is_anonymous", "POST_POLL_ANONYMITY_LOCKED"),
        ("allows_multiple", "POST_POLL_MULTIPLE_LOCKED"),
    ):
        post = await create_post(session, a.initiative, a.user, name=setting)
        locked = await create_post_poll(session, post, **{setting: True})
        option_ids = [option.id for option in locked.options]
        voted = await client.put(
            a.g(f"/posts/{post.id}/poll/vote"),
            headers=a.headers,
            json={
                "option_ids": option_ids
                if setting == "allows_multiple"
                else option_ids[:1]
            },
        )
        assert voted.status_code == 200, voted.text
        turned_off = await client.put(
            a.g(f"/posts/{post.id}/poll"),
            headers=a.headers,
            json=_poll_payload(**{setting: False}),
        )
        assert turned_off.status_code == 409, setting
        assert turned_off.json()["detail"] == detail
        kept = await client.put(
            a.g(f"/posts/{post.id}/poll"),
            headers=a.headers,
            json=_poll_payload(**{setting: True}),
        )
        assert kept.status_code == 200, kept.text

    # The lock is its own field, so it is reported while the numbers are not.
    hidden = await create_post(session, a.initiative, a.user, name="Hidden")
    hidden_poll = await create_post_poll(session, hidden, hide_results=True)
    await client.put(
        a.g(f"/posts/{hidden.id}/poll/vote"),
        headers=b.headers,
        json={"option_ids": [hidden_poll.options[0].id]},
    )
    seen = (await client.get(a.g(f"/posts/{hidden.id}"), headers=a.headers)).json()[
        "poll"
    ]
    assert seen["results_visible"] is False
    assert seen["total_voters"] is None
    assert seen["has_voted"] is False
    assert seen["is_locked"] is True

    dropped = await create_post(session, a.initiative, a.user, name="Dropped")
    await create_post_poll(session, dropped)
    removed = await client.delete(a.g(f"/posts/{dropped.id}/poll"), headers=a.headers)
    assert removed.status_code == 200, removed.text
    assert removed.json()["poll"] is None
    assert removed.json()["id"] == dropped.id
    remaining = (
        await session.exec(select(PostPoll).where(PostPoll.post_id == dropped.id))
    ).all()
    assert remaining == []
    again = await client.delete(a.g(f"/posts/{dropped.id}/poll"), headers=a.headers)
    assert again.status_code == 404
    assert again.json()["detail"] == "POST_POLL_NOT_FOUND"

    pinned = await create_post(
        session, a.initiative, a.user, name="Pinned", pinned_at=datetime.now(UTC)
    )
    await create_post_poll(session, pinned)
    read = await client.get(a.g(f"/posts/{pinned.id}"), headers=a.headers)
    voted = await client.put(
        a.g(f"/posts/{pinned.id}/poll/vote"),
        headers=a.headers,
        json={"option_ids": [_option_id(read.json(), "Tuesday")]},
    )
    assert voted.status_code == 200, voted.text
    lapsed = (
        await session.exec(select(PostPoll).where(PostPoll.post_id == pinned.id))
    ).one()
    lapsed.closes_at = datetime.now(UTC) - timedelta(days=1)
    session.add(lapsed)
    await session.commit()
    duplicated = await client.post(
        a.g(f"/posts/{pinned.id}/duplicate"), headers=a.headers
    )
    assert duplicated.status_code == 201, duplicated.text
    copy = duplicated.json()
    assert (copy["published_at"], copy["pinned_at"]) == (None, None)
    options = copy["poll"]["options"]
    assert [o["text"] for o in options] == ["Tuesday", "Thursday"]
    assert not any(o["voted_by_me"] for o in options)
    # The deadline is copied as written, and posting the draft after it has
    # passed opens the poll.
    assert datetime.fromisoformat(copy["poll"]["closes_at"]) == lapsed.closes_at
    posted = await client.patch(
        a.g(f"/posts/{copy['id']}"), headers=a.headers, json={"scheduled_for": None}
    )
    assert posted.status_code == 200, posted.text
    assert posted.json()["published_at"] is not None
    assert posted.json()["poll"]["closes_at"] is None


async def test_a_reader_answers_an_open_published_poll_once(
    client: AsyncClient, acting_user, session
):
    """Answering is a read-level gesture and the answer is the post as this
    reader sees it. Answering again replaces the first answer; a single-choice
    poll takes one, a multiple-choice poll counts a voter once, and a ballot
    names only this poll's choices. A member outside the initiative, a closed
    poll and a draft take no answers; retracting is idempotent; and the board
    carries each poll."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    await _posts_enabled(session, a.initiative)
    b = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    outsider = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    post = await create_post(session, a.initiative, a.user)
    poll = await create_post_poll(session, post)
    other = await create_post(session, a.initiative, a.user, name="Another notice")
    elsewhere = await create_post_poll(session, other)
    vote = a.g(f"/posts/{post.id}/poll/vote")

    read = await client.get(a.g(f"/posts/{post.id}"), headers=b.headers)
    tuesday = _option_id(read.json(), "Tuesday")
    thursday = _option_id(read.json(), "Thursday")
    await client.post(
        a.g("/posts/read"), headers=b.headers, json={"post_ids": [post.id]}
    )
    answered = await client.put(
        vote, headers=b.headers, json={"option_ids": [thursday]}
    )
    assert answered.status_code == 200, answered.text
    assert answered.json()["is_read"] is True
    body = answered.json()["poll"]
    assert body["has_voted"] is True
    assert body["total_voters"] == 1
    counts = {option["text"]: option["vote_count"] for option in body["options"]}
    assert counts == {"Tuesday": 0, "Thursday": 1}
    assert [o["voted_by_me"] for o in body["options"] if o["id"] == thursday] == [True]

    changed = await client.put(vote, headers=b.headers, json={"option_ids": [tuesday]})
    assert changed.status_code == 200, changed.text
    body = changed.json()["poll"]
    assert body["total_voters"] == 1
    counts = {option["text"]: option["vote_count"] for option in body["options"]}
    assert counts == {"Tuesday": 1, "Thursday": 0}

    for option_ids, detail in (
        ([option.id for option in poll.options], "POST_POLL_SINGLE_CHOICE"),
        ([elsewhere.options[0].id], "POST_POLL_OPTION_UNKNOWN"),
    ):
        response = await client.put(
            vote, headers=a.headers, json={"option_ids": option_ids}
        )
        assert response.status_code == 422, detail
        assert response.json()["detail"] == detail
    unreachable = await client.put(
        vote, headers=outsider.headers, json={"option_ids": [tuesday]}
    )
    assert unreachable.status_code == 404

    retracted = await client.delete(vote, headers=b.headers)
    assert retracted.status_code == 200, retracted.text
    assert retracted.json()["poll"]["has_voted"] is False
    assert retracted.json()["poll"]["total_voters"] == 0
    again = await client.delete(vote, headers=b.headers)
    assert again.status_code == 200, again.text

    multi = await create_post(session, a.initiative, a.user, name="Multi")
    multi_poll = await create_post_poll(session, multi, allows_multiple=True)
    both = await client.put(
        a.g(f"/posts/{multi.id}/poll/vote"),
        headers=a.headers,
        json={"option_ids": [option.id for option in multi_poll.options]},
    )
    assert both.status_code == 200, both.text
    assert both.json()["poll"]["total_voters"] == 1
    assert [o["vote_count"] for o in both.json()["poll"]["options"]] == [1, 1]
    board = await client.get(
        a.g("/posts/"), headers=a.headers, params={"initiative_id": a.initiative.id}
    )
    assert board.status_code == 200, board.text
    row = next(item for item in board.json()["items"] if item["id"] == multi.id)
    assert row["poll"]["total_voters"] == 1
    assert row["poll"]["has_voted"] is True

    closed = await create_post(session, a.initiative, a.user, name="Closed")
    closed_poll = await create_post_poll(
        session, closed, closes_at=datetime.now(UTC) - timedelta(minutes=1)
    )
    draft = await create_post(
        session,
        a.initiative,
        a.user,
        published_at=None,
        scheduled_for=datetime.now(UTC) + timedelta(days=1),
    )
    draft_poll = await create_post_poll(session, draft)
    for target, target_poll, detail in (
        (closed, closed_poll, "POST_POLL_CLOSED"),
        (draft, draft_poll, "POST_POLL_NOT_PUBLISHED"),
    ):
        response = await client.put(
            a.g(f"/posts/{target.id}/poll/vote"),
            headers=a.headers,
            json={"option_ids": [target_poll.options[0].id]},
        )
        assert response.status_code == 409, detail
        assert response.json()["detail"] == detail


async def test_results_and_names_are_shown_only_when_nothing_is_left_to_steer(
    client: AsyncClient, acting_user, session, role_session
):
    """Hidden results wait for this reader's answer or the poll's close, and
    the roster waits with them; an anonymous poll shows counts but no roster.
    The roster names who chose what, with the author among those still to
    answer. Another member and the community's admin read somebody's ballot
    and receipt but cannot write or remove one in their name."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    await _posts_enabled(session, a.initiative)
    b, c = [
        await acting_user(
            guild_role=CommunityRole.member,
            guild=a.guild,
            initiative=a.initiative,
            initiative_role="member",
        )
        for _ in range(2)
    ]

    hidden = await create_post(session, a.initiative, a.user, name="Hidden")
    hidden_poll = await create_post_poll(session, hidden, hide_results=True)
    before = await client.get(a.g(f"/posts/{hidden.id}"), headers=a.headers)
    withheld = before.json()["poll"]
    assert withheld["results_visible"] is False
    assert withheld["total_voters"] is None
    assert all(option["vote_count"] is None for option in withheld["options"])
    no_roster = await client.get(
        a.g(f"/posts/{hidden.id}/poll/voters"), headers=a.headers
    )
    assert no_roster.status_code == 403
    assert no_roster.json()["detail"] == "POST_POLL_RESULTS_HIDDEN"
    after = await client.put(
        a.g(f"/posts/{hidden.id}/poll/vote"),
        headers=a.headers,
        json={"option_ids": [hidden_poll.options[0].id]},
    )
    shown = after.json()["poll"]
    assert shown["results_visible"] is True
    assert shown["total_voters"] == 1

    closed = await create_post(session, a.initiative, a.user, name="Closed")
    await create_post_poll(
        session,
        closed,
        hide_results=True,
        closes_at=datetime.now(UTC) - timedelta(minutes=1),
    )
    opened = (await client.get(a.g(f"/posts/{closed.id}"), headers=a.headers)).json()[
        "poll"
    ]
    assert opened["is_closed"] is True
    assert opened["results_visible"] is True
    assert opened["total_voters"] == 0

    anonymous = await create_post(session, a.initiative, a.user, name="Anonymous")
    anonymous_poll = await create_post_poll(session, anonymous, is_anonymous=True)
    await client.put(
        a.g(f"/posts/{anonymous.id}/poll/vote"),
        headers=a.headers,
        json={"option_ids": [anonymous_poll.options[0].id]},
    )
    unnamed = await client.get(
        a.g(f"/posts/{anonymous.id}/poll/voters"), headers=a.headers
    )
    assert unnamed.status_code == 403
    assert unnamed.json()["detail"] == "POST_POLL_IS_ANONYMOUS"
    counted = await client.get(a.g(f"/posts/{anonymous.id}"), headers=a.headers)
    assert counted.json()["poll"]["total_voters"] == 1

    post = await create_post(session, a.initiative, a.user)
    poll = await create_post_poll(session, post)
    await client.post(
        a.g("/posts/read"), headers=b.headers, json={"post_ids": [post.id]}
    )
    voted = await client.put(
        a.g(f"/posts/{post.id}/poll/vote"),
        headers=b.headers,
        json={"option_ids": [poll.options[0].id]},
    )
    assert voted.status_code == 200, voted.text
    roster = await client.get(a.g(f"/posts/{post.id}/poll/voters"), headers=a.headers)
    assert roster.status_code == 200, roster.text
    body = roster.json()
    chose = {
        entry["option_id"]: [voter["id"] for voter in entry["voters"]]
        for entry in body["options"]
    }
    assert chose[poll.options[0].id] == [b.user.id]
    assert chose[poll.options[1].id] == []
    assert sorted(voter["id"] for voter in body["not_voted"]) == sorted(
        [a.user.id, c.user.id]
    )

    for reader in (c, a):
        asking = await role_session("app_user")
        await route_as(asking, user_id=reader.user.id, guild_id=a.guild.id)
        voters = (
            await asking.exec(
                select(PostPollVote.user_id).where(PostPollVote.poll_id == poll.id)
            )
        ).all()
        assert voters == [b.user.id]
        receipts = (
            await asking.exec(
                select(PostRead.user_id).where(PostRead.post_id == post.id)
            )
        ).all()
        assert receipts == [b.user.id]
        for model in (PostPollVote, PostRead):
            gone = await asking.exec(delete(model).where(model.user_id == b.user.id))
            assert gone.rowcount == 0, model
        asking.add(
            PostPollVote(
                poll_id=poll.id, option_id=poll.options[1].id, user_id=b.user.id
            )
        )
        with pytest.raises(DBAPIError, match="row-level security"):
            await asking.flush()
