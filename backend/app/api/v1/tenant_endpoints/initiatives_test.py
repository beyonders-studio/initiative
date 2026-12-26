"""
Integration tests for initiative endpoints.

Tests the initiative API endpoints at /api/v1/initiatives including:
- Listing initiatives
- Creating initiatives
- Updating initiatives
- Deleting initiatives
- Managing initiative members (add, remove, update roles)
"""

from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
from httpx2 import AsyncClient
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import auth_context
from app.core.auth_context import AI_HEADER
from app.core.messages import GuildMessages, GuildPluginMessages, InitiativeMessages
from app.core.notification_categories import NotificationCategory
from app.core.tools import Tool
from app.models.platform.email_outbox import EmailOutboxItem
from app.models.platform.guild import CommunityRole
from app.models.platform.notification import Notification, NotificationType
from app.models.platform.user import Presence, UserStatus
from app.models.tenant.event_outbox import EventOutbox
from app.models.tenant.initiative import (
    Initiative,
    InitiativeJoinRequest,
    InitiativeMember,
)
from app.models.tenant.resource_grant import ResourceGrant
from app.services import email as email_service
from app.services.content_sockets import sockets as content_sockets
from app.services.cross_guild import member_guild_names
from app.services.platform import api_keys as api_keys_service
from app.services.platform import rules
from app.services.tenant import initiatives as initiatives_service
from app.services.tenant.guild_plugins import set_placed_initiatives
from app.services.tenant.initiative_tools import tool_on_sql
from app.testing import (
    COUNTERS_UID,
    create_access_grant,
    create_guild_plugin,
    create_resource_grant,
    create_tool_entity,
    drain_notices,
    enable_all_tools,
    guild_administration,
    install_tool_plugin,
    set_notification_prefs,
)
from app.testing.factories import create_guild_membership, create_initiative
from app.testing.schema_harness import route_session_to_guild
from app.testing.sockets import open_account_socket


async def _initiative_with_owner(session: AsyncSession, acting_user, **overrides):
    """A plain guild member and the initiative they created — and therefore
    manage — in their guild."""
    overrides.setdefault("name", "Doorway")
    owner = await acting_user(guild_role=CommunityRole.member)
    initiative = await create_initiative(session, owner.guild, owner.user, **overrides)
    return owner, initiative


async def _caller(acting_user, kind: str, owner, initiative):
    """One of the three standings an initiative answers to: ``manager`` is the
    person who made it, ``admin`` a guild admin who never joined it, and
    ``member`` a plain member of it."""
    if kind == "manager":
        return owner
    if kind == "admin":
        return await acting_user(guild_role=CommunityRole.admin, guild=owner.guild)
    return await acting_user(
        guild_role=CommunityRole.member,
        guild=owner.guild,
        initiative=initiative,
        initiative_role="member",
    )


async def _roster(client: AsyncClient, actor, initiative_id: int, **params) -> dict:
    """One page of the initiative's roster as ``actor`` reads it."""
    response = await client.get(
        actor.g(f"/initiatives/{initiative_id}/members"),
        headers=actor.headers,
        params=params,
    )
    assert response.status_code == 200, response.text
    return response.json()


async def _project_shared_with_the_initiative(session: AsyncSession, initiative, owner):
    """A project every member of the initiative may read, so that the
    membership row is the only thing that changes when somebody joins."""
    from app.testing.factories import create_project

    project = await create_project(session, initiative, owner, name="Shared work")
    await create_resource_grant(session, project, all_initiative_members=True)
    return project


async def _notifications_for(
    session: AsyncSession, user_id: int, ntype: NotificationType
) -> list[Notification]:
    await drain_notices()
    result = await session.exec(
        select(Notification).where(
            Notification.user_id == user_id,
            Notification.type == ntype,
        )
    )
    return list(result.all())


async def _pending_mail_for(
    session: AsyncSession, user_id: int
) -> list[EmailOutboxItem]:
    """The notification mail waiting for this account."""
    await drain_notices()
    result = await session.exec(
        select(EmailOutboxItem).where(EmailOutboxItem.user_id == user_id)
    )
    return list(result.all())


async def _requestable(session: AsyncSession, actor, **overrides):
    """A `request`-policy initiative managed by ``actor``."""
    return await create_initiative(
        session,
        actor.guild,
        actor.user,
        join_policy="request",
        **overrides,
    )


async def _knocked_on(
    client: AsyncClient, session: AsyncSession, acting_user, count: int = 2
):
    """A request-policy initiative with ``count`` guild members waiting at it.

    Returns its manager, the initiative, and each asker paired with the id of
    the request they left.
    """
    owner, initiative = await _initiative_with_owner(
        session, acting_user, name="Knockable", join_policy="request"
    )
    knocks = []
    for _ in range(count):
        asker = await acting_user(guild_role=CommunityRole.member, guild=owner.guild)
        created = await client.post(
            asker.g(f"/initiatives/{initiative.id}/join-requests"),
            headers=asker.headers,
            json={},
        )
        assert created.status_code == 201, created.text
        knocks.append((asker, created.json()["id"]))
    return owner, initiative, knocks


async def _joiner(acting_user, session: AsyncSession, kind: str, owner, initiative):
    """The caller trying the door."""
    if kind == "guild member":
        return await acting_user(guild_role=CommunityRole.member, guild=owner.guild)
    if kind == "existing member":
        return await acting_user(
            guild_role=CommunityRole.member,
            guild=owner.guild,
            initiative=initiative,
            initiative_role="member",
        )
    if kind == "guild admin":
        return await acting_user(guild_role=CommunityRole.admin, guild=owner.guild)
    grantee = await acting_user("support")
    await create_access_grant(
        session, user=grantee.user, guild=owner.guild, access_level="read_write"
    )
    return grantee


async def _resolver(acting_user, session: AsyncSession, kind: str, owner):
    """A grant holder trying to answer somebody else's request."""
    holder = await acting_user("support" if kind == "support grant" else "operator")
    held = (
        (("content", "read_write"), ("settings", "superadmin"))
        if kind == "break-glass"
        else (("content", "read_write"),)
    )
    for purpose, level in held:
        await create_access_grant(
            session,
            user=holder.user,
            guild=owner.guild,
            access_level=level,
            purpose=purpose,
        )
    return holder


