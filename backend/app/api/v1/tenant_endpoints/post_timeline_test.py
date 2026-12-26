"""Jumping a board to a date.

Two halves that have to agree: the rail, which says which months have notices
and where to land in each, and the anchored feed, which starts there and reads
backwards. They are scoped by one helper for exactly that reason — a rail
offering a month the feed then shows as empty is worse than no rail.
"""

import json
from datetime import UTC, datetime, timedelta

from httpx2 import AsyncClient
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.tools import Tool
from app.models.platform.guild import CommunityRole
from app.models.tenant.metadata import MetadataType
from app.testing import (
    assign_tag,
    create_post,
    create_tag,
    switch_tools,
)

_JANUARY = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
_FEBRUARY = datetime(2026, 2, 10, 12, 0, tzinfo=UTC)
_MARCH = datetime(2026, 3, 5, 12, 0, tzinfo=UTC)


async def _posts_enabled(session: AsyncSession, initiative) -> None:
    await switch_tools(session, initiative, {Tool.post: True})


async def test_the_rail_and_the_anchored_feed_agree(
    client: AsyncClient, acting_user, session
):
    """The rail lists the months holding notices, newest first, and lands on a
    month's first notice; the anchored feed is inclusive, keeps the other
    filters and steps the pinned band aside. A lifted pin still counts in its
    own month, a zone the server does not know falls back to UTC, and the rail
    narrows with the unread, tag, property and archive filters and shows only
    months the reader can open."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    reader = await acting_user(
        guild_role=CommunityRole.member, guild=a.guild, initiative=a.initiative
    )
    await _posts_enabled(session, a.initiative)
    made = {}
    for label, when in (("jan", _JANUARY), ("feb", _FEBRUARY), ("mar", _MARCH)):
        made[label] = await create_post(
            session, a.initiative, a.user, name=label, published_at=when
        )
    scope = {"initiative_id": a.initiative.id}

    async def periods(actor=a, **params) -> list[str]:
        response = await client.get(
            a.g("/posts/timeline"), headers=actor.headers, params={**scope, **params}
        )
        assert response.status_code == 200, response.text
        return [b["period"] for b in response.json()["buckets"]]

    rail = await client.get(a.g("/posts/timeline"), headers=a.headers, params=scope)
    assert rail.status_code == 200, rail.text
    buckets = rail.json()["buckets"]
    assert [b["period"] for b in buckets] == ["2026-03", "2026-02", "2026-01"]
    assert [b["count"] for b in buckets] == [1, 1, 1]

    zones = [
        await client.get(
            a.g("/posts/timeline"), headers=a.headers, params={**scope, "tz": tz}
        )
        for tz in ("Not/AZone", "UTC")
    ]
    assert [r.status_code for r in zones] == [200, 200]
    assert zones[0].json() == zones[1].json()

    # The rail's anchor is the newest instant in the month, so the feed read
    # "at or before this" starts with that month.
    february = next(b for b in buckets if b["period"] == "2026-02")
    feed = await client.get(
        a.g("/posts"), headers=a.headers, params={**scope, "until": february["anchor"]}
    )
    assert feed.status_code == 200, feed.text
    assert [item["name"] for item in feed.json()["items"]] == ["feb", "jan"]
    inclusive = await client.get(
        a.g("/posts"),
        headers=a.headers,
        params={**scope, "until": _FEBRUARY.isoformat()},
    )
    assert next(p["name"] for p in inclusive.json()["items"]) == "feb"
    searched = await client.get(
        a.g("/posts"),
        headers=a.headers,
        params={**scope, "until": _MARCH.isoformat(), "search": "feb"},
    )
    assert [p["name"] for p in searched.json()["items"]] == ["feb"]

    pinned = await client.put(
        a.g(f"/posts/{made['jan'].id}/pin"), headers=a.headers, json={"pinned": True}
    )
    assert pinned.status_code == 200, pinned.text
    unanchored = await client.get(a.g("/posts"), headers=a.headers, params=scope)
    assert next(p["name"] for p in unanchored.json()["items"]) == "jan"
    anchored = await client.get(
        a.g("/posts"),
        headers=a.headers,
        params={**scope, "until": _FEBRUARY.isoformat()},
    )
    assert [p["name"] for p in anchored.json()["items"]] == ["feb", "jan"]
    lifted = await client.get(a.g("/posts/timeline"), headers=a.headers, params=scope)
    assert {b["period"]: b["count"] for b in lifted.json()["buckets"]} == {
        "2026-03": 1,
        "2026-02": 1,
        "2026-01": 1,
    }

    await client.post(
        a.g("/posts/read"),
        headers=reader.headers,
        json={"post_ids": [made["mar"].id]},
    )
    assert await periods(reader, unread=True) == ["2026-02", "2026-01"]
    tag = await create_tag(session, a.guild, name="raid")
    await assign_tag(session, made["feb"], tag, commit=True)
    assert await periods(tag_ids=[tag.id]) == ["2026-02"]
    stage = await create_tag(
        session, a.guild, initiative=a.initiative, name="Stage", type=MetadataType.text
    )
    await assign_tag(session, made["jan"], stage, commit=True, value_text="live")
    live = {"tag_id": stage.id, "value": "live"}
    filters = [{"field": "tag_values", "op": "eq", "value": live}]
    assert await periods(conditions=json.dumps(filters)) == ["2026-01"]

    made["jan"].archived_at = datetime.now(UTC)
    session.add(made["jan"])
    await session.commit()
    assert await periods() == ["2026-03", "2026-02"]
    assert await periods(archived=True) == ["2026-01"]

    # A month whose only notice is a draft is not a stop on somebody else's
    # rail.
    await create_post(
        session,
        a.initiative,
        a.user,
        name="Draft",
        published_at=None,
        scheduled_for=datetime.now(UTC) + timedelta(days=40),
    )
    others = await periods(reader)
    assert others == ["2026-03", "2026-02"]
    assert len(await periods()) == len(others) + 1


async def test_a_months_count_is_its_notices_in_the_readers_zone(
    client: AsyncClient, acting_user, session
):
    """A month counts every notice in it, and the month boundary is cut in the
    reader's zone: 23:00 UTC on the 31st is the 1st in Auckland."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    await _posts_enabled(session, a.initiative)
    for day in (2, 9, 16):
        await create_post(
            session,
            a.initiative,
            a.user,
            name=f"March {day}",
            published_at=datetime(2026, 3, day, 12, 0, tzinfo=UTC),
        )
    await create_post(
        session,
        a.initiative,
        a.user,
        name="Late",
        published_at=datetime(2026, 1, 31, 23, 0, tzinfo=UTC),
    )

    utc = await client.get(
        a.g("/posts/timeline"),
        headers=a.headers,
        params={"initiative_id": a.initiative.id},
    )
    auckland = await client.get(
        a.g("/posts/timeline"),
        headers=a.headers,
        params={"initiative_id": a.initiative.id, "tz": "Pacific/Auckland"},
    )

    assert [(b["period"], b["count"]) for b in utc.json()["buckets"]] == [
        ("2026-03", 3),
        ("2026-01", 1),
    ]
    assert [b["period"] for b in auckland.json()["buckets"]] == ["2026-03", "2026-02"]
