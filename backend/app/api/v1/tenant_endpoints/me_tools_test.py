"""Integration tests for the cross-guild tool lists behind the My Tools page.

``GET /api/v1/me/{tool}`` is one route mounted per tool out of
``MY_TOOL_LISTS``, so the proofs that hold for every tool walk the ``Tool``
enum rather than being written per tool, together with
``GET /api/v1/me/tools/counts``, which decides the page's tabs. What belongs to
one tool (a guild calendar, a project's grants) keeps its own case below.
"""

from datetime import UTC, datetime

from httpx2 import AsyncClient
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.v1.tenant_endpoints.tool_lists import TOOL_LISTS
from app.core.tools import Tool
from app.models.platform.guild import CommunityRole
from app.testing import (
    Actor,
    create_calendar,
    create_guild,
    create_guild_calendar,
    create_guild_membership,
    create_initiative,
    create_initiative_member,
    create_project,
    create_tool_entity,
    create_user,
    get_auth_headers,
    strip_non_owner_grants,
)


def _path(tool: Tool) -> str:
    """The cross-guild list route for a tool."""
    return f"/api/v1/me/{tool.route_segment}"


def _keyed(response) -> set[tuple[int, int]]:
    """Items keyed by (guild, id): per-schema ids collide across communities,
    which is what callers of a merged list must key by too."""
    return {(item["community_id"], item["id"]) for item in response.json()["items"]}


async def _enable_tools(client, actor):
    """Turn on every tool for the actor's initiative."""
    response = await client.patch(
        actor.g(f"/initiatives/{actor.initiative.id}"),
        headers=actor.headers,
        json={"tools": {tool.value: True for tool in Tool}},
    )
    assert response.status_code == 200, response.text


