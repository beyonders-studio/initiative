"""Integration tests for the community directory.

Covers the two endpoints a guild's opt-in unlocks —
``GET /api/v1/communities/directory`` (browse) and
``POST /api/v1/communities/directory/{community_id}/join`` (join without an invite) —
plus the guild-admin PATCH that sets the opt-in and its categories.
"""

from datetime import UTC

import pytest
from httpx2 import AsyncClient
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.platform.guild import (
    CommunityRole,
    CommunityStatus,
    Guild,
    GuildMembership,
)
from app.models.platform.notification import Notification, NotificationType
from app.models.platform.user import User, UserRole, UserStatus
from app.models.tenant.initiative import InitiativeMember
from app.services.platform import guilds as guilds_service
from app.services.platform import rules
from app.testing import drain_notices
from app.testing.factories import (
    create_guild,
    create_guild_membership,
    create_initiative,
    create_project,
    create_resource_grant,
    create_user,
    guild_administration,
)
from app.testing.schema_harness import route_session_to_guild

AGE = "/api/v1/me/age-confirmation"


@pytest.fixture(autouse=True)
async def community_directory_on(session: AsyncSession) -> None:
    """Run the directory for this module.

    The switch is a platform-owner setting that starts off, so every test below
    would otherwise be testing a deployment with no directory. Stated once here
    instead of in each test; the tests about the switch itself set it
    themselves.
    """
    await rules.put(session, "community_directory_enabled", True)
    await session.commit()


@pytest.fixture(autouse=True)
def country_header(monkeypatch):
    """Run this module behind a proxy that names the visitor's country, as the
    cloud does behind Cloudflare: a request carrying ``CF-IPCountry`` is from
    there, and one without it is from nowhere known, where the highest
    minimum applies. The under-age answers below are fifteen from the US —
    old enough for an account there, so what they test is the directory."""
    from app.core.config import settings

    monkeypatch.setattr(settings, "CLIENT_COUNTRY_HEADER", "CF-IPCountry")


async def _list_as_community(
    session: AsyncSession,
    guild: Guild,
    *,
    categories: list[str] | None = None,
) -> Guild:
    """Opt a guild into the directory directly, without the settings page.

    A listed guild is always on a shelf and always declared free of adult
    content — the database refuses to store one that is not — so the default
    category keeps every test that does not care about shelves valid.
    """
    guild.join_policy = "open"
    guild.categories = categories or ["other"]
    guild.has_adult_content = False
    session.add(guild)
    await session.commit()
    await session.refresh(guild)
    return guild


async def _a_listed_guild(
    session: AsyncSession, *, categories: list[str] | None = None, **guild_fields
) -> Guild:
    """A guild that has opted into the directory."""
    return await _list_as_community(
        session, await create_guild(session, **guild_fields), categories=categories
    )


async def _admin_of(session: AsyncSession, acting_user, **guild_fields):
    """A guild plus the headers of one of its admins."""
    guild = await create_guild(session, **guild_fields)
    admin = await acting_user(guild_role=CommunityRole.admin, guild=guild)
    return guild, admin.headers


async def _membership_of(
    session: AsyncSession, *, guild: Guild, user_id: int
) -> GuildMembership | None:
    return (
        await session.exec(
            select(GuildMembership).where(
                GuildMembership.guild_id == guild.id,
                GuildMembership.user_id == user_id,
            )
        )
    ).one_or_none()