async def test_who_lists_and_reads_the_guilds_initiatives(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """The default listing is navigation rather than authority: it is what the
    caller joined, for a guild admin exactly as for anyone else.
    ``scope=community`` is the guild-settings management listing: every
    initiative in the guild, for a guild admin only.

    A grantee holds no membership in the guild — the grant is what they
    navigate by, so the default listing stays the whole guild for its window,
    break-glass's content grant included, and the initiative and its roles are
    addressable by id. To an ordinary member of the guild outside it, a private
    initiative reads as absent, and one guild's listing never carries another's.
    """
    from app.testing.factories import create_guild

    owner = await acting_user(guild_role=CommunityRole.admin)
    theirs = await create_initiative(session, owner.guild, owner.user, name="Theirs")
    admin = await acting_user(
        guild_role=CommunityRole.admin, guild=owner.guild, initiative=True
    )
    member = await acting_user(
        guild_role=CommunityRole.member, guild=owner.guild, initiative=True
    )

    for caller in (admin, member):
        response = await client.get(caller.g("/initiatives"), headers=caller.headers)
        assert response.status_code == 200
        listed = {entry["name"] for entry in response.json()["items"]}
        assert caller.initiative.name in listed
        assert "Theirs" not in listed

    whole = await client.get(
        admin.g("/initiatives?scope=community"), headers=admin.headers
    )
    assert whole.status_code == 200, whole.text
    assert "Theirs" in {entry["name"] for entry in whole.json()["items"]}
    refused = await client.get(
        member.g("/initiatives?scope=community"), headers=member.headers
    )
    assert refused.status_code == 403, refused.text
    assert refused.json()["code"] == GuildMessages.COMMUNITY_ADMIN_REQUIRED

    base = owner.g(f"/initiatives/{theirs.id}")
    absent = await client.get(base, headers=member.headers)
    assert absent.status_code == 404, absent.text
    assert absent.json()["code"] == InitiativeMessages.NOT_FOUND

    for tier, level in (("support", "read"), ("operator", "read_write")):
        grantee = await acting_user(tier)
        await create_access_grant(
            session, user=grantee.user, guild=owner.guild, access_level=level
        )
        listing = await client.get(owner.g("/initiatives"), headers=grantee.headers)
        assert listing.status_code == 200, listing.text
        assert "Theirs" in {entry["name"] for entry in listing.json()["items"]}, tier
        if tier == "support":
            detail = await client.get(base, headers=grantee.headers)
            assert detail.status_code == 200, detail.text
            assert detail.json()["name"] == "Theirs"
            roles = await client.get(f"{base}/roles", headers=grantee.headers)
            assert roles.status_code == 200, roles.text
            assert "project_manager" in {role["name"] for role in roles.json()["items"]}

    # The owner is an admin of a second guild too. Ids are per-schema, so
    # Theirs's id may name an initiative of the other guild — but it never
    # resolves to Theirs there.
    guild2 = await create_guild(session)
    await create_guild_membership(
        session, user=owner.user, guild=guild2, role=CommunityRole.admin
    )
    await create_initiative(session, guild2, owner.user, name="Guild 2 Initiative")
    own = await client.get(owner.g("/initiatives"), headers=owner.headers)
    assert own.status_code == 200
    names = {entry["name"] for entry in own.json()["items"]}
    assert "Theirs" in names
    assert "Guild 2 Initiative" not in names
    crossed = await client.get(
        f"/api/v1/c/{guild2.id}/initiatives/{theirs.id}", headers=owner.headers
    )
    if crossed.status_code == 200:
        assert crossed.json()["name"] != "Theirs"
    else:
        assert crossed.status_code == 404


async def test_a_guild_admin_makes_files_and_removes_an_initiative_its_managers_edit(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """What an initiative answers to depends on what is being asked of it.

    Putting one in the guild, filing it away, or taking it out of the guild
    altogether is the guild's decision and takes a guild admin; editing what an
    initiative says is its managers' decision. A guild admin reaches every
    initiative in their guild without holding a membership row in it.

    Each write lands as given, and a join policy nobody mentioned settles on the
    closed one. The creator is its manager — the moderator role here, because
    the creator is a guild admin — and the read reports their role and the
    headcount rather than the roster. A guild's initiative names are unique,
    however the name arrives. An archived initiative stays in the guild
    listing: only the sidebar filters archived initiatives client-side, and the
    settings table has to keep seeing them.
    """
    owner, initiative = await _initiative_with_owner(session, acting_user)
    admin = await _caller(acting_user, "admin", owner, initiative)
    member = await _caller(acting_user, "member", owner, initiative)
    create = owner.g("/initiatives")
    url = owner.g(f"/initiatives/{initiative.id}")

    for actor in (owner, member):
        refused = await client.post(create, headers=actor.headers, json={"name": "X"})
        assert refused.status_code == 403, refused.text
        assert refused.json()["code"] == GuildMessages.COMMUNITY_ADMIN_REQUIRED
    for name, asked_for, expected_policy in (
        ("New Initiative", {}, "private"),
        ("Opened", {"join_policy": "open"}, "open"),
    ):
        response = await client.post(
            create,
            headers=admin.headers,
            json={
                "name": name,
                "description": "A test initiative",
                "color": "teal",
                **asked_for,
            },
        )
        assert response.status_code == 201, response.text
        data = response.json()
        assert data["name"] == name
        assert data["description"] == "A test initiative"
        assert data["color"] == "teal"
        assert data["join_policy"] == expected_policy
        assert "members" not in data
        assert (data["member_count"], data["role_display_name"]) == (1, "Moderator")
        rows = (await _roster(client, admin, data["id"]))["items"]
        assert [(row["user"]["id"], row["role_name"]) for row in rows] == [
            (admin.user.id, "moderator")
        ]
    taken = await client.post(
        create, headers=admin.headers, json={"name": "New Initiative"}
    )
    assert taken.status_code == 409
    assert taken.json()["code"] == InitiativeMessages.NAME_EXISTS

    refused = await client.patch(url, headers=member.headers, json={"name": "X"})
    assert refused.status_code == 403, refused.text
    assert refused.json()["code"] == InitiativeMessages.MANAGER_REQUIRED
    for actor, name in ((owner, "Updated Initiative"), (admin, "Renamed")):
        response = await client.patch(
            url,
            headers=actor.headers,
            json={"name": name, "description": f"{name} description"},
        )
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["name"] == name
        assert data["description"] == f"{name} description"
    taken = await client.patch(
        url, headers=admin.headers, json={"name": "New Initiative"}
    )
    assert taken.status_code == 409
    assert taken.json()["code"] == InitiativeMessages.NAME_EXISTS
    # A required field is omitted to keep it, never nulled.
    for field in ("name", "join_policy", "keep_content_in", "tools"):
        response = await client.patch(url, headers=owner.headers, json={field: None})
        assert response.status_code == 422, field

    fresh = await client.get(url, headers=admin.headers)
    assert fresh.status_code == 200
    assert fresh.json()["archived_at"] is None
    archive = owner.g(f"/archive/initiative/{initiative.id}")
    for actor in (owner, member):
        refused = await client.post(archive, headers=actor.headers)
        assert refused.status_code == 403, refused.text
        assert refused.json()["code"] == GuildMessages.COMMUNITY_ADMIN_REQUIRED
    archived = await client.post(archive, headers=admin.headers)
    assert archived.status_code == 200
    assert archived.json()["archived_at"] is not None
    listing = await client.get(
        admin.g("/initiatives?scope=community"), headers=admin.headers
    )
    assert listing.status_code == 200
    entry = next(i for i in listing.json()["items"] if i["id"] == initiative.id)
    assert entry["archived_at"] is not None
    unarchived = await client.post(
        owner.g(f"/unarchive/initiative/{initiative.id}"), headers=admin.headers
    )
    assert unarchived.status_code == 200
    assert unarchived.json()["archived_at"] is None

    for actor in (owner, member):
        refused = await client.delete(url, headers=actor.headers)
        assert refused.status_code == 403, refused.text
        assert refused.json()["code"] == GuildMessages.COMMUNITY_ADMIN_REQUIRED
    deleted = await client.delete(url, headers=admin.headers)
    assert deleted.status_code == 204, deleted.text


async def test_search_initiative_members_slim_and_filtered(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """The slim members search returns a UserSummary envelope and filters by
    name, with the same membership gate as the full roster. A near miss matches
    exactly as the guild's picker does, and ``user_id`` resolves a known
    selection over the same member set — a guild member outside the initiative
    is never resolved through it."""
    admin = await acting_user(guild_role=CommunityRole.admin)
    initiative = await create_initiative(
        session, admin.guild, admin.user, name="Search Initiative"
    )
    alice = await acting_user(
        guild_role=CommunityRole.member,
        guild=admin.guild,
        initiative=initiative,
        initiative_role="member",
        email="alice@example.com",
        username="moonwhisper",
    )
    bob = await acting_user(
        guild_role=CommunityRole.member,
        guild=admin.guild,
        initiative=initiative,
        initiative_role="member",
        email="bob@example.com",
    )

    # Unfiltered: slim envelope over every member (creator + 2).
    response = await client.get(
        admin.g(f"/initiatives/{initiative.id}/members/search"),
        headers=admin.headers,
    )
    assert response.status_code == 200
    body = response.json()
    assert body["total_count"] == 3
    assert set(body["items"][0].keys()) == {
        "id",
        "username",
        "discriminator",
        "display_name",
        "avatar_url",
        "status",
        "profile_decorations",
        "custom_status",
        "community_role",
    }
    # Asserted as a value, not only as a key: the schema leaves it unset, so a
    # key-set check passes just as happily on an endpoint that never fills it
    # in.
    by_id = {item["id"]: item for item in body["items"]}
    assert by_id[admin.user.id]["community_role"] == "admin"
    assert by_id[alice.user.id]["community_role"] == "member"
    assert by_id[bob.user.id]["community_role"] == "member"

    # Filtered by handle, which every guild has for every member.
    response = await client.get(
        admin.g(f"/initiatives/{initiative.id}/members/search"),
        headers=admin.headers,
        params={"search": "moon"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["total_count"] == 1
    assert body["items"][0]["username"] == "moonwhisper"

    response = await client.get(
        admin.g(f"/initiatives/{initiative.id}/members/search"),
        headers=admin.headers,
        params={"search": "moonwhsiper"},
    )
    assert alice.user.username in {u["username"] for u in response.json()["items"]}

    outsider = await acting_user(guild_role=CommunityRole.member, guild=admin.guild)
    response = await client.get(
        admin.g(f"/initiatives/{initiative.id}/members/search"),
        headers=admin.headers,
        params={"user_id": [alice.user.id, outsider.user.id]},
    )
    assert [item["id"] for item in response.json()["items"]] == [alice.user.id]

    # A term outside her handle finds nobody while she has no name here...
    response = await client.get(
        admin.g(f"/initiatives/{initiative.id}/members/search"),
        headers=admin.headers,
        params={"search": "Alice"},
    )
    assert response.json()["total_count"] == 0

    # ...and the display name she set here does: the search reaches exactly
    # what the guild renders.
    await create_guild_membership(
        session, user=alice.user, guild=admin.guild, display_name="Alice W"
    )
    response = await client.get(
        admin.g(f"/initiatives/{initiative.id}/members/search"),
        headers=admin.headers,
        params={"search": "Alice"},
    )
    assert response.json()["total_count"] == 1


async def test_the_members_search_lists_the_most_active_first_where_ranking_is_on(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """``sort=active`` lists first who changed the most in the initiative,
    counting people's own changes only, and then everybody else as the name
    order does. Somebody who asked not to be counted is not ranked; a search is
    nearest first; and a deployment that turned ranking off ranks nobody."""
    admin = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    alice, bob, carol = [
        await acting_user(
            guild_role=CommunityRole.member,
            guild=admin.guild,
            initiative=admin.initiative,
            initiative_role="member",
        )
        for _ in range(3)
    ]
    await route_session_to_guild(session, admin.guild.id)
    for who, install, times in (
        (bob, None, 3),
        (alice, None, 1),
        (carol, None, 2),
        (alice, 7, 5),
    ):
        for _ in range(times):
            session.add(
                EventOutbox(
                    txn_id=1,
                    actor_user_id=who.user.id,
                    actor_install_id=install,
                    initiative_id=admin.initiative.id,
                    resource_type="initiatives",
                    resource_id=admin.initiative.id,
                    action="updated",
                )
            )
    await session.commit()
    response = await client.patch(
        "/api/v1/me",
        json={"count_toward_engagement_ranking": False},
        headers=carol.headers,
    )
    assert response.status_code == 200, response.text

    async def listed(**params) -> list[int]:
        response = await client.get(
            admin.g(f"/initiatives/{admin.initiative.id}/members/search"),
            headers=admin.headers,
            params=params,
        )
        assert response.status_code == 200, response.text
        return [item["id"] for item in response.json()["items"]]

    by_name = await listed()
    rest = [i for i in by_name if i not in (bob.user.id, alice.user.id)]
    assert await listed(sort="active") == [bob.user.id, alice.user.id, *rest]
    assert await listed(sort="active", search="a") == await listed(search="a")

    await rules.put(session, "engagement_ranking_enabled", False)
    await session.commit()
    assert await listed(sort="active") == by_name


async def test_the_roster_answers_its_members_and_a_guild_admin_a_page_at_a_time(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """The roster names everyone in the initiative, to everyone in it.

    A guild admin reads it too, without ever having joined — the same
    guild-admin override every other initiative read honors, and what the
    assignee and linked-member pickers run on. To a plain guild member outside
    the (private) initiative it reads as absent. The slim search answers
    exactly as the full roster does.

    The roster is read a page at a time and can be narrowed to the managers or
    to who is here, each member saying how they appear, while the initiative
    list carries each one's headcount and the caller's own role instead of
    everyone's. A suspended member is in neither.
    """
    owner, initiative = await _initiative_with_owner(session, acting_user)
    insider = await _caller(acting_user, "member", owner, initiative)
    await acting_user(
        guild_role=CommunityRole.member,
        guild=owner.guild,
        initiative=initiative,
        initiative_role="member",
        status=UserStatus.suspended,
    )
    admin = await _caller(acting_user, "admin", owner, initiative)
    outsider = await acting_user(guild_role=CommunityRole.member, guild=owner.guild)

    for endpoint in ("/members", "/members/search"):
        path = owner.g(f"/initiatives/{initiative.id}{endpoint}")
        refused = await client.get(path, headers=outsider.headers)
        assert refused.status_code == 404, (endpoint, refused.text)
        assert refused.json()["code"] == InitiativeMessages.NOT_FOUND
        for actor in (insider, admin):
            response = await client.get(path, headers=actor.headers)
            assert response.status_code == 200, (endpoint, response.text)
            # The roster nests each person beside their role; the search is
            # people.
            rows = [row.get("user", row) for row in response.json()["items"]]
            # A roster names members by handle. An address is never a guild's
            # to hand out, so it is absent from the shape entirely.
            assert {row["username"] for row in rows} == {
                owner.user.username,
                insider.user.username,
            }, endpoint
            assert all("email" not in row for row in rows)

    first = await _roster(client, insider, initiative.id, page_size=1)
    managers = await _roster(client, insider, initiative.id, is_manager="true")
    others = await _roster(client, insider, initiative.id, is_manager="false")
    socket = open_account_socket(insider.user.id, chosen_presence=Presence.busy)
    try:
        here = await _roster(client, insider, initiative.id, online="true")
    finally:
        content_sockets.leave(socket)  # type: ignore[arg-type]
    listed = await client.get(insider.g("/initiatives"), headers=insider.headers)

    assert (first["total_count"], len(first["items"]), first["has_next"]) == (
        2,
        1,
        True,
    )
    assert [row["user"]["id"] for row in managers["items"]] == [owner.user.id]
    assert [row["user"]["id"] for row in others["items"]] == [insider.user.id]
    assert [(row["user"]["id"], row["presence"]) for row in here["items"]] == [
        (insider.user.id, "busy")
    ]
    assert {row["presence"] for row in first["items"]} == {"offline"}
    assert listed.status_code == 200, listed.text
    assert [
        (row["id"], row["member_count"], row["role_display_name"])
        for row in listed.json()["items"]
    ] == [(initiative.id, 2, "Member")]


async def test_a_manager_staffs_the_initiative_and_a_guild_admin_lands_on_a_manager_role(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Staffing an initiative is its managers' to do, from the guild's own
    members, and it never leaves the initiative without a manager.

    A member's row carries the role they actually hold — its own name, display
    name, and manager standing — for custom roles too, and the role list counts
    each role's holders.

    An invite naming a standard role for a guild admin still succeeds. A guild
    admin's standing already reaches every initiative, so their row carries a
    manager role — the invite settles that rather than refusing, which is what
    lets a project manager add an admin without first checking who is one.
    Asking for the manager role outright is honored as asked, for the
    manager-style features that read off it. A promotion to guild admin
    reaches the rows the person already held: only that path can bring them up
    to the manager role an admin's row carries.
    """
    from app.models.tenant.initiative import InitiativeRoleModel

    owner, initiative = await _initiative_with_owner(session, acting_user)
    insider = await _caller(acting_user, "member", owner, initiative)
    admin = await _caller(acting_user, "admin", owner, initiative)
    newcomer = await acting_user(guild_role=CommunityRole.member, guild=owner.guild)
    stranger = await acting_user()
    members = owner.g(f"/initiatives/{initiative.id}/members")
    await route_session_to_guild(session, owner.guild.id)
    role_ids = {
        role.name: role.id
        for role in (
            await session.exec(
                select(InitiativeRoleModel).where(
                    InitiativeRoleModel.initiative_id == initiative.id
                )
            )
        ).all()
    }

    async def role_names(actor) -> dict[int, str]:
        rows = (await _roster(client, actor, initiative.id))["items"]
        return {row["user"]["id"]: row["role_name"] for row in rows}

    refused = await client.post(
        members,
        headers=insider.headers,
        json={"user_id": newcomer.user.id, "role": "member"},
    )
    assert refused.status_code == 403, refused.text
    assert refused.json()["code"] == InitiativeMessages.MANAGER_REQUIRED
    added = await client.post(
        members,
        headers=owner.headers,
        json={"user_id": newcomer.user.id, "role": "member"},
    )
    assert added.status_code == 200, added.text
    assert newcomer.user.id in await role_names(owner)
    outside = await client.post(
        members,
        headers=owner.headers,
        json={"user_id": stranger.user.id, "role": "member"},
    )
    assert outside.status_code == 404
    assert outside.json()["code"] == "USER_NOT_IN_COMMUNITY"

    demoted = await client.patch(
        f"{members}/{owner.user.id}",
        headers=owner.headers,
        json={"role_id": role_ids["member"]},
    )
    assert demoted.status_code == 400
    assert demoted.json()["code"] == "INITIATIVE_MUST_HAVE_PM"

    leads = await client.post(
        owner.g(f"/initiatives/{initiative.id}/roles"),
        headers=owner.headers,
        json={"name": "leads", "display_name": "Leads", "is_manager": True},
    )
    assert leads.status_code == 201, leads.text
    moved = await client.patch(
        f"{members}/{insider.user.id}",
        headers=owner.headers,
        json={"role_id": leads.json()["id"]},
    )
    assert moved.status_code == 200, moved.text
    rows = (await _roster(client, owner, initiative.id))["items"]
    row = next(m for m in rows if m["user"]["id"] == insider.user.id)
    assert row["role_name"] == "leads"
    assert row["role_display_name"] == "Leads"
    assert row["is_manager"] is True
    roles = await client.get(
        owner.g(f"/initiatives/{initiative.id}/roles"), headers=owner.headers
    )
    assert roles.status_code == 200, roles.text
    counts = {r["name"]: r["member_count"] for r in roles.json()["items"]}
    # The owner on the manager role, the insider on leads, the newcomer on
    # member.
    assert (counts["leads"], counts["member"], sum(counts.values())) == (1, 1, 3)

    for inviter, asked_role, expected_role in (
        (admin, "member", "moderator"),
        (owner, None, "moderator"),
        (owner, "member", "moderator"),
        (admin, "project_manager", "project_manager"),
    ):
        target = await acting_user(guild_role=CommunityRole.admin, guild=owner.guild)
        payload: dict = {"user_id": target.user.id}
        if asked_role is not None:
            payload["role_id"] = role_ids[asked_role]
        response = await client.post(members, headers=inviter.headers, json=payload)
        assert response.status_code == 200, response.text
        got = (await role_names(inviter))[target.user.id]
        assert got == expected_role, (asked_role, got)

    promoted = await client.patch(
        f"/api/v1/communities/{owner.guild.id}/members/{newcomer.user.id}",
        headers=admin.headers,
        json={"role": "admin"},
    )
    assert promoted.status_code == 204, promoted.text
    await route_session_to_guild(session, owner.guild.id)
    membership = (
        await session.exec(
            select(InitiativeMember).where(
                InitiativeMember.initiative_id == initiative.id,
                InitiativeMember.user_id == newcomer.user.id,
            )
        )
    ).one()
    role = await initiatives_service.get_role_by_id(session, role_id=membership.role_id)
    assert role is not None and role.is_manager


async def test_removing_a_membership_ends_it_and_every_grant_naming_them(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """An initiative may be left with no manager until an admin appoints one.

    Ending a membership is not blocked by it being the last manager's; demoting
    the last manager, which edits a live membership rather than ending it,
    still is. Every grant naming the person in the initiative goes with it, on
    every tool, owner grants included.
    """
    owner, initiative = await _initiative_with_owner(session, acting_user)
    member = await _caller(acting_user, "member", owner, initiative)
    await enable_all_tools(session, initiative)
    for tool in Tool:
        row = await create_tool_entity(session, tool, initiative, owner.user)
        await create_resource_grant(session, row, user=member.user)

    for target, remaining_count in ((member, 1), (owner, 0)):
        response = await client.delete(
            owner.g(f"/initiatives/{initiative.id}/members/{target.user.id}"),
            headers=owner.headers,
        )
        # Nothing to answer with: whoever left a private initiative no longer
        # reads it.
        assert response.status_code == 204, response.text
        await route_session_to_guild(session, owner.guild.id)
        remaining = (
            await session.exec(
                select(InitiativeMember.user_id).where(
                    InitiativeMember.initiative_id == initiative.id
                )
            )
        ).all()
        assert len(remaining) == remaining_count
        levels = (
            await session.exec(
                select(ResourceGrant.level).where(
                    ResourceGrant.user_id == target.user.id
                )
            )
        ).all()
        assert levels == []


# ============================================================================
# Discovery: directory, self-join, join settings
# ============================================================================


async def test_the_directory_lists_what_is_joinable_and_the_callers_own(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Listing is opt-in: `private` appears only to its own members, archived
    never appears, and an outsider never reaches the directory at all.

    A guild admin's front page reads the same way — their authority over the
    guild is unchanged, the directory just stops standing in for it, and
    ``scope=community`` is where the whole guild is. The database hides a
    private initiative's row from anybody not in it; the directory leaves it
    off for the guild admin too, who reads every row.

    The directory doubles as the caller's own initiative list: a private
    initiative appears to its own members, listed ahead of the joinable ones,
    and each card carries the roster size and where the caller stands with it,
    on which role.
    """
    admin = await acting_user(guild_role=CommunityRole.admin)
    for name, policy in (
        ("Secret", "private"),
        ("Knockable", "request"),
        ("Anyone", "open"),
    ):
        await create_initiative(
            session, admin.guild, admin.user, name=name, join_policy=policy
        )
    await create_initiative(
        session,
        admin.guild,
        admin.user,
        name="Retired",
        join_policy="open",
        archived_at=datetime.now(UTC),
    )
    mine = await create_initiative(
        session, admin.guild, admin.user, name="Zebra Ours", join_policy="private"
    )
    member = await acting_user(
        guild_role=CommunityRole.member,
        guild=admin.guild,
        initiative=mine,
        initiative_role="member",
    )
    plain = await acting_user(guild_role=CommunityRole.member, guild=admin.guild)
    other_admin = await acting_user(guild_role=CommunityRole.admin, guild=admin.guild)
    outsider = await acting_user(guild_role=CommunityRole.member)
    directory = admin.g("/initiatives/directory")

    for caller in (plain, other_admin):
        response = await client.get(directory, headers=caller.headers)
        assert response.status_code == 200
        listed = {entry["name"]: entry for entry in response.json()["items"]}
        assert set(listed) == {"Knockable", "Anyone"}
        assert listed["Knockable"]["join_policy"] == "request"
        assert listed["Anyone"]["join_policy"] == "open"

    response = await client.get(directory, headers=member.headers)
    assert response.status_code == 200
    entries = response.json()["items"]
    # Membership outranks the alphabet: "Zebra Ours" leads despite sorting last.
    assert [entry["name"] for entry in entries] == [
        "Zebra Ours",
        "Anyone",
        "Knockable",
    ]
    assert entries[0]["join_policy"] == "private"
    # The creator (PM) plus the member who joined.
    assert entries[0]["member_count"] == 2
    assert entries[0]["is_member"] is True
    assert entries[0]["role_display_name"] == "Member"
    assert entries[0]["has_pending_request"] is False
    assert entries[1]["member_count"] == 1
    assert entries[1]["is_member"] is False
    assert entries[1]["role_display_name"] is None
    assert entries[1]["has_pending_request"] is False

    refused = await client.get(directory, headers=outsider.headers)
    assert refused.status_code == 403


async def test_each_door_answers_who_knocks_and_who_walks_in(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Who may leave a request at the door, who walks in, and on which role.

    A ``private`` initiative reads as absent to anybody not in it; ``open``
    answers "not by this route" to a knock, and ``request`` to a walk-in.
    There is one live request per door. A guild admin already reaches every
    initiative in their guild and may only ever hold a manager role in one, so
    there is nothing for them to ask; their sidebar is their memberships, so
    walking in is how they put an initiative in it, and they land on the
    moderator role their standing already carries. A grant reaches the guild
    for a window; a membership row has no end date.

    Self-join hands out the floor — the built-in member role, not managed by
    OIDC — and joining twice is a success rather than a second row. The join
    writes the membership row and ``initiative_access`` does the rest: content
    that 404'd before the join resolves after it, with no RLS change at all.
    """
    owner = await acting_user(guild_role=CommunityRole.admin)
    doors = {
        policy: await create_initiative(
            session, owner.guild, owner.user, name=f"Door {policy}", join_policy=policy
        )
        for policy in ("private", "open", "request")
    }
    project = await _project_shared_with_the_initiative(
        session, doors["open"], owner.user
    )
    guild_member = await _joiner(acting_user, session, "guild member", owner, None)
    guild_admin = await _joiner(acting_user, session, "guild admin", owner, None)
    in_open = await _joiner(
        acting_user, session, "existing member", owner, doors["open"]
    )
    in_request = await _joiner(
        acting_user, session, "existing member", owner, doors["request"]
    )
    grantee = await _joiner(acting_user, session, "grantee", owner, None)

    def door(policy: str, action: str) -> str:
        return owner.g(f"/initiatives/{doors[policy].id}/{action}")

    for actor, policy, status_code, detail in (
        (guild_member, "private", 404, InitiativeMessages.NOT_FOUND),
        (guild_member, "open", 403, InitiativeMessages.NOT_REQUESTABLE),
        (guild_member, "request", 201, None),
        (
            guild_member,
            "request",
            409,
            InitiativeMessages.JOIN_REQUEST_ALREADY_PENDING,
        ),
        (in_request, "request", 409, InitiativeMessages.ALREADY_A_MEMBER),
        (guild_admin, "request", 409, InitiativeMessages.GUILD_ADMIN_NEED_NOT_REQUEST),
        (grantee, "request", 403, InitiativeMessages.GRANT_CANNOT_MANAGE_MEMBERS),
    ):
        response = await client.post(
            door(policy, "join-requests"), headers=actor.headers, json={}
        )
        assert response.status_code == status_code, (policy, response.text)
        if detail is not None:
            assert response.json()["code"] == detail

    shared = owner.g(f"/projects/{project.id}")
    before = await client.get(shared, headers=guild_member.headers)
    assert before.status_code == 404

    for actor, policy, status_code, detail in (
        (guild_member, "private", 404, InitiativeMessages.NOT_FOUND),
        (guild_member, "request", 403, InitiativeMessages.NOT_JOINABLE),
        (grantee, "open", 403, InitiativeMessages.GRANT_CANNOT_MANAGE_MEMBERS),
    ):
        response = await client.post(door(policy, "join"), headers=actor.headers)
        assert response.status_code == status_code, (policy, response.text)
        assert response.json()["code"] == detail

    for actor, policy, role_name, is_manager in (
        (guild_member, "open", "member", False),
        (guild_admin, "private", "moderator", True),
        (guild_admin, "request", "moderator", True),
        (in_open, "open", "member", False),
    ):
        response = await client.post(door(policy, "join"), headers=actor.headers)
        assert response.status_code == 200, (policy, response.text)
        rows = [
            member
            for member in (await _roster(client, actor, doors[policy].id))["items"]
            if member["user"]["id"] == actor.user.id
        ]
        assert len(rows) == 1
        # The join answers with the joiner's own role on the initiative it
        # returns.
        assert response.json()["role_display_name"] == rows[0]["role_display_name"]
        assert rows[0]["role_name"] == role_name
        assert rows[0]["is_manager"] is is_manager
        assert rows[0]["oidc_managed"] is False

    after = await client.get(shared, headers=guild_member.headers)
    assert after.status_code == 200
    assert after.json()["name"] == "Shared work"


async def test_a_lost_insert_race_reads_back_the_winners_row(
    session: AsyncSession, acting_user, monkeypatch
):
    """Two overlapping joins, or knocks, both clear the lookup before either
    inserts, and the key then rejects the loser: it returns the winner's row
    (and, for a knock, reports the ordinary conflict), never a 500. Simulated
    by making that lookup miss once while the row already exists — the
    interleaving a live race produces, without racing the test.

    A decision is claimed before it is granted. The guard is the ``WHERE
    status = 'pending'`` on the write, not the check the caller did first — so
    a second answer matches no row and is refused, and nothing is granted
    behind it. That is what stops an approval creating a member that a
    simultaneous denial then records as refused. The two answers run
    sequentially: the claim never consults the caller's in-memory snapshot,
    only the row's committed state, so a stale pending snapshot and an
    already-settled row take the same path.
    """
    admin = await acting_user(guild_role=CommunityRole.admin)
    anyone = await create_initiative(
        session, admin.guild, admin.user, name="Anyone", join_policy="open"
    )
    knockable = await _requestable(session, admin, name="Knockable")
    member = await acting_user(guild_role=CommunityRole.member, guild=admin.guild)

    def miss_once(name: str) -> None:
        real_lookup = getattr(initiatives_service, name)
        calls = {"n": 0}

        async def lookup_misses_once(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                return None
            return await real_lookup(*args, **kwargs)

        monkeypatch.setattr(initiatives_service, name, lookup_misses_once)

    # The row the winning join already committed.
    joined = await initiatives_service.self_join(
        session, initiative=anyone, user_id=member.user.id
    )
    assert joined is not None
    miss_once("get_initiative_membership")
    membership = await initiatives_service.self_join(
        session, initiative=anyone, user_id=member.user.id
    )
    assert membership is not None
    assert membership.user_id == member.user.id
    rows = (
        await session.exec(
            select(InitiativeMember).where(
                InitiativeMember.initiative_id == anyone.id,
                InitiativeMember.user_id == member.user.id,
            )
        )
    ).all()
    assert len(rows) == 1

    request, created = await initiatives_service.create_join_request(
        session, initiative=knockable, user_id=member.user.id
    )
    assert created is True
    miss_once("get_pending_join_request")
    loser, created_again = await initiatives_service.create_join_request(
        session, initiative=knockable, user_id=member.user.id
    )
    assert created_again is False
    assert loser.id == request.id
    rows = (
        await session.exec(
            select(InitiativeJoinRequest).where(
                InitiativeJoinRequest.initiative_id == knockable.id,
                InitiativeJoinRequest.user_id == member.user.id,
            )
        )
    ).all()
    assert len(rows) == 1
    await session.commit()

    # The first manager settles it.
    await initiatives_service.resolve_join_request(
        session, request=request, resolver_id=admin.user.id, approved=False
    )
    await session.commit()
    # The second still holds the row it read while the request was pending.
    with pytest.raises(initiatives_service.JoinRequestAlreadyResolved):
        await initiatives_service.resolve_join_request(
            session, request=request, resolver_id=admin.user.id, approved=True
        )
    # The denial stands, and no membership was written behind it.
    assert request.status == "denied"
    assert (
        await initiatives_service.get_initiative_membership(
            session, initiative_id=knockable.id, user_id=member.user.id
        )
        is None
    )


async def test_the_join_settings_answer_each_caller_and_pairing(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """``join_policy`` travels with the ordinary update permission, so any
    manager may open or close the door.

    Auto-join enrols every new guild member, which shapes onboarding for the
    whole guild — a guild admin's to set, and only coherent on an open door, so
    that anyone who leaves can walk back in. The two settings move together or
    not at all: an edit that would leave them at odds is refused rather than
    quietly dropping one of them.
    """
    owner, initiative = await _initiative_with_owner(
        session, acting_user, join_policy="private", auto_join=False
    )
    admin = await _caller(acting_user, "admin", owner, initiative)
    member = await _caller(acting_user, "member", owner, initiative)
    url = owner.g(f"/initiatives/{initiative.id}")

    # Each step starts from where the one before it left the door.
    for actor, patch, status_code, expected in (
        (member, {"join_policy": "open"}, 403, InitiativeMessages.MANAGER_REQUIRED),
        (admin, {"auto_join": True}, 400, InitiativeMessages.AUTO_JOIN_REQUIRES_OPEN),
        (owner, {"join_policy": "open"}, 200, ("open", False)),
        (owner, {"auto_join": True}, 403, InitiativeMessages.AUTO_JOIN_ADMIN_ONLY),
        (admin, {"auto_join": True}, 200, ("open", True)),
        (
            admin,
            {"join_policy": "request"},
            400,
            InitiativeMessages.AUTO_JOIN_REQUIRES_OPEN,
        ),
        (
            admin,
            {"join_policy": "request", "auto_join": False},
            200,
            ("request", False),
        ),
    ):
        response = await client.patch(url, headers=actor.headers, json=patch)
        assert response.status_code == status_code, (patch, response.text)
        body = response.json()
        if isinstance(expected, str):
            assert body["code"] == expected, patch
        else:
            assert (body["join_policy"], body["auto_join"]) == expected


# ============================================================================
# Discovery: join requests
# ============================================================================


async def test_the_join_queue_is_read_and_answered_only_by_whoever_manages_it(
    client: AsyncClient, session: AsyncSession, acting_user, reading_as
):
    """Who asked to get in is manager business, and a guild admin's too — a
    non-manager member of the initiative has no more claim on it than the
    people waiting at it.

    The pending count rides the directory the guild home already loads, and
    only for whoever could open the queue — a bystander reads a flat zero
    rather than a headcount of their peers' knocking. A guild admin inside the
    initiative reads the badge whatever their membership row says, because
    answering is authority they hold as admin; one outside it is a bystander
    like anyone else. The person waiting sees their own request reflected back
    instead.

    Answering a request grants access, so it takes exactly the authority that
    adding a member by hand takes. A grant reaches a community for a window;
    the membership on the other side of an approval has no end date, so the
    two are never traded for each other — and holding the highest grant there
    is does not change that. A request id is only meaningful inside its own
    door.

    In the database, a request is read by whoever filed it and by the
    initiative's managers; another member of the community neither reads,
    answers nor files one in the requester's name.
    """
    from sqlalchemy import update
    from sqlalchemy.exc import DBAPIError

    owner, initiative, knocks = await _knocked_on(client, session, acting_user)
    asker, request_id = knocks[0]
    askers = {knocker.user.id for knocker, _ in knocks}
    plain = await _caller(acting_user, "member", owner, initiative)
    admin_outside = await _caller(acting_user, "admin", owner, initiative)
    admin_inside = await acting_user(
        guild_role=CommunityRole.admin,
        guild=owner.guild,
        initiative=initiative,
        initiative_role="member",
    )
    bystander = await acting_user(guild_role=CommunityRole.member, guild=owner.guild)
    queue = owner.g(f"/initiatives/{initiative.id}/join-requests")

    for actor in (owner, admin_outside):
        response = await client.get(queue, headers=actor.headers)
        assert response.status_code == 200, response.text
        assert {row["user"]["id"] for row in response.json()["items"]} == askers
    for actor in (plain, asker):
        response = await client.get(queue, headers=actor.headers)
        assert response.status_code == 403, response.text
        assert response.json()["code"] == InitiativeMessages.MANAGER_REQUIRED

    for actor, badge in (
        (owner, len(knocks)),
        (admin_inside, len(knocks)),
        (plain, 0),
        (admin_outside, 0),
        (asker, 0),
    ):
        response = await client.get(
            actor.g("/initiatives/directory"), headers=actor.headers
        )
        assert response.status_code == 200
        entry = next(e for e in response.json()["items"] if e["id"] == initiative.id)
        assert entry["pending_join_request_count"] == badge, actor.user.id
        assert entry["has_pending_request"] is (actor is asker)

    refusers = [(plain, InitiativeMessages.MANAGER_REQUIRED)]
    for kind in ("support grant", "operator grant", "break-glass"):
        holder = await _resolver(acting_user, session, kind, owner)
        refusers.append((holder, InitiativeMessages.GRANT_CANNOT_MANAGE_MEMBERS))
    for actor, detail in refusers:
        for action in ("approve", "deny"):
            response = await client.post(
                f"{queue}/{request_id}/{action}", headers=actor.headers
            )
            assert response.status_code == 403, (action, response.text)
            assert response.json()["code"] == detail
    other = await create_initiative(
        session, owner.guild, owner.user, name="Elsewhere", join_policy="request"
    )
    misplaced = await client.post(
        owner.g(f"/initiatives/{other.id}/join-requests/{request_id}/approve"),
        headers=owner.headers,
    )
    assert misplaced.status_code == 404
    assert misplaced.json()["code"] == "INITIATIVE_JOIN_REQUEST_NOT_FOUND"
    # The person knocking is still outside it.
    assert (
        await initiatives_service.get_initiative_membership(
            session, initiative_id=initiative.id, user_id=asker.user.id
        )
    ) is None

    for reader, expected in ((asker, [asker.user.id]), (owner, sorted(askers))):
        asking = await reading_as(reader.user.id, owner.guild.id)
        filed = (await asking.exec(select(InitiativeJoinRequest.user_id))).all()
        assert sorted(filed) == expected
    asking = await reading_as(bystander.user.id, owner.guild.id)
    assert (await asking.exec(select(InitiativeJoinRequest))).all() == []
    answered = await asking.exec(
        update(InitiativeJoinRequest).values(status="approved")
    )
    assert answered.rowcount == 0
    asking.add(
        InitiativeJoinRequest(
            initiative_id=initiative.id, user_id=asker.user.id, status="pending"
        )
    )
    with pytest.raises(DBAPIError, match="row-level security"):
        await asking.flush()


async def test_a_join_request_is_filed_denied_asked_again_and_approved(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """A guild member knocks and the row lands pending, granting nothing.

    A denial changes nothing about what the requester can see. Only a
    *pending* row blocks: a refusal is history, not a ban, and the second ask
    carries the first refusal for the manager to see — the queue carries who
    is asking and what they said, with the settled rows kept out of its default
    view and reachable by asking for them. An approval writes the membership
    row every way in writes, and ``initiative_access`` does the rest; it is
    answered once. A requester who got in another way while the request sat in
    the queue is absorbed: the row resolves and the call succeeds instead of
    colliding with the membership primary key.
    """
    manager = await acting_user(guild_role=CommunityRole.member)
    initiative = await _requestable(session, manager, name="Knockable")
    project = await _project_shared_with_the_initiative(
        session, initiative, manager.user
    )
    member = await acting_user(guild_role=CommunityRole.member, guild=manager.guild)
    late = await acting_user(guild_role=CommunityRole.member, guild=manager.guild)
    requests = manager.g(f"/initiatives/{initiative.id}/join-requests")
    shared = manager.g(f"/projects/{project.id}")

    async def membership_of(user_id: int):
        return await initiatives_service.get_initiative_membership(
            session, initiative_id=initiative.id, user_id=user_id
        )

    assert (await client.get(shared, headers=member.headers)).status_code == 404
    first = await client.post(
        requests, headers=member.headers, json={"message": "I'd like to help out"}
    )
    assert first.status_code == 201
    body = first.json()
    assert body["status"] == "pending"
    assert body["message"] == "I'd like to help out"
    assert body["user"]["id"] == member.user.id
    assert body["initiative_id"] == initiative.id
    assert body["resolved_at"] is None
    assert body["resolved_by"] is None
    assert body["prior_denials"] == 0
    assert await membership_of(member.user.id) is None

    denied = await client.post(f"{requests}/{body['id']}/deny", headers=manager.headers)
    assert denied.status_code == 200
    assert denied.json()["status"] == "denied"
    assert denied.json()["resolved_by"] == manager.user.id
    assert await membership_of(member.user.id) is None
    assert (await client.get(shared, headers=member.headers)).status_code == 404

    again = await client.post(
        requests, headers=member.headers, json={"message": "second try"}
    )
    assert again.status_code == 201
    assert again.json()["status"] == "pending"
    assert again.json()["prior_denials"] == 1

    response = await client.get(requests, headers=manager.headers)
    assert response.status_code == 200
    queue = response.json()["items"]
    # Pending only by default: the denied row is history, not a decision.
    assert len(queue) == 1
    assert queue[0]["status"] == "pending"
    assert queue[0]["message"] == "second try"
    assert queue[0]["user"]["id"] == member.user.id
    # The queue names who is asking the way this guild names anyone — by
    # handle, since they set no name here.
    assert queue[0]["user"]["username"] == member.user.username
    assert queue[0]["prior_denials"] == 1
    history = await client.get(f"{requests}?status=denied", headers=manager.headers)
    assert history.status_code == 200
    assert [row["status"] for row in history.json()["items"]] == ["denied"]

    approve = f"{requests}/{again.json()['id']}/approve"
    approved = await client.post(approve, headers=manager.headers)
    assert approved.status_code == 200, approved.text
    body = approved.json()
    assert body["status"] == "approved"
    assert body["resolved_by"] == manager.user.id
    assert body["resolved_at"] is not None
    membership = await membership_of(member.user.id)
    assert membership is not None
    await session.refresh(membership, ["role_ref"])
    assert membership.role_ref.name == "member"
    assert membership.role_ref.is_manager is False
    assert membership.oidc_provider_id is None
    after = await client.get(shared, headers=member.headers)
    assert after.status_code == 200
    assert after.json()["name"] == "Shared work"
    repeat = await client.post(approve, headers=manager.headers)
    assert repeat.status_code == 409
    assert repeat.json()["code"] == "INITIATIVE_JOIN_REQUEST_ALREADY_RESOLVED"

    waiting = await client.post(requests, headers=late.headers, json={})
    assert waiting.status_code == 201, waiting.text
    # Added by hand while the request waits.
    added = await client.post(
        manager.g(f"/initiatives/{initiative.id}/members"),
        headers=manager.headers,
        json={"user_id": late.user.id},
    )
    assert added.status_code == 200
    absorbed = await client.post(
        f"{requests}/{waiting.json()['id']}/approve", headers=manager.headers
    )
    assert absorbed.status_code == 200
    assert absorbed.json()["status"] == "approved"
    rows = (
        await session.exec(
            select(InitiativeMember).where(
                InitiativeMember.initiative_id == initiative.id,
                InitiativeMember.user_id == late.user.id,
            )
        )
    ).all()
    assert len(rows) == 1


async def test_a_knock_and_its_answer_reach_whoever_must_hear_on_both_channels(
    client: AsyncClient, session: AsyncSession, acting_user, monkeypatch
):
    """A knock is addressed to the people who can answer it, carrying who asked
    and what they wrote — the two things the decision rests on — but never any
    of the initiative's content. A non-manager member of the initiative is not
    on the hook for answering, so neither the bell nor the mail reaches them.

    The outcome goes back to the person who asked — and only to them.
    """
    monkeypatch.setattr(email_service, "email_configured", AsyncMock(return_value=True))

    manager = await acting_user(guild_role=CommunityRole.member)
    initiative = await _requestable(session, manager, name="Knockable")
    bystander = await acting_user(
        guild_role=CommunityRole.member,
        guild=manager.guild,
        initiative=initiative,
        initiative_role="member",
    )
    member = await acting_user(
        guild_role=CommunityRole.member,
        guild=manager.guild,
        username="ada",
        discriminator=1815,
    )
    member.membership.display_name = "Ada Lovelace"
    session.add(member.membership)
    await session.commit()
    other = await acting_user(guild_role=CommunityRole.member, guild=manager.guild)
    requests = manager.g(f"/initiatives/{initiative.id}/join-requests")

    response = await client.post(
        requests, headers=member.headers, json={"message": "I maintain the parser"}
    )
    assert response.status_code == 201

    notes = await _notifications_for(
        session, manager.user.id, NotificationType.initiative_join_requested
    )
    assert len(notes) == 1
    assert notes[0].data["initiative_id"] == initiative.id
    assert notes[0].data["requester_id"] == member.user.id
    # Both name her as the community she asked in names her.
    assert notes[0].data["requester_name"] == "Ada Lovelace"
    assert notes[0].data["request_id"] == response.json()["id"]
    # It was sent to be acted on, so it opens the queue rather than the
    # initiative's front page. Only managers ever receive one.
    assert notes[0].data["target_path"] == f"/i/{initiative.id}/settings/members"

    (mail,) = (await session.exec(select(EmailOutboxItem))).all()
    assert mail.user_id == manager.user.id
    # Waiting on a decision, so it is filed under the category for things
    # somebody has to act on.
    assert mail.category == NotificationCategory.approvals.value
    assert mail.guild_id == manager.guild.id
    assert mail.subject == "Request to join Knockable"
    assert "Ada Lovelace" in mail.body
    assert "I maintain the parser" in mail.body
    # Guild-scoped news, so the link carries the guild rather than being a bare
    # frontend path.
    assert mail.link is not None and f"community_id={manager.guild.id}" in mail.link

    assert (
        await _notifications_for(
            session, bystander.user.id, NotificationType.initiative_join_requested
        )
        == []
    )
    assert await _pending_mail_for(session, bystander.user.id) == []

    second = await client.post(requests, headers=other.headers, json={})
    assert second.status_code == 201
    # Only the answers from here on: the queue mail is out of the way.
    await drain_notices()
    queued = len((await session.exec(select(EmailOutboxItem))).all())

    answers = (
        (
            member,
            response.json()["id"],
            "approve",
            NotificationType.initiative_join_approved,
            "You've joined Knockable",
        ),
        (
            other,
            second.json()["id"],
            "deny",
            NotificationType.initiative_join_denied,
            "Request to join Knockable declined",
        ),
    )
    for _requester, request_id, action, _type, _subject in answers:
        resolved = await client.post(
            f"{requests}/{request_id}/{action}", headers=manager.headers
        )
        assert resolved.status_code == 200
    for requester, request_id, _action, expected_type, subject in answers:
        notes = await _notifications_for(session, requester.user.id, expected_type)
        assert len(notes) == 1
        assert notes[0].data["initiative_id"] == initiative.id
        assert "initiative_name" not in notes[0].data
        assert notes[0].data["request_id"] == request_id
        (mail,) = await _pending_mail_for(session, requester.user.id)
        # Being told the answer is membership news, not something to act on.
        assert mail.category == NotificationCategory.news.value
        assert mail.subject == subject
        assert mail.link is not None
        assert f"community_id={manager.guild.id}" in mail.link
    assert len((await session.exec(select(EmailOutboxItem))).all()) == queued + len(
        answers
    )


async def test_a_knock_lands_and_writes_its_mail_down_where_mail_can_go(
    client: AsyncClient, session: AsyncSession, acting_user, monkeypatch
):
    """Mail is best effort, and the bell is not.

    The manager's mail reaches the queue the worker drains, written on the
    guild-routed session the request is already holding — the path every
    notification email out of a community takes. A join request waits on the
    manager's decision, so it resolves under ``approvals`` — the category for
    things somebody has to act on — and a manager who turned that category's
    mail off still gets the in-app notification. So does one on a deployment
    with no SMTP at all, where nothing is written down for a worker that could
    never drain it. Two different gates: the preference is answered before the
    queue, the missing mail server by the queue itself.
    """
    can_send = True

    async def _email_configured(_session) -> bool:
        return can_send

    monkeypatch.setattr(email_service, "email_configured", _email_configured)

    member = await acting_user(guild_role=CommunityRole.member)
    mailed, opted_out, unsent = [
        await acting_user(guild_role=CommunityRole.member, guild=member.guild)
        for _ in range(3)
    ]
    await set_notification_prefs(
        session, opted_out.user, {"categories": {"approvals": {"email": False}}}
    )

    for manager, sendable, pending_mail in (
        (mailed, True, 1),
        (opted_out, True, 0),
        (unsent, False, 0),
    ):
        can_send = sendable
        initiative = await _requestable(
            session, manager, name=f"Knockable {manager.user.id}"
        )
        response = await client.post(
            member.g(f"/initiatives/{initiative.id}/join-requests"),
            headers=member.headers,
            json={"message": "I maintain the parser"},
        )
        assert response.status_code == 201, response.text
        assert len(await _pending_mail_for(session, manager.user.id)) == pending_mail
        notes = await _notifications_for(
            session, manager.user.id, NotificationType.initiative_join_requested
        )
        assert len(notes) == 1


async def test_a_communitys_defaults_stand_over_every_initiative(
    client: AsyncClient, acting_user, session: AsyncSession, monkeypatch
):
    """What a community's admins set for every initiative wins over each
    initiative's own, reaches its members' standing, is refused to its
    managers, and hands back the initiative's own value when cleared. Only an
    admin reads which initiatives have each one on of their own.

    Switching a tool off or changing what a role may do re-checks the open
    connections of the people it applies to once it commits; a community's
    default, every open connection in the community, on every process."""
    from app.api.v1.tenant_endpoints import initiatives as initiatives_routes

    admin = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    initiative_id = admin.initiative.id
    pm = await acting_user(
        guild_role=CommunityRole.member,
        guild=admin.guild,
        initiative=admin.initiative,
        initiative_role="project_manager",
    )
    member = await acting_user(
        guild_role=CommunityRole.member,
        guild=admin.guild,
        initiative=admin.initiative,
        initiative_role="member",
    )
    defaults_url = admin.g("/initiatives/defaults")
    initiative_url = pm.g(f"/initiatives/{initiative_id}")
    rechecked: list[set[int]] = []
    rechecked_guilds: list[int] = []

    async def _record(guild_id, user_ids):
        rechecked.append(set(user_ids))

    async def _record_guild(guild_id):
        rechecked_guilds.append(guild_id)

    monkeypatch.setattr(initiatives_routes.content_sockets, "refresh_users", _record)
    monkeypatch.setattr(
        initiatives_routes.content_sockets, "recheck_guild", _record_guild
    )
    own = await client.patch(
        initiative_url, headers=pm.headers, json={"tools": {"post": False}}
    )
    assert own.status_code == 200, own.text
    assert rechecked.pop() == {admin.user.id, pm.user.id, member.user.id}
    # A custom role that predates the community keeping initiatives to their
    # built-in roles.
    editors = await client.post(
        f"{initiative_url}/roles",
        headers=pm.headers,
        json={"name": "editors", "display_name": "Editors"},
    )
    assert editors.status_code == 201, editors.text
    roles = (await client.get(f"{initiative_url}/roles", headers=pm.headers)).json()[
        "items"
    ]
    member_role = next(r for r in roles if r["name"] == "member")
    hidden = await client.patch(
        f"{initiative_url}/roles/{member_role['id']}",
        headers=pm.headers,
        json={"permissions": {"posts_enabled": False}},
    )
    assert hidden.status_code == 200, hidden.text
    assert rechecked.pop() == {member.user.id}

    async def members_view() -> dict:
        seen = await client.get(
            member.g(f"/initiatives/{initiative_id}"), headers=member.headers
        )
        assert seen.status_code == 200, seen.text
        return seen.json()

    refused = await client.patch(
        defaults_url, headers=pm.headers, json={"tools": {"post": True}}
    )
    assert refused.status_code == 403
    assert refused.json()["code"] == InitiativeMessages.DEFAULTS_ADMIN_ONLY

    set_ = {
        "tools": {"post": True},
        "member_permissions": {"posts_enabled": True},
        "custom_roles": False,
    }
    no_own = {
        "own_tools": {},
        "own_member_permissions": {},
        "own_plugin_member_permissions": [],
        "plugin_member_permissions": [],
    }
    made = await client.patch(defaults_url, headers=admin.headers, json=set_)
    assert made.status_code == 200, made.text
    assert made.json() == {**set_, **no_own}
    assert rechecked_guilds == [admin.guild.id]
    read = await client.get(member.g("/initiatives/defaults"), headers=member.headers)
    assert read.json() == {**set_, **no_own}
    seen = await members_view()
    assert seen["tools"]["post"] is True
    assert Tool.post.value in seen["can"]["view"]

    switch = await client.patch(
        initiative_url, headers=pm.headers, json={"tools": {"post": False}}
    )
    assert switch.status_code == 409
    assert switch.json()["code"] == InitiativeMessages.SET_BY_COMMUNITY
    roles = (await client.get(f"{initiative_url}/roles", headers=pm.headers)).json()[
        "items"
    ]
    member_role = next(r for r in roles if r["name"] == "member")
    assert member_role["permissions"]["posts_enabled"] is True
    # Held to the members' answer while custom roles are off.
    assert (
        next(r for r in roles if r["name"] == "editors")["permissions"]["posts_enabled"]
        is True
    )
    permission = await client.patch(
        f"{initiative_url}/roles/{member_role['id']}",
        headers=pm.headers,
        json={"permissions": {"posts_enabled": False}},
    )
    assert permission.status_code == 409
    # The grid sends the whole map; the community's keys in it are not kept
    # as the role's own.
    other = await client.patch(
        f"{initiative_url}/roles/{member_role['id']}",
        headers=pm.headers,
        json={"permissions": {**member_role["permissions"], "create_files": True}},
    )
    assert other.status_code == 200, other.text
    added = await client.post(
        f"{initiative_url}/roles",
        headers=pm.headers,
        json={"name": "editors", "display_name": "Editors"},
    )
    assert added.status_code == 403
    assert added.json()["code"] == InitiativeMessages.CUSTOM_ROLES_OFF

    cleared = await client.patch(
        defaults_url,
        headers=admin.headers,
        json={
            "tools": {"post": None},
            "member_permissions": {"posts_enabled": None},
            "custom_roles": True,
        },
    )
    assert cleared.json() == {
        "tools": {},
        "member_permissions": {},
        "custom_roles": True,
        **no_own,
    }
    own_read = (await client.get(defaults_url, headers=admin.headers)).json()
    assert initiative_id not in own_read["own_tools"][Tool.post.value]
    assert initiative_id in own_read["own_tools"][Tool.project.value]
    assert initiative_id not in own_read["own_member_permissions"]["posts_enabled"]
    assert initiative_id in own_read["own_member_permissions"]["create_files"]
    seen = await members_view()
    assert seen["tools"]["post"] is False
    assert Tool.post.value not in seen["can"]["view"]
    roles = (await client.get(f"{initiative_url}/roles", headers=pm.headers)).json()[
        "items"
    ]
    member_role = next(r for r in roles if r["name"] == "member")
    assert member_role["permissions"]["posts_enabled"] is False
    assert member_role["permissions"]["create_files"] is True

    # A read with no standing (the system's own) takes the community's
    # switch from its row.
    await client.patch(
        defaults_url, headers=admin.headers, json={"tools": {"post": True}}
    )
    await route_session_to_guild(session, admin.guild.id)
    on = await session.scalar(
        select(Initiative.id).where(
            Initiative.id == initiative_id, tool_on_sql(Tool.post)
        )
    )
    assert on == initiative_id


async def test_a_role_holds_a_plug_in_s_permissions_as_it_holds_a_tool_s(
    client: AsyncClient, acting_user, session: AsyncSession
):
    """Each placed plug-in's initiative permissions are answered on the roles
    page: a manager holds every one, any other role takes the plug-in's
    default until its own answer says otherwise, and what the community sets
    for members stands over that. What the member's role holds is what opens
    the plug-in for them."""
    admin = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    initiative_id = admin.initiative.id
    plugin = await create_guild_plugin(
        session,
        admin.guild,
        admin.user,
        definition={
            "pages": [{"id": "board", "path": "/b", "scopes": ["initiative"]}],
            "permissions": [
                {"id": "prices", "level": "initiative", "name": {}, "members": True}
            ],
        },
    )
    await route_session_to_guild(session, admin.guild.id)
    await set_placed_initiatives(session, plugin, {initiative_id})
    await session.commit()
    member = await acting_user(
        guild_role=CommunityRole.member,
        guild=admin.guild,
        initiative=admin.initiative,
        initiative_role="member",
    )
    roles_url = admin.g(f"/initiatives/{initiative_id}/roles")
    defaults_url = admin.g("/initiatives/defaults")

    async def answers(name: str) -> dict[str, bool]:
        roles = (await client.get(roles_url, headers=admin.headers)).json()["items"]
        role = next(r for r in roles if r["name"] == name)
        return {a["permission"]: a["enabled"] for a in role["plugin_permissions"]}

    async def opens() -> list[int]:
        listed = (await client.get(member.g("/plugins"), headers=member.headers)).json()
        [item] = listed["items"]
        [board] = item["surface_access"]
        return board["openable_initiatives"]

    assert await answers("moderator") == {"use": True, "prices": True}
    assert await answers("member") == {"use": False, "prices": True}
    assert await opens() == []

    roles = (await client.get(roles_url, headers=admin.headers)).json()["items"]
    member_role = next(r for r in roles if r["name"] == "member")
    role_url = f"{roles_url}/{member_role['id']}"
    use = {"install_id": plugin.id, "permission": "use", "enabled": True}
    # The same answer twice is one answer.
    changed = await client.patch(
        role_url, headers=admin.headers, json={"plugin_permissions": [use, use]}
    )
    assert changed.status_code == 200, changed.text
    assert await answers("member") == {"use": True, "prices": True}
    assert await opens() == [initiative_id]
    # What a rule set for every initiative would change: where the members'
    # own role holds each one.
    own = (await client.get(defaults_url, headers=admin.headers)).json()
    assert own["own_plugin_member_permissions"] == [
        {"install_id": plugin.id, "permission": p, "initiative_ids": [initiative_id]}
        for p in ("use", "prices")
    ]
    unknown = await client.patch(
        role_url,
        headers=admin.headers,
        json={"plugin_permissions": [{**use, "permission": "costs"}]},
    )
    assert unknown.status_code == 422
    assert unknown.json()["code"] == GuildPluginMessages.PERMISSION_UNKNOWN

    # The community sets members' answer for every initiative.
    off = {**use, "enabled": False}
    made = await client.patch(
        defaults_url, headers=admin.headers, json={"plugin_member_permissions": [off]}
    )
    assert made.status_code == 200, made.text
    assert made.json()["plugin_member_permissions"] == [off]
    assert await answers("member") == {"use": False, "prices": True}
    assert await opens() == []
    refused = await client.patch(
        role_url, headers=admin.headers, json={"plugin_permissions": [use]}
    )
    assert refused.status_code == 409
    assert refused.json()["code"] == InitiativeMessages.SET_BY_COMMUNITY

    # Handed back, the role's own answer applies again.
    cleared = await client.patch(
        defaults_url,
        headers=admin.headers,
        json={"plugin_member_permissions": [{**use, "enabled": None}]},
    )
    assert cleared.json()["plugin_member_permissions"] == []
    assert await opens() == [initiative_id]


async def test_a_tool_plug_ins_switch_and_role_keys_are_a_tools(
    client: AsyncClient, acting_user, session: AsyncSession
):
    """A tool plug-in's tool is switched in an initiative, held by each role
    and set for every initiative by the community through the same fields as
    a built-in tool, by its kind; a kind the community does not have is
    refused."""
    admin = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    initiative_id = admin.initiative.id
    seat = await acting_user(guild=admin.guild, guild_role=CommunityRole.superadmin)
    await install_tool_plugin(client, session, seat, placements=[initiative_id])
    member = await acting_user(
        guild_role=CommunityRole.member,
        guild=admin.guild,
        initiative=admin.initiative,
        initiative_role="member",
    )
    kind = f"counter_group.{COUNTERS_UID.lower()}"
    view, create = f"{kind}:enabled", f"{kind}:create"
    initiative_url = admin.g(f"/initiatives/{initiative_id}")
    defaults_url = admin.g("/initiatives/defaults")

    async def members_view() -> dict:
        seen = await client.get(
            member.g(f"/initiatives/{initiative_id}"), headers=member.headers
        )
        assert seen.status_code == 200, seen.text
        return seen.json()

    async def member_role() -> dict:
        roles = await client.get(f"{initiative_url}/roles", headers=admin.headers)
        return next(r for r in roles.json()["items"] if r["name"] == "member")

    seen = await members_view()
    assert seen["tools"][kind] is True
    assert kind in seen["can"]["view"]
    assert kind not in seen["can"]["create"]
    role = await member_role()
    assert (role["permissions"][view], role["permissions"][create]) == (True, False)

    off = await client.patch(
        initiative_url, headers=admin.headers, json={"tools": {kind: False}}
    )
    assert off.status_code == 200, off.text
    assert off.json()["tools"][kind] is False
    assert kind not in (await members_view())["can"]["view"]
    await client.patch(
        initiative_url, headers=admin.headers, json={"tools": {kind: True}}
    )

    granted = await client.patch(
        f"{initiative_url}/roles/{role['id']}",
        headers=admin.headers,
        json={"permissions": {create: True}},
    )
    assert granted.status_code == 200, granted.text
    assert granted.json()["permissions"][create] is True
    assert kind in (await members_view())["can"]["create"]

    made = await client.patch(
        defaults_url,
        headers=admin.headers,
        json={"tools": {kind: False}, "member_permissions": {create: False}},
    )
    assert made.status_code == 200, made.text
    assert made.json()["tools"] == {kind: False}
    assert made.json()["member_permissions"] == {create: False}
    own = (await client.get(defaults_url, headers=admin.headers)).json()
    assert initiative_id in own["own_tools"][kind]
    assert initiative_id in own["own_member_permissions"][create]
    seen = await members_view()
    assert seen["tools"][kind] is False
    assert kind not in seen["can"]["view"]
    assert (await member_role())["permissions"][create] is False

    unknown = "nothing.here"
    for url, body in (
        (initiative_url, {"tools": {unknown: True}}),
        (f"{initiative_url}/roles/{role['id']}", {"permissions": {unknown: True}}),
        (
            f"{initiative_url}/roles",
            {"name": "e", "display_name": "E", "permissions": {unknown: True}},
        ),
        (defaults_url, {"tools": {unknown: True}}),
        (defaults_url, {"member_permissions": {unknown: True}}),
    ):
        method = client.post if url.endswith("/roles") else client.patch
        refused = await method(url, headers=admin.headers, json=body)
        assert refused.status_code == 422, (url, refused.text)
        assert refused.json()["code"] == InitiativeMessages.TOOL_UNKNOWN


async def _personal_key(session: AsyncSession, user) -> dict[str, str]:
    """Headers bearing a new personal API key of ``user``'s."""
    secret, _row = await api_keys_service.create_api_key(
        session, user=user, name="agent"
    )
    await session.commit()
    return {"Authorization": f"Bearer {secret}"}


async def test_an_initiative_closed_to_ai_is_absent_to_a_personal_key(
    client: AsyncClient, acting_user, session: AsyncSession
):
    """While the community holds ``restrictions``, the initiative's manager
    closes it to AI: a personal API key then reads it as absent while a
    session still reads it, and opening it again lets the key back in."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    key = await _personal_key(session, a.user)
    url = a.g(f"/initiatives/{a.initiative.id}")

    await guild_administration(session, a.guild, auth_options=[])
    read = (await client.get(url, headers=a.headers)).json()
    assert (read["allow_ai"], read["can"]["close_to_ai"]) == (True, False)
    refused = await client.patch(url, headers=a.headers, json={"allow_ai": False})
    assert refused.status_code == 404
    assert refused.json()["code"] == GuildMessages.COMMUNITY_AUTH_NOT_ENABLED

    await guild_administration(session, a.guild, auth_options=["restrictions"])
    read = (await client.get(url, headers=a.headers)).json()
    assert (read["allow_ai"], read["can"]["close_to_ai"]) == (True, True)
    assert (await client.get(url, headers=key)).status_code == 200

    closed = await client.patch(url, headers=a.headers, json={"allow_ai": False})
    assert closed.status_code == 200, closed.text
    assert closed.json()["allow_ai"] is False
    assert (await client.get(url, headers=key)).status_code == 404
    assert (await client.get(url, headers=a.headers)).status_code == 200
    # A call the MCP server forwards counts as AI, a session's included.
    forwarded = {**a.headers, AI_HEADER: "1"}
    assert (await client.get(url, headers=forwarded)).status_code == 404

    opened = await client.patch(url, headers=a.headers, json={"allow_ai": True})
    assert opened.status_code == 200, opened.text
    assert (await client.get(url, headers=key)).status_code == 200


async def test_a_community_lets_ai_reach_only_what_it_chose(
    client: AsyncClient, acting_user, session: AsyncSession
):
    """With AI off, a personal API key reaches nothing in the community and
    a session is untouched; with initiatives chosen, the key reaches those
    alone."""
    seat = await acting_user(guild_role=CommunityRole.superadmin, initiative=True)
    elsewhere = await create_initiative(
        session, seat.guild, seat.user, name="Elsewhere"
    )
    await guild_administration(session, seat.guild, auth_options=["restrictions"])
    key = await _personal_key(session, seat.user)
    settings_url = f"/api/v1/communities/{seat.guild.id}/auth-settings"

    off = await client.patch(
        settings_url, headers=seat.headers, json={"allow_ai": False}
    )
    assert off.status_code == 200, off.text
    refused = await client.get(seat.g("/initiatives"), headers=key)
    assert refused.status_code == 403
    assert refused.json()["code"] == GuildMessages.COMMUNITY_AI_REFUSED
    listed = await client.get(seat.g("/initiatives"), headers=seat.headers)
    assert {entry["id"] for entry in listed.json()["items"]} >= {
        seat.initiative.id,
        elsewhere.id,
    }

    chose = await client.patch(
        settings_url,
        headers=seat.headers,
        json={"allow_ai_initiatives": [seat.initiative.id]},
    )
    assert chose.status_code == 200, chose.text
    assert chose.json()["allow_ai_initiatives"] == [seat.initiative.id]
    listed = await client.get(seat.g("/initiatives"), headers=key)
    assert [entry["id"] for entry in listed.json()["items"]] == [seat.initiative.id]
    gone = await client.get(seat.g(f"/initiatives/{elsewhere.id}"), headers=key)
    assert gone.status_code == 404

    # Reads across communities enter it for AI while it chose an initiative,
    # and not once it chose none.
    async def entered_for_ai() -> bool:
        auth_context.reset(auth_context.AuthContext(ai=True))
        try:
            return seat.guild.id in await member_guild_names(session, seat.user.id)
        finally:
            auth_context.reset()

    assert await entered_for_ai()
    none = await client.patch(
        settings_url, headers=seat.headers, json={"allow_ai_initiatives": []}
    )
    assert none.status_code == 200, none.text
    assert not await entered_for_ai()