async def _create(client, actor, tool: Tool, name: str) -> dict:
    """Make one of ``tool`` in the actor's initiative, through its own route.

    Every tool is created the same way — a name and the initiative that holds
    it — so the route is derived from the enum rather than listed per tool.
    """
    response = await client.post(
        actor.g(f"/{tool.route_segment}/"),
        headers=actor.headers,
        json={"name": name, "initiative_id": actor.initiative.id},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _second_guild(client, session: AsyncSession, actor: Actor) -> Actor:
    """The actor's user in a second guild of their own, every tool switched on.

    The same user and auth, bound to the new guild so ``.g()`` addresses it."""
    guild = await create_guild(session, creator=actor.user, name="Second Guild")
    await create_guild_membership(
        session, user=actor.user, guild=guild, role=CommunityRole.admin
    )
    initiative = await create_initiative(session, guild, actor.user, name="Initiative")
    second = Actor(
        user=actor.user, headers=actor.headers, guild=guild, initiative=initiative
    )
    await _enable_tools(client, second)
    return second


# ---------------------------------------------------------------------------
# What every tool's list does
# ---------------------------------------------------------------------------


async def test_every_tools_list_merges_guilds_and_narrows_as_asked(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """For each tool, in one caller's two communities and beside a stranger's:

    - pages cut from the merge continue one another across guilds, every row
      once, in order (each guild orders and limits its own rows);
    - inside each community the list is the tool's own list asked for its live
      view: the same rows, serialized the same way, and the tab counts the same
      totals. What the live view leaves out (the archive, templates, a tool
      switched off, what was never shared) is the guild list's to say;
    - "created by me" keeps only what the caller wrote, and the tab counts
      follow that view;
    - unfiltered the list spans every community the caller belongs to and no
      others, and ``community_ids`` narrows it to the ones named;
    - the filter box reads the same index the search page does.

    The tab counts answer for every tool, with a zero where the caller has
    none, so "none" is distinguishable from "not asked".
    """
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    await _enable_tools(client, a)
    b = await _second_guild(client, session, a)
    stranger = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    await _enable_tools(client, stranger)
    other = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )

    empty = await client.get("/api/v1/me/tools/counts", headers=a.headers)
    assert empty.status_code == 200
    # Derived from the enum rather than listed: every tool has a tab on this
    # page, so a new one belongs here the day it exists.
    assert empty.json()["counts"] == {tool.value: 0 for tool in Tool}

    for tool in Tool:
        for actor, name in [
            (a, "Delta"),
            (b, "bravo"),
            (a, "alpha"),
            (b, "Charlie"),
            (a, "Echo"),
        ]:
            await _create(client, actor, tool, name)
        pages = []
        for page in (1, 2, 3):
            response = await client.get(
                f"{_path(tool)}?sort_by=name&page={page}&page_size=2",
                headers=a.headers,
            )
            assert response.status_code == 200, (tool, response.text)
            pages.append(response.json())
        assert [page["total_count"] for page in pages] == [5, 5, 5], tool
        assert [page["has_next"] for page in pages] == [True, True, False], tool
        assert pages[1]["has_prev"] is True, tool
        walked = [item for page in pages for item in page["items"]]
        assert [item["name"] for item in walked] == [
            "alpha",
            "bravo",
            "Charlie",
            "Delta",
            "Echo",
        ], tool
        assert [item["community_id"] for item in walked] == [
            a.guild.id,
            b.guild.id,
            b.guild.id,
            a.guild.id,
            a.guild.id,
        ], tool

        for actor in (a, b):
            await create_tool_entity(
                session, tool, actor.initiative, a.user, name="Live"
            )
            await create_tool_entity(
                session,
                tool,
                actor.initiative,
                a.user,
                name="Archived",
                archived_at=datetime.now(UTC),
            )
            if "templates" in TOOL_LISTS[tool].views:
                await create_tool_entity(
                    session,
                    tool,
                    actor.initiative,
                    a.user,
                    name="Kit",
                    is_template=True,
                )
        in_guilds: dict[tuple[int, int], dict] = {}
        for actor in (a, b):
            response = await client.get(
                actor.g(f"/{tool.route_segment}/"),
                headers=a.headers,
                params={**TOOL_LISTS[tool].views["active"], "page_size": 50},
            )
            assert response.status_code == 200, (tool, response.text)
            for item in response.json()["items"]:
                in_guilds[(item["community_id"], item["id"])] = item
        mine = await client.get(
            _path(tool), headers=a.headers, params={"page_size": 50}
        )
        assert mine.status_code == 200, (tool, mine.text)
        assert {(i["community_id"], i["id"]): i for i in mine.json()["items"]} == (
            in_guilds
        ), tool
        # The five above and the two live rows.
        assert mine.json()["total_count"] == len(in_guilds) == 7, tool
        counts = await client.get("/api/v1/me/tools/counts", headers=a.headers)
        assert counts.json()["counts"][tool.value] == len(in_guilds), tool

        admins = await _create(client, a, tool, "Admin's")
        everything = await client.get(_path(tool), headers=other.headers)
        assert everything.status_code == 200, tool
        assert admins["id"] in {item["id"] for item in everything.json()["items"]}
        by_me = await client.get(
            f"{_path(tool)}?created_by_me=true", headers=other.headers
        )
        assert by_me.status_code == 200, tool
        assert admins["id"] not in {item["id"] for item in by_me.json()["items"]}
        for created_by_me, want in (
            (False, everything.json()["total_count"]),
            (True, 0),
        ):
            theirs = await client.get(
                "/api/v1/me/tools/counts",
                headers=other.headers,
                params={"created_by_me": created_by_me},
            )
            assert theirs.status_code == 200
            assert theirs.json()["counts"][tool.value] == want, (tool, created_by_me)

        row1 = await _create(client, a, tool, "In Guild 1")
        row2 = await _create(client, b, tool, "In Guild 2")
        not_yours = await _create(client, stranger, tool, "Not Yours")
        both = await client.get(_path(tool), headers=a.headers)
        assert both.status_code == 200, tool
        assert (a.guild.id, row1["id"]) in _keyed(both), tool
        assert (b.guild.id, row2["id"]) in _keyed(both), tool
        assert (stranger.guild.id, not_yours["id"]) not in _keyed(both), tool
        narrowed = await client.get(
            f"{_path(tool)}?community_ids={a.guild.id}", headers=a.headers
        )
        assert narrowed.status_code == 200, tool
        assert (a.guild.id, row1["id"]) in _keyed(narrowed), tool
        assert (b.guild.id, row2["id"]) not in _keyed(narrowed), tool

        alpha = await _create(client, a, tool, "Alpha Notes")
        beta = await _create(client, a, tool, "Beta Summary")
        searched = await client.get(f"{_path(tool)}?search=alpha", headers=a.headers)
        assert searched.status_code == 200, tool
        found = {item["id"] for item in searched.json()["items"]}
        assert alpha["id"] in found, tool
        assert beta["id"] not in found, tool


# ---------------------------------------------------------------------------
# What belongs to one tool
# ---------------------------------------------------------------------------


async def test_my_projects_follows_grants_not_guild_admin_standing(
    client: AsyncClient, session: AsyncSession
):
    """A guild admin's My Projects is what has been shared with them.

    Their authority still reaches every project in the community — asking for
    the initiative by name still answers with all of it, which keeps this a
    change to navigation rather than to authority. A list that spans
    initiatives answers a different question: what reaches the reader.
    """
    owner = await create_user(session, email="owner@example.com")
    admin = await create_user(session, email="otheradmin@example.com")

    guild = await create_guild(session, creator=owner, name="Shared Guild")
    await create_guild_membership(
        session, user=owner, guild=guild, role=CommunityRole.admin
    )
    await create_guild_membership(
        session, user=admin, guild=guild, role=CommunityRole.admin
    )

    elsewhere = await create_initiative(session, guild, owner, name="Not Theirs")
    unshared = await create_project(session, elsewhere, owner, name="Someone Else's")

    mine = await create_initiative(session, guild, admin, name="Theirs")
    shared = await create_project(session, mine, admin, name="Their Own")

    headers = get_auth_headers(admin)
    response = await client.get("/api/v1/me/projects", headers=headers)

    assert response.status_code == 200
    project_ids = {p["id"] for p in response.json()["items"]}
    assert shared.id in project_ids
    assert unshared.id not in project_ids

    across = await client.get(f"/api/v1/c/{guild.id}/projects/", headers=headers)
    assert across.status_code == 200
    assert unshared.id not in {p["id"] for p in across.json()["items"]}
    within = await client.get(
        f"/api/v1/c/{guild.id}/projects/?initiative_id={elsewhere.id}",
        headers=headers,
    )
    assert within.status_code == 200
    assert unshared.id in {p["id"] for p in within.json()["items"]}


async def test_my_calendars_merge_guilds_apply_sharing_and_carry_a_guild_calendar(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Sharing is resolved per guild, as the guild is entered.

    A guild calendar belongs to no initiative and reaches every member: the
    row answers to no initiative switch and to no initiative membership, so a
    guild member in none of the guild's initiatives still reads it here.
    """
    a = await acting_user(guild_role=CommunityRole.member, initiative=True)
    await _enable_tools(client, a)
    shared = await create_calendar(session, a.initiative, a.user, name="Home Cal")
    secret = await create_calendar(session, a.initiative, a.user, name="Secret Cal")
    guild_calendar = await create_guild_calendar(session, a.guild, a.user)

    # Second guild the same user belongs to, with its own calendar.
    b = await acting_user(guild_role=CommunityRole.member, initiative=True)
    await _enable_tools(client, b)
    await create_guild_membership(session, user=a.user, guild=b.guild)
    await create_initiative_member(session, b.initiative, a.user)
    away = await create_calendar(session, b.initiative, b.user, name="Away Cal")

    response = await client.get("/api/v1/me/calendars", headers=a.headers)
    assert response.status_code == 200
    names = {c["name"] for c in response.json()["items"]}
    assert {shared.name, secret.name, away.name} <= names

    member = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    await strip_non_owner_grants(session, secret, a.user.id)
    member_resp = await client.get("/api/v1/me/calendars", headers=member.headers)
    assert member_resp.status_code == 200
    member_names = {c["name"] for c in member_resp.json()["items"]}
    assert shared.name in member_names
    assert secret.name not in member_names
    assert away.name not in member_names  # not a member of guild b

    outside = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    response = await client.get("/api/v1/me/calendars", headers=outside.headers)
    assert response.status_code == 200
    items = response.json()["items"]
    assert guild_calendar.id in {c["id"] for c in items}
    assert (
        next(c for c in items if c["id"] == guild_calendar.id)["initiative_id"] is None
    )