async def test_the_directory_lists_the_listed_guilds_that_can_take_a_joiner(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """A guild appears only once it has opted in, and the opt-in is not the last
    word: a frozen or suspended guild takes no new members, and neither does one
    whose operator-set cap leaves no seat for a joiner — the cap can be lowered
    long after the listing was made. The card is what the guild published plus
    its roster size, the busiest guild comes first, and the total counts every
    match rather than one page."""
    assert (await client.get("/api/v1/communities/directory")).status_code == 401

    # Named against the order they belong in, so an alphabetical sort cannot
    # pass this by accident.
    busy = await _a_listed_guild(
        session,
        name="Zebra Hall",
        description="Community theatre.",
        categories=["art", "writing"],
    )
    browser = await acting_user(guild_role=CommunityRole.member, guild=busy)
    for _ in range(2):
        await acting_user(guild_role=CommunityRole.member, guild=busy)
    await _a_listed_guild(session, name="Aardvark Club")
    await create_guild(session, name="Private Office")
    for status in (CommunityStatus.suspended, CommunityStatus.read_only):
        closed = await _a_listed_guild(session, name=f"Closed {status.value}")
        closed.status = status.value
        session.add(closed)
        await session.commit()
    one_seat = await _a_listed_guild(session, name="One Seat")
    await guild_administration(session, one_seat, max_users=1)

    response = await client.get(
        "/api/v1/communities/directory", headers=browser.headers
    )

    assert response.status_code == 200
    data = response.json()
    assert data["total_count"] == 2
    assert [
        (item["name"], item["member_count"], item["already_member"])
        for item in data["items"]
    ] == [("Zebra Hall", 3, True), ("Aardvark Club", 0, False)]
    card = data["items"][0]
    assert card["description"] == "Community theatre."
    assert card["categories"] == ["art", "writing"]
    # Nothing about the guild's administration or lifecycle reaches a stranger.
    for field in ("status", "tier_name", "max_users", "role"):
        assert field not in card

    first = await client.get(
        "/api/v1/communities/directory?page=1&page_size=1", headers=browser.headers
    )
    second = await client.get(
        "/api/v1/communities/directory?page=2&page_size=1", headers=browser.headers
    )
    assert first.json()["total_count"] == 2
    assert [item["name"] for item in first.json()["items"]] == ["Zebra Hall"]
    assert first.json()["has_next"] is True
    assert [item["name"] for item in second.json()["items"]] == ["Aardvark Club"]
    assert second.json()["has_next"] is False


async def test_the_directory_narrows_to_what_was_asked_for(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """A shelf or a word narrows the directory to the guilds that match it. The
    search runs in the query, so it reaches a guild on no page a browser has
    loaded; and a shelf that is not one of the published ones is refused."""
    browser = await acting_user("member")
    crowded = await _a_listed_guild(session, name="Crowded Hall")
    for _ in range(3):
        await acting_user(guild_role=CommunityRole.member, guild=crowded)
    await _a_listed_guild(session, name="Dice Goblins", categories=["ttrpg"])
    await _a_listed_guild(session, name="Life Drawing", categories=["art"])
    await _a_listed_guild(
        session,
        name="Painted Minis",
        categories=["art", "ttrpg"],
        description="We paint dice trays too.",
    )

    for query, want in (
        # A shelf, reaching a guild that is on two of them.
        ("?category=ttrpg", ["Dice Goblins", "Painted Minis"]),
        # Two shelves, reaching a guild on either.
        (
            "?category=art&category=ttrpg",
            ["Dice Goblins", "Life Drawing", "Painted Minis"],
        ),
        # A word, matched in a name and in a description.
        ("?search=dice", ["Dice Goblins", "Painted Minis"]),
        # A quiet guild on one-guild pages, behind the crowded one.
        ("?search=goblins&page_size=1", ["Dice Goblins"]),
    ):
        response = await client.get(
            f"/api/v1/communities/directory{query}", headers=browser.headers
        )
        assert response.status_code == 200, (query, response.text)
        got = sorted(item["name"] for item in response.json()["items"])
        assert got == want, (query, got)
        assert response.json()["total_count"] == len(want), query

    nonsense = await client.get(
        "/api/v1/communities/directory?category=nonsense", headers=browser.headers
    )
    assert nonsense.status_code == 422


async def test_switching_the_directory_off_closes_it_without_unpublishing_anybody(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Switched off, browsing, the invite-free join and the opt-in are each
    refused outright rather than answered with an empty page, nothing moves,
    and a profile names no communities (switched on, it names only the listed
    ones). The guilds' opt-ins are kept, so switching back on shows the same
    guilds, and a listed guild can still unlist while it is off."""
    guild, admin_headers = await _admin_of(session, acting_user, name="Open Table")
    await _list_as_community(session, guild)
    unlisted, unlisted_headers = await _admin_of(session, acting_user, name="Just Us")
    subject = await acting_user(
        guild_role=CommunityRole.member, guild=guild, username="tinker"
    )
    await create_guild_membership(session, user=subject.user, guild=unlisted)
    caller = await acting_user("member")
    profile = (
        f"/api/v1/users/{subject.user.username}"
        f"{subject.user.discriminator:04d}/communities"
    )

    # The member count comes from asking: the subject and the admin at least.
    named = await client.get(profile, headers=admin_headers)
    assert named.status_code == 200
    assert [row["name"] for row in named.json()["items"]] == ["Open Table"]
    assert named.json()["items"][0]["member_count"] >= 2

    await rules.put(session, "community_directory_enabled", False)
    await session.commit()

    browsing = await client.get("/api/v1/communities/directory", headers=caller.headers)
    joining = await client.post(
        f"/api/v1/communities/directory/{guild.id}/join", headers=caller.headers
    )
    listing = await client.patch(
        f"/api/v1/communities/{unlisted.id}",
        json={
            "join_policy": "open",
            "categories": ["gaming"],
            "has_adult_content": False,
        },
        headers=unlisted_headers,
    )
    for surface, response in (
        ("browsing", browsing),
        ("joining", joining),
        ("listing itself", listing),
    ):
        assert response.status_code == 403, surface
        assert response.json()["code"] == "COMMUNITY_DIRECTORY_DISABLED", surface
    assert await _membership_of(session, guild=guild, user_id=caller.user.id) is None
    await session.refresh(guild)
    await session.refresh(unlisted)
    assert (guild.listed, unlisted.listed) == (True, False)
    assert (await client.get(profile, headers=admin_headers)).json()["items"] == []

    await rules.put(session, "community_directory_enabled", True)
    await session.commit()
    back_on = await client.get("/api/v1/communities/directory", headers=caller.headers)
    assert [item["name"] for item in back_on.json()["items"]] == ["Open Table"]

    await rules.put(session, "community_directory_enabled", False)
    await session.commit()
    unlisting = await client.patch(
        f"/api/v1/communities/{guild.id}",
        json={"join_policy": "private"},
        headers=admin_headers,
    )
    assert unlisting.status_code == 200
    assert unlisting.json()["join_policy"] == "private"


async def _initiative_with_shared_project(
    session: AsyncSession, guild: Guild, owner, *, name: str, auto_join: bool
):
    """An initiative plus a project shared with everyone in it.

    Gate 4 is satisfied for any member, so initiative membership is the only
    thing that decides whether the project is reachable.
    """
    initiative = await create_initiative(
        session, guild, owner, name=name, join_policy="open", auto_join=auto_join
    )
    project = await create_project(session, initiative, owner, name=f"{name} work")
    await create_resource_grant(session, project, all_initiative_members=True)
    return initiative, project


async def test_joining_a_listed_guild_needs_no_invite_and_enrols_in_auto_join_initiatives(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """The listing is the authorization, and joining twice returns the guild
    rather than erroring or seating the same person twice.

    The membership row is the only thing that moves, and RLS does the rest: the
    auto-join initiative's project is reachable the moment the join returns,
    while its opt-in sibling in the same guild stays hidden. Which initiatives
    qualify is settled in ``app/services/platform/guilds_test.py``; this is the
    endpoint reaching that enrolment at all.
    """
    owner = await create_user(session)
    guild = await _a_listed_guild(session, name="Open Table", creator=owner)
    welcome, welcome_project = await _initiative_with_shared_project(
        session, guild, owner, name="Welcome", auto_join=True
    )
    _optin, optin_project = await _initiative_with_shared_project(
        session, guild, owner, name="Opt in", auto_join=False
    )
    joiner = await acting_user("member")
    welcome_url = f"/api/v1/c/{guild.id}/projects/{welcome_project.id}"
    url = f"/api/v1/communities/directory/{guild.id}/join"

    # Not in the guild yet: the guild gate refuses before RLS is ever consulted.
    assert (await client.get(welcome_url, headers=joiner.headers)).status_code == 403

    first = await client.post(url, headers=joiner.headers)
    second = await client.post(url, headers=joiner.headers)

    assert first.status_code == 200
    assert first.json()["id"] == guild.id
    assert first.json()["role"] == CommunityRole.member.value
    assert second.status_code == 200
    memberships = (
        await session.exec(
            select(GuildMembership).where(
                GuildMembership.guild_id == guild.id,
                GuildMembership.user_id == joiner.user.id,
            )
        )
    ).all()
    assert [m.role for m in memberships] == [CommunityRole.member]

    after = await client.get(welcome_url, headers=joiner.headers)
    assert after.status_code == 200
    assert after.json()["name"] == "Welcome work"
    # The initiative that did not ask for arrivals is still hidden — so the
    # enrolment, not plain guild membership, is what opened the first one.
    sibling = await client.get(
        f"/api/v1/c/{guild.id}/projects/{optin_project.id}", headers=joiner.headers
    )
    assert sibling.status_code == 404

    await route_session_to_guild(session, guild.id)
    rows = (
        await session.exec(
            select(InitiativeMember).where(InitiativeMember.user_id == joiner.user.id)
        )
    ).all()
    assert [row.initiative_id for row in rows] == [welcome.id]
    assert rows[0].oidc_provider_id is None


async def test_a_guild_the_directory_would_not_show_or_seat_cannot_be_joined(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """A join by id applies the directory's own filter, and an unlisted guild's
    id is answered like any other unlisted guild's. Only an id that names no
    guild at all is answered as a missing guild. The join also counts against
    the guild's operator-set seat limit."""
    joiner = await acting_user("member")
    private = await create_guild(session, name="Private Office")
    suspended = await _a_listed_guild(session, name="Suspended")
    suspended.status = CommunityStatus.suspended.value
    session.add(suspended)
    await session.commit()
    one_seat = await _a_listed_guild(session, name="One Seat")
    await guild_administration(session, one_seat, max_users=1)

    for guild in (private, suspended, one_seat):
        response = await client.post(
            f"/api/v1/communities/directory/{guild.id}/join", headers=joiner.headers
        )
        assert response.status_code == 404, guild.name
        assert response.json()["code"] == "COMMUNITY_NOT_A_COMMUNITY", guild.name
        assert (
            await _membership_of(session, guild=guild, user_id=joiner.user.id) is None
        )
    missing = await client.post(
        "/api/v1/communities/directory/999999/join", headers=joiner.headers
    )
    assert missing.status_code == 404
    assert missing.json()["code"] == "COMMUNITY_NOT_FOUND"

    # Two seats, both taken: listable (one seat could never admit anyone, so it
    # is refused as unlisted instead) but full today.
    full = await _a_listed_guild(session, name="Full House")
    for _ in range(2):
        await acting_user(guild_role=CommunityRole.member, guild=full)
    await guild_administration(session, full, max_users=2)

    response = await client.post(
        f"/api/v1/communities/directory/{full.id}/join", headers=joiner.headers
    )

    assert response.status_code == 403
    assert response.json()["code"] == "COMMUNITY_USER_LIMIT_REACHED"


async def _a_request_community(session: AsyncSession, acting_user):
    """A listed guild that asks its joiners to ask, and one of its admins."""
    guild = await _a_listed_guild(session, name="Knock First")
    guild.join_policy = "request"
    session.add(guild)
    await session.commit()
    admin = await acting_user(guild_role=CommunityRole.admin, guild=guild)
    return guild, admin


async def _notified(session: AsyncSession, user_id: int, ntype: NotificationType):
    await drain_notices()
    return (
        await session.exec(
            select(Notification).where(
                Notification.user_id == user_id, Notification.type == ntype
            )
        )
    ).all()


async def test_a_request_community_lets_people_in_only_once_an_admin_says_yes(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """The card asks rather than joins; the ask waits in the admins' queue
    with its note, tells them, and the answer decides the membership and is
    told back. A request is answered once."""
    guild, admin = await _a_request_community(session, acting_user)
    ask = f"/api/v1/communities/directory/{guild.id}/join-requests"
    queue = f"/api/v1/communities/{guild.id}/join-requests"

    for answer, username in (("approve", "ada"), ("deny", "grace")):
        asker = await acting_user("member", username=username, discriminator=1815)
        joined = await client.post(
            f"/api/v1/communities/directory/{guild.id}/join", headers=asker.headers
        )
        assert joined.status_code == 409
        assert joined.json()["code"] == "COMMUNITY_JOIN_BY_REQUEST"

        # Withdrawn and asked again; asking twice is one request.
        first = await client.post(ask, json={}, headers=asker.headers)
        assert first.status_code == 204, first.text
        assert (await client.delete(ask, headers=asker.headers)).status_code == 204
        for _ in range(2):
            asked = await client.post(
                ask, json={"message": "I run the Tuesday game"}, headers=asker.headers
            )
            assert asked.status_code == 204

        card = (
            await client.get("/api/v1/communities/directory", headers=asker.headers)
        ).json()["items"][0]
        assert (card["join_policy"], card["request_pending"]) == ("request", True)
        waiting = (await client.get(queue, headers=admin.headers)).json()["items"]
        assert [(r["user"]["username"], r["message"]) for r in waiting] == [
            (username, "I run the Tuesday game")
        ]
        requested = await _notified(
            session, admin.user.id, NotificationType.community_join_requested
        )
        # Told of each request, not of each ask: the one withdrawn and the one
        # that waits.
        assert [
            n.data["requester_id"]
            for n in requested
            if n.data["requester_id"] == asker.user.id
        ] == [asker.user.id] * 2

        answered = await client.post(
            f"{queue}/{waiting[0]['id']}/{answer}", headers=admin.headers
        )
        again = await client.post(
            f"{queue}/{waiting[0]['id']}/{answer}", headers=admin.headers
        )

        assert answered.status_code == 204, answer
        assert again.status_code == 404, answer
        assert again.json()["code"] == "COMMUNITY_JOIN_REQUEST_NOT_FOUND"
        assert (await client.get(queue, headers=admin.headers)).json()["items"] == []
        membership = await _membership_of(session, guild=guild, user_id=asker.user.id)
        assert (membership is not None) is (answer == "approve")
        outcome = (
            NotificationType.community_join_approved
            if answer == "approve"
            else NotificationType.community_join_denied
        )
        assert len(await _notified(session, asker.user.id, outcome)) == 1, answer


async def test_only_a_stranger_asks_and_only_the_communitys_admins_answer(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Asking is for somebody outside a request community: an open one is not
    asked, a member is already in, and a banned member cannot ask. A plain
    member reads no queue, and another community's admin cannot answer this
    one's request through their own. Approving counts against the seat cap
    like every way in; refused, the request stays for when there is room."""
    guild, admin = await _a_request_community(session, acting_user)
    member = await acting_user(guild_role=CommunityRole.member, guild=guild)
    elsewhere = await acting_user(guild_role=CommunityRole.admin)
    asker = await acting_user("member")
    ask = f"/api/v1/communities/directory/{guild.id}/join-requests"
    queue = f"/api/v1/communities/{guild.id}/join-requests"

    guild.join_policy = "open"
    session.add(guild)
    await session.commit()
    while_open = await client.post(ask, json={}, headers=asker.headers)
    assert while_open.status_code == 409
    assert while_open.json()["code"] == "COMMUNITY_JOIN_NOT_BY_REQUEST"
    guild.join_policy = "request"
    session.add(guild)
    await session.commit()

    already_in = await client.post(ask, json={}, headers=member.headers)
    assert already_in.status_code == 409
    assert already_in.json()["code"] == "COMMUNITY_ALREADY_A_MEMBER"

    assert (await client.post(ask, json={}, headers=asker.headers)).status_code == 204
    request_id = (await client.get(queue, headers=admin.headers)).json()["items"][0][
        "id"
    ]
    read = await client.get(queue, headers=member.headers)
    crossed = await client.post(
        f"/api/v1/communities/{elsewhere.guild.id}/join-requests/{request_id}/approve",
        headers=elsewhere.headers,
    )
    assert read.status_code == 403
    assert crossed.status_code == 404
    assert await _membership_of(session, guild=guild, user_id=asker.user.id) is None

    banned = await client.delete(
        admin.g(f"/users/{member.user.id}?ban=true"), headers=admin.headers
    )
    assert banned.status_code == 204, banned.text
    asked = await client.post(ask, json={}, headers=member.headers)
    assert asked.status_code == 403, asked.text
    assert asked.json()["code"] == "BANNED_FROM_COMMUNITY"

    # Two seats: the admin's and a member's who arrived after the ask.
    await guild_administration(session, guild, max_users=2)
    await acting_user(guild_role=CommunityRole.member, guild=guild)
    response = await client.post(f"{queue}/{request_id}/approve", headers=admin.headers)
    assert response.status_code == 403
    assert response.json()["code"] == "COMMUNITY_USER_LIMIT_REACHED"
    assert [
        r["id"]
        for r in (await client.get(queue, headers=admin.headers)).json()["items"]
    ] == [request_id]


#: The listing rules, each as the PATCH that breaks it. ``guild_fields`` go to
#: the guild, ``listed_with`` puts it on the directory first (so the rule is
#: met from the other side), and the guild must come back unchanged.
REFUSED_LISTINGS = (
    (
        "a card nobody could reach by browsing",
        {},
        None,
        {"join_policy": "open", "has_adult_content": False},
        "COMMUNITY_COMMUNITY_REQUIRES_CATEGORY",
    ),
    (
        "the content question left unanswered",
        {},
        None,
        {"join_policy": "open", "categories": ["art"]},
        "COMMUNITY_COMMUNITY_CONTENT_NOT_DECLARED",
    ),
    (
        "an adult guild",
        {},
        None,
        {"join_policy": "open", "categories": ["art"], "has_adult_content": True},
        "COMMUNITY_COMMUNITY_ADULT_CONTENT",
    ),
    (
        "one seat, so no joiner could ever take one",
        {"max_users": 1},
        None,
        {"join_policy": "open", "categories": ["art"], "has_adult_content": False},
        "COMMUNITY_COMMUNITY_REQUIRES_CAPACITY",
    ),
    (
        "a listed guild clearing its shelves",
        {},
        ["art"],
        {"categories": []},
        "COMMUNITY_COMMUNITY_REQUIRES_CATEGORY",
    ),
    (
        "a listed guild turning itself adult",
        {},
        ["art"],
        {"has_adult_content": True},
        "COMMUNITY_COMMUNITY_ADULT_CONTENT",
    ),
)

#: The PATCHes the rules let through, each with what the guild must read back
#: as afterwards — in the reply and in the row.
ACCEPTED_LISTINGS = (
    (
        "opting in",
        {},
        None,
        {
            "join_policy": "open",
            "categories": ["gaming", "ttrpg"],
            "has_adult_content": False,
        },
        {
            "join_policy": "open",
            "categories": ["gaming", "ttrpg"],
            "has_adult_content": False,
        },
    ),
    (
        "two seats, room for one more",
        {"max_users": 2},
        None,
        {"join_policy": "open", "categories": ["art"], "has_adult_content": False},
        {"join_policy": "open"},
    ),
    (
        "categories deduplicated and ordered",
        {},
        None,
        {"categories": ["ttrpg", "art", "ttrpg"]},
        {"categories": ["art", "ttrpg"]},
    ),
    (
        "an unlisted guild declaring adult content",
        {},
        None,
        {"has_adult_content": True},
        {"has_adult_content": True, "join_policy": "private"},
    ),
    (
        "a rename leaving the listing alone",
        {},
        ["gaming"],
        {"name": "Open Table Renamed"},
        {"name": "Open Table Renamed", "join_policy": "open", "categories": ["gaming"]},
    ),
    (
        "delisting, which asks nothing of the guild",
        {},
        ["art"],
        {"join_policy": "private", "categories": []},
        {"join_policy": "private"},
    ),
)


async def test_a_listing_patch_is_stored_as_it_reads_back_or_refused_whole(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Only a guild admin sets its shelves, its content declaration and whether
    it is listed at all, and the declaration starts unanswered. Every rule is
    checked against the guild the PATCH would leave behind, so listing one that
    breaks it and breaking it on one already listed are refused the same way,
    and the stored guild is left as it was. What is let through is stored
    canonically, and the reply matches the row."""
    guild, headers = await _admin_of(session, acting_user, name="Open Table")
    member = await acting_user(guild_role=CommunityRole.member, guild=guild)

    listed = await client.get("/api/v1/communities", headers=headers)
    assert listed.status_code == 200
    entry = next(item for item in listed.json()["items"] if item["id"] == guild.id)
    assert (entry["has_adult_content"], entry["join_policy"]) == (None, "private")
    by_member = await client.patch(
        f"/api/v1/communities/{guild.id}",
        json={"join_policy": "open"},
        headers=member.headers,
    )
    assert by_member.status_code == 403
    await session.refresh(guild)
    assert guild.join_policy == "private"
    unknown = await client.patch(
        f"/api/v1/communities/{guild.id}",
        json={"categories": ["underwater-basket-weaving"]},
        headers=headers,
    )
    assert unknown.status_code == 422

    for case, guild_fields, listed_with, body, detail in REFUSED_LISTINGS:
        guild, headers = await _admin_of(session, acting_user, **guild_fields)
        if listed_with is not None:
            await _list_as_community(session, guild, categories=listed_with)
        before = (guild.join_policy, guild.categories, guild.has_adult_content)

        response = await client.patch(
            f"/api/v1/communities/{guild.id}", json=body, headers=headers
        )

        assert response.status_code == 400, (case, response.text)
        assert response.json()["code"] == detail, case
        await session.refresh(guild)
        assert (
            guild.join_policy,
            guild.categories,
            guild.has_adult_content,
        ) == before, case

    for case, guild_fields, listed_with, body, expected in ACCEPTED_LISTINGS:
        guild, headers = await _admin_of(
            session, acting_user, name="Open Table", **guild_fields
        )
        if listed_with is not None:
            await _list_as_community(session, guild, categories=listed_with)

        response = await client.patch(
            f"/api/v1/communities/{guild.id}", json=body, headers=headers
        )

        assert response.status_code == 200, (case, response.text)
        payload = response.json()
        await session.refresh(guild)
        for field, value in expected.items():
            assert payload[field] == value, (case, field)
            assert getattr(guild, field) == value, (case, field)


# ---------------------------------------------------------------------------
# The age gate: who is asked, who is not, and what the answer is worth.
# ---------------------------------------------------------------------------


def _birthdate_for_age(years: int) -> str:
    """A date somebody of this age could have been born on, as ISO text."""
    from datetime import datetime

    today = datetime.now(UTC).date()
    return today.replace(year=today.year - years).isoformat()


def _birthdate_days_before_turning(years: int, days: int) -> str:
    """A date that is ``days`` short of a ``years``-th birthday."""
    from datetime import datetime, timedelta

    today = datetime.now(UTC).date()
    return (today.replace(year=today.year - years) + timedelta(days=days)).isoformat()


def _tomorrow() -> str:
    from datetime import datetime, timedelta

    return (datetime.now(UTC).date() + timedelta(days=1)).isoformat()


#: Comfortably past the minimum, for the tests that are not about the boundary.
ADULT_BIRTHDATE = _birthdate_for_age(30)


def _from(headers: dict[str, str], country: str | None) -> dict[str, str]:
    return {**headers, **({"CF-IPCountry": country} if country else {})}


async def _row(session: AsyncSession, user_id: int) -> User:
    session.expunge_all()
    return (await session.exec(select(User).where(User.id == user_id))).one()


async def test_the_age_a_birthdate_states_is_what_the_answer_turns_on(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Sixteen today is sixteen, and a birthday that has not come round is a
    year that has not happened. A date nobody could have been born on is
    refused with its own code and records nothing.

    Answered from the US, where thirteen is old enough for an account: under
    sixteen is then an account without a directory. A decided answer stands
    against a second one, and its date is kept only in ``user_birthdates``,
    encrypted, never on the account row or in a reply.
    """
    from app.core.encryption import SALT_BIRTHDATE, decrypt_field
    from app.models.platform.user_birthdate import UserBirthdate

    below, invalid = "USER_AGE_BELOW_MINIMUM", "USER_AGE_INVALID_BIRTHDATE"
    # Worked out here rather than at collection, which in a full run can be on
    # the other side of a UTC midnight from the request.
    cases = (
        ("an adult", ADULT_BIRTHDATE, None),
        ("sixteen today, on the boundary", _birthdate_for_age(16), None),
        (
            "sixteen tomorrow, so fifteen today",
            _birthdate_days_before_turning(16, 1),
            below,
        ),
        ("fifteen", _birthdate_for_age(15), below),
        ("fourteen", _birthdate_for_age(14), below),
        ("a date still to come", _tomorrow(), invalid),
        ("a date nobody was born on", _birthdate_for_age(200), invalid),
    )

    for case, birthdate, detail in cases:
        a = await acting_user("member", age_confirmed_at=None)
        user_id = a.user.id

        response = await client.post(
            AGE, json={"birthdate": birthdate}, headers=_from(a.headers, "US")
        )

        assert response.status_code == (200 if detail is None else 422), (
            case,
            response.text,
        )
        # Nothing in the reply carries the date back.
        assert birthdate not in response.text, case
        row = await _row(session, user_id)
        assert row.status == UserStatus.active, case
        assert row.age_below_account_minimum_at is None, case
        if detail is None:
            assert response.json()["age_confirmed_at"] is not None, case
            assert response.json()["birthdate_on_file"] is True, case
            assert row.age_confirmed_at is not None, case
            assert row.age_below_minimum_at is None, case
        else:
            assert response.json()["code"] == detail, case
            assert row.age_confirmed_at is None, case
            assert (row.age_below_minimum_at is not None) is (detail == below), case
        if detail == invalid:
            continue

        year, month, day = birthdate.split("-")
        for column in row.__table__.columns.keys():  # noqa: SIM118
            rendered = str(getattr(row, column))
            assert birthdate not in rendered, (case, f"users.{column} holds the date")
            # The date reshaped is still the date.
            assert f"{day}/{month}/{year}" not in rendered, (case, column)

        second = await client.post(
            AGE, json={"birthdate": _birthdate_for_age(40)}, headers=a.headers
        )
        assert second.status_code == 409, case
        assert second.json()["code"] == "USER_AGE_ANSWER_STANDS", case
        row = await _row(session, user_id)
        assert (row.age_confirmed_at is None) is (detail is not None), case
        kept = (
            await session.exec(
                select(UserBirthdate).where(UserBirthdate.user_id == user_id)
            )
        ).one()
        assert birthdate not in kept.birthdate_encrypted, case
        assert decrypt_field(kept.birthdate_encrypted, SALT_BIRTHDATE) == birthdate


async def test_an_answer_that_failed_to_save_does_not_block_a_retry(
    client: AsyncClient, session: AsyncSession, acting_user, monkeypatch
):
    """The date is kept first and taken back if the answer does not save, so
    the person can answer again."""
    from app.services.platform import users as users_service

    a = await acting_user("member", age_confirmed_at=None)
    recorded = users_service.record_age_answer

    def fails(*args, **kwargs):
        raise RuntimeError("storage unavailable")

    monkeypatch.setattr(users_service, "record_age_answer", fails)
    with pytest.raises(RuntimeError):
        await client.post(AGE, json={"birthdate": ADULT_BIRTHDATE}, headers=a.headers)
    monkeypatch.setattr(users_service, "record_age_answer", recorded)

    retry = await client.post(
        AGE, json={"birthdate": ADULT_BIRTHDATE}, headers=a.headers
    )

    assert retry.status_code == 200, retry.text
    assert retry.json()["birthdate_on_file"] is True


async def test_support_lifts_an_answer_so_it_is_asked_again_from_scratch(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Lifting an age answer is a platform capability, held from support up.
    It clears the kept date and the earlier confirmation, and the next answer
    is judged on its own. An account with no answer on file has nothing to
    lift."""
    from app.models.platform.user_birthdate import UserBirthdate

    subject = await acting_user("member", age_confirmed_at=None)
    subject_id = subject.user.id
    support = await acting_user(UserRole.support)
    member = await acting_user(UserRole.member)
    untouched = await acting_user("member")
    untouched_id = untouched.user.id
    lift = f"/api/v1/operator/users/{subject_id}/age-block"

    under = await client.post(
        AGE,
        json={"birthdate": _birthdate_for_age(15)},
        headers=_from(subject.headers, "US"),
    )
    assert under.status_code == 422
    assert (await _row(session, subject_id)).age_below_minimum_at is not None

    assert (await client.delete(lift, headers=member.headers)).status_code == 403
    lifted = await client.delete(lift, headers=support.headers)
    assert lifted.status_code == 200, lifted.text
    again = await client.post(
        AGE, json={"birthdate": ADULT_BIRTHDATE}, headers=subject.headers
    )
    assert again.status_code == 200, again.text
    kept = (
        await session.exec(
            select(UserBirthdate).where(UserBirthdate.user_id == subject_id)
        )
    ).all()
    assert len(kept) == 1

    # Lifted again, the adult answers under age and is no longer confirmed.
    lifted = await client.delete(lift, headers=support.headers)
    assert lifted.status_code == 200, lifted.text
    under = await client.post(
        AGE,
        json={"birthdate": _birthdate_for_age(15)},
        headers=_from(subject.headers, "US"),
    )
    assert under.status_code == 422
    assert under.json()["code"] == "USER_AGE_BELOW_MINIMUM"
    row = await _row(session, subject_id)
    assert row.age_confirmed_at is None
    assert row.age_below_minimum_at is not None

    nothing = await client.delete(
        f"/api/v1/operator/users/{untouched_id}/age-block", headers=support.headers
    )
    assert nothing.status_code == 400
    assert nothing.json()["code"] == "USER_AGE_NOT_BLOCKED"


# ---------------------------------------------------------------------------
# The rule belongs to the community, not to the route in.
# ---------------------------------------------------------------------------


async def _invite_code(client: AsyncClient, guild: Guild, admin_headers) -> str:
    response = await client.post(
        f"/api/v1/communities/{guild.id}/invites", headers=admin_headers, json={}
    )
    assert response.status_code == 201, response.text
    return response.json()["code"]


async def test_every_way_into_a_listed_guild_asks_the_age_question(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """The directory's join, an invite, and the service's membership path all
    ask the age question of a listed community, with the answer on record
    deciding. The refusal names whether the account never answered or answered
    under age. A private community asks nothing, and neither does a deployment
    with the age gate off."""
    guild, admin_headers = await _admin_of(session, acting_user, name="Open Table")
    await _list_as_community(session, guild)
    join = f"/api/v1/communities/directory/{guild.id}/join"

    # Refused, answer, join.
    a = await acting_user("member", age_confirmed_at=None)
    refused = await client.post(join, headers=a.headers)
    assert refused.status_code == 403
    assert refused.json()["code"] == "COMMUNITY_AGE_CONFIRMATION_REQUIRED"
    assert await _membership_of(session, guild=guild, user_id=a.user.id) is None
    confirmed = await client.post(
        AGE, json={"birthdate": ADULT_BIRTHDATE}, headers=a.headers
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["age_confirmed_at"] is not None
    joined = await client.post(join, headers=a.headers)
    assert joined.status_code == 200
    assert joined.json()["id"] == guild.id

    # Fifteen from the US: old enough for an account there, so the account
    # survives to be refused by the directory.
    b = await acting_user("member", age_confirmed_at=None)
    answered = await client.post(
        AGE,
        json={"birthdate": _birthdate_for_age(15)},
        headers=_from(b.headers, "US"),
    )
    assert answered.status_code == 422, answered.text
    response = await client.post(join, headers=b.headers)
    assert response.status_code == 403
    assert response.json()["code"] == "COMMUNITY_AGE_BELOW_MINIMUM"
    assert await _membership_of(session, guild=guild, user_id=b.user.id) is None
    await session.refresh(b.user)
    with pytest.raises(guilds_service.AgeConfirmationRequiredError):
        await guilds_service.ensure_membership(
            session, guild_id=guild.id, user_id=b.user.id, via="sso"
        )

    private, private_headers = await _admin_of(session, acting_user, name="Just Us")
    for target, target_headers, expected_status in (
        (guild, admin_headers, 403),
        (private, private_headers, 200),
    ):
        code = await _invite_code(client, target, target_headers)
        invitee = await acting_user("member", age_confirmed_at=None)
        accepted = await client.post(
            "/api/v1/communities/invite/accept",
            headers=invitee.headers,
            json={"code": code},
        )
        assert accepted.status_code == expected_status, (target.name, accepted.text)
        membership = await _membership_of(
            session, guild=target, user_id=invitee.user.id
        )
        assert (membership is None) is (expected_status != 200), target.name

    await rules.put(session, "community_age_gate_enabled", False)
    await session.commit()
    c = await acting_user("member", age_confirmed_at=None)
    assert (await client.post(join, headers=c.headers)).status_code == 200


async def test_a_listed_community_asks_its_own_members_and_holds_nothing_else_up(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """A listed community asks the age question of its own members at its
    door. The account itself is never held up: an account that has not
    answered, or answered under age, keeps ``/me`` and every private community
    it belongs to."""
    listed = await _a_listed_guild(session, name="Open Table")
    private = await create_guild(session, name="Just Us")
    private_only = await acting_user(
        guild_role=CommunityRole.member, guild=private, age_confirmed_at=None
    )

    for answer, detail in (
        ("private only", None),
        ("unanswered", "COMMUNITY_AGE_CONFIRMATION_REQUIRED"),
        ("under age", "COMMUNITY_AGE_BELOW_MINIMUM"),
        ("confirmed", None),
    ):
        if answer == "private only":
            a = private_only
        else:
            a = await acting_user(
                guild_role=CommunityRole.member, guild=listed, age_confirmed_at=None
            )
            await create_guild_membership(session, user=a.user, guild=private)
        if answer in ("private only", "unanswered"):
            me = await client.get("/api/v1/me", headers=a.headers)
            assert me.status_code == 200, answer
            assert me.json()["age_confirmed_at"] is None, answer
            # Nothing on the account reads as "you are blocked".
            assert "age_confirmation_required" not in me.json(), answer
        else:
            await client.post(
                AGE,
                json={
                    "birthdate": (
                        ADULT_BIRTHDATE
                        if answer == "confirmed"
                        else _birthdate_for_age(15)
                    )
                },
                headers=_from(a.headers, "US"),
            )

        at_door = await client.get(a.g("/initiatives"), headers=a.headers)
        assert at_door.status_code == (200 if detail is None else 403), (
            answer,
            at_door.text,
        )
        if detail is not None:
            assert at_door.json()["code"] == detail, answer
        still_open = await client.get(
            f"/api/v1/c/{private.id}/initiatives", headers=a.headers
        )
        assert still_open.status_code == 200, (answer, still_open.text)
        theirs = await client.get("/api/v1/communities", headers=a.headers)
        assert theirs.status_code == 200, answer
        assert {g["id"] for g in theirs.json()["items"]} == (
            {private.id} if answer == "private only" else {listed.id, private.id}
        ), answer


async def test_listing_a_guild_checks_its_members_answers_once_on_the_way_in(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Listing a guild is refused while a member's answer is under age; an
    unanswered member does not hold it back. Once listed, an unrelated edit is
    not checked again."""
    listing = {
        "join_policy": "open",
        "categories": ["other"],
        "has_adult_content": False,
    }

    held, held_headers = await _admin_of(session, acting_user, name="Just Us")
    under_age = await acting_user(
        guild_role=CommunityRole.member, guild=held, age_confirmed_at=None
    )
    await client.post(
        AGE,
        json={"birthdate": _birthdate_for_age(15)},
        headers=_from(under_age.headers, "US"),
    )
    refused = await client.patch(
        f"/api/v1/communities/{held.id}", headers=held_headers, json=listing
    )
    assert refused.status_code == 400, refused.text
    assert refused.json()["code"] == "COMMUNITY_COMMUNITY_UNDER_AGE_MEMBERS"
    await session.refresh(held)
    assert held.join_policy == "private"

    guild, admin_headers = await _admin_of(session, acting_user, name="Open Table")
    await acting_user(
        guild_role=CommunityRole.member, guild=guild, age_confirmed_at=None
    )
    listed = await client.patch(
        f"/api/v1/communities/{guild.id}", headers=admin_headers, json=listing
    )
    assert listed.status_code == 200, listed.text
    await session.refresh(guild)
    assert guild.join_policy == "open"

    late = await acting_user(
        guild_role=CommunityRole.member, guild=guild, age_confirmed_at=None
    )
    await client.post(
        AGE,
        json={"birthdate": _birthdate_for_age(15)},
        headers=_from(late.headers, "US"),
    )
    edited = await client.patch(
        f"/api/v1/communities/{guild.id}",
        headers=admin_headers,
        json={"description": "Now with a description"},
    )
    assert edited.status_code == 200, edited.text


# ── Under the minimum for an account, answered late ─────────────────────────
#
# Sign-up refuses a date of birth under the minimum age for an account in the
# country the request comes from, and makes no account. An account made without
# a date (a sign-in provider asked for none, or the field was left empty)
# answers the same question here, and the same rule has to hold: what sign-up
# would not have made, this takes away.


async def test_an_answer_under_the_account_minimum_closes_the_account(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """The answer stands, the date is not kept, the account is scheduled for
    erasure with its sessions ended, and where the country is not known the
    highest minimum applies. With the age gate off nothing answered closes an
    account."""
    from app.services.platform import users as users_service

    for years, country in ((12, "US"), (15, "DE"), (15, None), (15, "XX")):
        case = (years, country)
        a = await acting_user("member", age_confirmed_at=None)
        user_id = a.user.id

        response = await client.post(
            AGE,
            json={"birthdate": _birthdate_for_age(years)},
            headers=_from(a.headers, country),
        )

        assert response.status_code == 403, (case, response.text)
        assert response.json()["code"] == "USER_AGE_BELOW_ACCOUNT_MINIMUM", case
        row = await _row(session, user_id)
        assert row.status == UserStatus.deleted, case
        assert row.age_below_minimum_at is not None, case
        assert row.age_below_account_minimum_at is not None, case
        assert row.age_confirmed_at is None, case
        assert await users_service.birthdate_of(session, user_id=user_id) is None
        # Every session the account held ended with it.
        assert (await client.get("/api/v1/me", headers=a.headers)).status_code == 401

    await rules.put(session, "community_directory_enabled", False)
    await rules.put(session, "community_age_gate_enabled", False)
    await session.commit()
    a = await acting_user("member", age_confirmed_at=None)
    user_id = a.user.id

    response = await client.post(
        AGE,
        json={"birthdate": _birthdate_for_age(12)},
        headers=_from(a.headers, "US"),
    )

    assert response.status_code != 403, response.text
    row = await _row(session, user_id)
    assert row.status == UserStatus.active
    assert row.age_below_account_minimum_at is None


async def test_signing_in_does_not_call_the_closure_off_but_the_ticket_does(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """A holder's own deletion is called off by signing in. This one is not:
    the answer stands until support clears it, and only then does the next
    sign-in restore the account whole and ask again."""
    from app.testing.factories import get_auth_headers

    support = await acting_user("owner")
    user = await create_user(session, age_confirmed_at=None)
    refused = await client.post(
        AGE,
        json={"birthdate": _birthdate_for_age(12)},
        headers=_from(get_auth_headers(user), "US"),
    )
    assert refused.status_code == 403, refused.text

    def sign_in():
        return client.post(
            "/api/v1/auth/token",
            data={"username": user.seeded_address, "password": "testpassword123"},
        )

    # Coming back is refused, and the account stays where it was: closed.
    back = await sign_in()
    assert back.status_code == 400, back.text
    assert back.json()["code"] == "INACTIVE_USER"
    row = await _row(session, user.id)
    assert row.status == UserStatus.deleted
    assert row.age_below_account_minimum_at is not None

    # The ticket: the marks go, and the next sign-in calls the erasure off.
    cleared = await client.delete(
        f"/api/v1/operator/users/{user.id}/age-block", headers=support.headers
    )
    assert cleared.status_code == 200, cleared.text
    row = await _row(session, user.id)
    assert row.age_below_minimum_at is None
    assert row.age_below_account_minimum_at is None
    assert row.status == UserStatus.deleted

    back = await sign_in()
    assert back.status_code == 200, back.text
    row = await _row(session, user.id)
    assert row.status == UserStatus.active
    me = await client.get(
        "/api/v1/me", headers={"Authorization": f"Bearer {back.json()['access_token']}"}
    )
    assert me.status_code == 200, me.text
    assert me.json()["birthdate_required"] is True
