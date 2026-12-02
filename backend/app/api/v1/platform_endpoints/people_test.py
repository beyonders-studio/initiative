"""Integration tests for /api/v1/me/people."""

from __future__ import annotations

import pytest
from httpx2 import AsyncClient
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.platform.guild import Guild
from app.models.platform.user import User, UserStatus
from app.models.platform.user_dm_settings import DmPolicy
from app.testing.factories import (
    create_guild,
    create_guild_membership,
    create_user,
)

SECTIONS = "/api/v1/me/people"


@pytest.fixture(autouse=True)
async def community_by_default(session: AsyncSession):
    """Run these against a deployment whose operator default is ``community``.

    A roster names the people the reader could actually reach out to, so on the
    shipped default — ``private`` — every one of these sections is empty and
    the paging, search and naming below have nothing to describe. Setting the
    operator's default here is what gives them members to be about; the default
    itself, and the empty page it makes, are
    ``services/platform/people_reachable_test.py``.

    Set before any account is made: the default is copied into the account when
    it is created, and moving it afterwards moves nobody.
    """
    from app.services.platform import rules

    await rules.put(session, "default_dm_policy", DmPolicy.community)
    await session.commit()


def _section(payload: dict, guild_id: int) -> dict:
    """The section for one guild, or fail the test saying it is missing."""
    for section in payload["sections"]:
        if section["community_id"] == guild_id:
            return section
    raise AssertionError(
        f"no section for guild {guild_id}; got "
        f"{[s['guild_id'] for s in payload['sections']]}"
    )


async def _join(
    session: AsyncSession, guild: Guild, user: User | None = None, **overrides
) -> User:
    """Put somebody in ``guild`` — a fresh account unless one is given."""
    if user is None:
        user = await create_user(session, **overrides)
    await create_guild_membership(session, user=user, guild=guild)
    return user


async def _rail(session: AsyncSession, user: User, *guilds: Guild) -> None:
    """Put ``user`` in each guild, in the rail order given."""
    for position, guild in enumerate(guilds):
        await create_guild_membership(
            session, user=user, guild=guild, position=position
        )


async def test_sections_follow_the_rail_and_name_what_each_person_shares(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Sections come back in ``GuildMembership.position``, not guild id, and
    only for a community the caller shares with somebody: somebody else's is
    not the caller's to read, and being alone somewhere is no roster rather
    than an empty one. The caller is not on their own roster, and a row draws
    somebody the way every other surface does. The shared-guild set is what
    the two of them share, so it is the same on each appearance and names
    nowhere else the subject is. ``community_ids`` narrows to one section, and
    a suspended account leaves the roster, count and all."""
    a = await acting_user()
    first = await create_guild(session)
    second = await create_guild(session)
    third = await create_guild(session)
    alone = await create_guild(session)
    elsewhere = await create_guild(session)
    # Deliberately not id order: the rail is what decides.
    await _rail(session, a.user, second, third, first, alone)
    other = await create_user(
        session, profile_decorations={"frame": "core.gold", "trophies": []}
    )
    for guild in (first, second, third, elsewhere):
        await _join(session, guild, other)
    rail = [second.id, third.id, first.id]

    response = await client.get(SECTIONS, headers=a.headers)
    assert response.status_code == 200
    payload = response.json()
    assert [s["community_id"] for s in payload["sections"]] == rail
    for guild_id in rail:
        (item,) = _section(payload, guild_id)["items"]
        assert item["id"] == other.id
        assert item["profile_decorations"]["frame"] == "core.gold"
        # Every appearance names the full set, in rail order; the chip is what
        # drops the section's own guild.
        assert item["shared_community_ids"] == rail

    narrowed = await client.get(
        f"{SECTIONS}?community_ids={third.id}", headers=a.headers
    )
    assert [s["community_id"] for s in narrowed.json()["sections"]] == [third.id]

    other.status = UserStatus.suspended
    session.add(other)
    await session.commit()

    response = await client.get(SECTIONS, headers=a.headers)
    section = _section(response.json(), first.id)
    assert section["items"] == []
    assert section["total_count"] == 0


async def test_each_section_pages_names_and_searches_on_its_own(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Paging is per section — a flat offset across a merged list would not
    mean anything for a grouped response — and the shared-guild set is read
    from memberships, not from the rows on the page, so it is the same on
    every page. Each guild names someone by the display name set there, and
    is searched by it only there. Search is server-side, so it reaches a
    person past the first page."""
    a = await acting_user()
    big = await create_guild(session)
    small = await create_guild(session)
    await _rail(session, a.user, big, small)
    for index in range(4):
        await _join(session, big, username=f"aaa{index}")
    # Last alphabetically in the big guild, so only on a later page there.
    other = await create_user(session, username="zzzneedle")
    await _join(session, big, other)
    await create_guild_membership(
        session, user=other, guild=small, display_name="Ada Lovelace"
    )
    shared = [big.id, small.id]

    page_one = (
        await client.get(f"{SECTIONS}?page=1&page_size=2", headers=a.headers)
    ).json()
    section = _section(page_one, big.id)
    assert len(section["items"]) == 2
    assert section["total_count"] == 5
    assert section["has_next"] is True
    assert other.id not in [i["id"] for i in section["items"]]
    (named,) = _section(page_one, small.id)["items"]
    assert named["shared_community_ids"] == shared
    assert named["display_name"] == "Ada Lovelace"

    page_three = (
        await client.get(f"{SECTIONS}?page=3&page_size=2", headers=a.headers)
    ).json()
    section = _section(page_three, big.id)
    assert [i["id"] for i in section["items"]] == [other.id]
    assert section["has_next"] is False
    assert section["items"][0]["shared_community_ids"] == shared
    assert section["items"][0]["display_name"] is None

    searched = await client.get(
        f"{SECTIONS}?search=zzzneedle&page=1&page_size=2", headers=a.headers
    )
    assert [i["id"] for i in _section(searched.json(), big.id)["items"]] == [other.id]

    by_name = await client.get(f"{SECTIONS}?search=Lovelace", headers=a.headers)
    assert [s["community_id"] for s in by_name.json()["sections"]] == [small.id]
