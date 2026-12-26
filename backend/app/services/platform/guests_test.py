"""Guests: a membership row with an end. It admits its holder until then,
takes no seat, and only on the demo deployment carries a rung above ``guest``."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func
from sqlalchemy.exc import DBAPIError
from sqlmodel import col, select

from app.core.messages import GuildMessages
from app.core.tools import Tool
from app.db.request_context import SystemGuild
from app.db.session import clear_rls_context, set_rls_context
from app.models.platform.guild import (
    AdminSurface,
    CommunityRole,
    GuildInvite,
    GuildMembership,
)
from app.models.platform.notification import Notification, NotificationType
from app.models.platform.user_profile_view import MemberProfile
from app.models.tenant.custom_role import CustomRole, CustomRoleMember
from app.models.tenant.initiative import InitiativeMember
from app.models.tenant.invite_grant import InviteGrant
from app.models.tenant.resource_grant import ResourceAccessLevel, ResourceGrant
from app.schemas.platform.guild import CommunityInviteGrant
from app.services import cross_guild, sweep_timers
from app.services import permissions as permissions_service
from app.services.platform import app_settings as app_settings_service
from app.services.platform import guests, rules
from app.services.platform import guilds as guilds_service
from app.services.platform import people as people_service
from app.services.platform import users as users_service
from app.services.tenant import named_people
from app.testing import (
    create_guest,
    create_guild,
    create_guild_calendar,
    create_guild_membership,
    create_initiative,
    create_initiative_member,
    create_project,
    create_resource_grant,
    create_task,
    create_user,
    drain_notices,
    get_auth_headers,
    switch_tools,
)
from app.testing.routing import route_as

HOUR = timedelta(hours=1)


async def _platform(session, *, guests_enabled: bool = True, demo_mode: bool = False):
    row = await app_settings_service.ensure_settings_row(session)
    row.demo_mode = demo_mode
    session.add(row)
    await rules.put(session, "guests_enabled", guests_enabled)
    await session.commit()


async def test_a_guest_is_admitted_until_its_end_and_as_the_platform_allows(
    client, acting_user, session
):
    for guests_enabled, demo_mode, ends_in, admitted in (
        (True, True, HOUR, True),
        (True, True, -HOUR, False),
        # Guests are off on the platform.
        (False, True, HOUR, False),
        # A rung above guest, away from the demo deployment.
        (True, False, HOUR, False),
    ):
        case = (guests_enabled, demo_mode, ends_in)
        a = await acting_user(guild_role=CommunityRole.admin)
        await _platform(session, guests_enabled=guests_enabled, demo_mode=demo_mode)
        guest = await create_guest(
            session, a.guild, role=CommunityRole.superadmin, ends_in=ends_in
        )
        guild_id, guest_id = a.guild.id, guest.id

        response = await client.get(
            f"/api/v1/c/{guild_id}/initiatives", headers=get_auth_headers(guest)
        )
        holds_seat = (
            await session.exec(select(func.guild_superadmin(guild_id, guest_id)))
        ).one()

        assert response.status_code == (200 if admitted else 403), (
            case,
            response.text,
        )
        assert holds_seat is admitted, case


async def test_a_guest_takes_no_seat_and_is_named_only_where_content_is_shared(
    client, acting_user, session
):
    """Guests are not counted or on the roster; a picker scoped to content
    names one, they hold no community-wide reach, and a roster marks them."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    await _platform(session, demo_mode=True)
    await create_guest(session, a.guild, role=CommunityRole.admin)
    guest = await create_guest(session, a.guild)
    guild_id, guest_id = a.guild.id, guest.id

    listed = (
        await session.exec(
            users_service.guild_members(select(MemberProfile.id), guild_id=guild_id)
        )
    ).all()
    assert await guilds_service.count_members(session, guild_id=guild_id) == 1
    assert await guilds_service.count_members_by_guild(
        session, guild_ids=[guild_id]
    ) == {guild_id: 1}
    assert listed == [a.user.id]

    await create_initiative_member(session, a.initiative, guest)

    async def found(**params) -> set[int]:
        response = await client.get(
            a.g("/users/search"), params=params, headers=a.headers
        )
        assert response.status_code == 200, response.text
        return {row["id"] for row in response.json()["items"]}

    assert guest_id in await found(initiative_id=a.initiative.id)
    assert guest_id in await found(user_id=guest_id)
    assert guest_id not in await found()

    async def community_wide(headers) -> bool:
        response = await client.get("/api/v1/communities", headers=headers)
        return response.json()["items"][0]["can"]["community_wide"]

    roster = await client.get(
        a.g(f"/initiatives/{a.initiative.id}/members"), headers=a.headers
    )
    assert await community_wide(a.headers) is True
    assert await community_wide(get_auth_headers(guest)) is False
    marked = {m["user"]["id"]: m["guest_until"] for m in roster.json()["items"]}
    assert marked[guest_id] is not None and marked[a.user.id] is None


async def test_an_ended_guest_is_swept_away(acting_user, session, monkeypatch):
    """An ended guest leaves the community, and its departures sweep then
    takes them out of its initiatives."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    await _platform(session)
    ended = await create_guest(session, a.guild, ends_in=-HOUR)
    await create_initiative_member(session, a.initiative, ended)
    staying = await create_guest(session, a.guild)
    rejoined = await create_guest(session, a.guild, ends_in=-HOUR)
    guild_id, ended_id, staying_id = a.guild.id, ended.id, staying.id
    rejoined_id = rejoined.id
    # Found ended, then back as a member before the sweep reaches the guild.
    each_guild = guests.each_guild

    async def rejoin_first(visits, **kwargs):
        membership = (
            await session.exec(
                select(GuildMembership).where(
                    GuildMembership.guild_id == guild_id,
                    GuildMembership.user_id == rejoined_id,
                )
            )
        ).one()
        membership.role, membership.guest_until = CommunityRole.member, None
        session.add(membership)
        await session.commit()
        await each_guild(visits, **kwargs)

    monkeypatch.setattr(guests, "each_guild", rejoin_first)

    await guests.end_expired_guests()
    await sweep_timers.process_due_timers()

    session.expire_all()
    remaining = set(
        (
            await session.exec(
                select(GuildMembership.user_id).where(
                    GuildMembership.guild_id == guild_id
                )
            )
        ).all()
    )
    assert ended_id not in remaining
    assert {staying_id, rejoined_id} <= remaining
    await set_rls_context(session, SystemGuild(guild_id))
    assert (
        await session.exec(
            select(InitiativeMember).where(InitiativeMember.user_id == ended_id)
        )
    ).all() == []


async def test_boot_records_whether_this_is_the_demo(session):
    for demo_mode in (True, False):
        await app_settings_service.record_running_version(
            session, version="9.9.9", demo_mode=demo_mode
        )
        await session.commit()
        row = await app_settings_service.ensure_settings_row(session)
        assert row.demo_mode is demo_mode


async def test_a_guest_given_items_opens_them_but_not_their_initiatives_roster(
    client, acting_user, session
):
    """A shared task opens and its project is found across communities; its
    initiative opens without its roster, and the case stays closed."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    await _platform(session)
    task = await create_task(session, a.project)
    guest = await create_guest(session, a.guild)
    await create_resource_grant(session, a.project, user=guest)
    headers, project_id = get_auth_headers(guest), a.project.id
    initiative_id = a.initiative.id

    opened = await client.get(a.g(f"/tasks/{task.id}"), headers=headers)
    case = await client.get(a.g(f"/tasks/{task.id}/case"), headers=headers)
    mine = await client.get("/api/v1/me/projects", headers=headers)
    listed = await client.get(a.g("/initiatives"), headers=headers)
    initiative = await client.get(a.g(f"/initiatives/{initiative_id}"), headers=headers)
    roster = await client.get(
        a.g(f"/initiatives/{initiative_id}/members"), headers=headers
    )

    assert opened.status_code == 200, opened.text
    assert case.status_code == 404, case.text
    assert [p["id"] for p in mine.json()["items"]] == [project_id]
    assert [i["id"] for i in listed.json()["items"]] == [initiative_id]
    assert initiative.status_code == 200, initiative.text
    assert initiative.json()["can"]["roster"] is False
    assert initiative.json()["can"]["create"] == []
    assert roster.status_code == 403


async def test_a_guests_community_is_left_out_where_members_are_offered_more(
    client, acting_user, session
):
    a = await acting_user(guild_role=CommunityRole.admin)
    elsewhere = await acting_user(guild_role=CommunityRole.admin)
    await _platform(session)
    guest = await create_guest(session, a.guild)
    await create_guild_membership(session, user=guest, guild=elsewhere.guild)
    guild_id, elsewhere_id, guest_id = a.guild.id, elsewhere.guild.id, guest.id

    shared = await cross_guild.member_guild_ids(session, guest_id)
    offered = await cross_guild.member_guild_ids(session, guest_id, guests=False)
    people = await people_service.ordered_member_guilds(session, user_id=guest_id)

    assert shared == sorted([guild_id, elsewhere_id])
    assert offered == [elsewhere_id]
    assert [row[0] for row in people] == [elsewhere_id]


async def test_a_new_guest_waits_on_the_guest_cap_and_not_on_a_seat(session):
    for max_guests, ended, admitted in (
        (None, False, True),
        (2, False, True),
        (1, False, False),
        # A guest whose time ran out leaves room before the sweep removes them.
        (1, True, True),
        # The community takes no new guests.
        (0, False, False),
    ):
        case = (max_guests, ended)
        guild = await create_guild(session, max_users=1, max_guests=max_guests)
        await create_guild_membership(
            session, user=await create_user(session), guild=guild
        )
        await create_guest(session, guild, ends_in=-HOUR if ended else HOUR)
        newcomer = await create_user(session)
        guild_id, newcomer_id = guild.id, newcomer.id

        join = guilds_service.ensure_membership(
            session,
            guild_id=guild_id,
            user_id=newcomer_id,
            role=CommunityRole.guest,
            guest_until=datetime.now(UTC) + HOUR,
        )

        if admitted:
            membership = await join
            assert membership.guest_until is not None, case
            assert (
                await guilds_service.count_members(session, guild_id=guild_id) == 1
            ), case
        else:
            with pytest.raises(guilds_service.GuildCapacityError) as refused:
                await join
            assert refused.value.code == GuildMessages.COMMUNITY_GUEST_LIMIT_REACHED, (
                case
            )
            await session.rollback()


async def _heard(user_id: int) -> set[str]:
    from app.db.session import SystemSessionLocal

    await drain_notices()
    async with SystemSessionLocal() as system_session:
        rows = await system_session.exec(
            select(Notification.type).where(Notification.user_id == user_id)
        )
        return {str(kind) for kind in rows}


async def test_a_guest_given_an_item_hears_of_it_and_is_heard_there(
    client, acting_user, session
):
    await _platform(session)
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    member = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    await create_resource_grant(session, a.project, all_initiative_members=True)
    guest = await create_guest(session, a.guild)
    await create_resource_grant(session, a.project, user=guest)
    project_id, guest_id, member_id = a.project.id, guest.id, member.user.id
    username = member.user.username

    assigned = await client.post(
        a.g("/tasks"),
        headers=a.headers,
        json={"project_id": project_id, "title": "Review", "assignee_ids": [guest_id]},
    )
    assert assigned.status_code == 201, assigned.text
    posted = await client.post(
        a.g("/comments"),
        headers=get_auth_headers(guest),
        json={
            "subject_type": "task",
            "subject_id": assigned.json()["id"],
            "content": f"Done @[{username}]({member_id})",
        },
    )
    assert posted.status_code == 201, posted.text

    assert NotificationType.task_assignment.value in await _heard(guest_id)
    assert NotificationType.mention.value in await _heard(member_id)


async def test_a_guest_hears_of_an_item_only_while_it_reaches_it(acting_user, session):
    """A guest whose time ran out is not told, nor any guest while guests are
    off or the initiative has projects switched off; a share with the whole
    community is its members', not its guests'."""
    await _platform(session)
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    member = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    calendar = await create_guild_calendar(session, a.guild, a.user)
    current = await create_guest(session, a.guild)
    ended = await create_guest(session, a.guild, ends_in=-HOUR)
    for guest in (current, ended):
        await create_resource_grant(session, a.project, user=guest)
    project = named_people.Governing.of(Tool.project, a.project)
    everyone = named_people.Governing.of(Tool.calendar, calendar)
    guild_id, member_id = a.guild.id, member.user.id
    guest_ids = {current.id, ended.id}

    for guests_enabled, projects_on, heard in (
        (True, True, {current.id}),
        (False, True, set()),
        (True, False, set()),
    ):
        case = (guests_enabled, projects_on)
        await _platform(session, guests_enabled=guests_enabled)
        await switch_tools(session, a.initiative, {Tool.project: projects_on})
        await set_rls_context(session, SystemGuild(guild_id))
        told = await permissions_service.audience(session, Tool.project, [a.project])
        told_all = await permissions_service.audience(
            session, Tool.calendar, [calendar]
        )

        assert told.get(project.resource_id, set()) & guest_ids == heard, case
        assert (
            await named_people.readers(session, project, sorted(guest_ids)) == heard
        ), case
        assert told_all[everyone.resource_id] & (guest_ids | {member_id}) == {
            member_id
        }, case
        assert await named_people.readers(
            session, everyone, [*sorted(guest_ids), member_id]
        ) == {member_id}, case
        await session.commit()
        clear_rls_context(session)


def _days_from_now(until: datetime) -> float:
    return (until - datetime.now(UTC)) / timedelta(days=1)


async def test_a_guest_invite_makes_a_guest_for_the_shortest_limit(
    client, acting_user, session
):
    owner = await acting_user()
    seat = await acting_user(guild_role=CommunityRole.superadmin)
    joiner = await acting_user()
    guild_id = seat.guild.id
    await _platform(session, guests_enabled=False)

    off = await client.post(
        f"/api/v1/communities/{guild_id}/invites",
        json={"guest_days": 7},
        headers=seat.headers,
    )
    assert off.status_code == 403, off.text
    assert off.json()["code"] == GuildMessages.COMMUNITY_GUESTS_DISABLED

    platform = await client.patch(
        "/api/v1/settings/community",
        json={
            "community_directory_enabled": False,
            "guests_enabled": True,
            "max_guest_days": 20,
        },
        headers=owner.headers,
    )
    assert platform.json()["max_guest_days"] == 20, platform.text
    limited = await client.patch(
        f"/api/v1/communities/{guild_id}/auth-settings",
        json={"guest_max_days": 10},
        headers=seat.headers,
    )
    assert limited.json()["guest_max_days"] == 10, limited.text
    assert limited.json()["guest_max_days_by_platform"] == 20
    made = await client.post(
        f"/api/v1/communities/{guild_id}/invites",
        json={"guest_days": 30},
        headers=seat.headers,
    )
    assert made.json()["guest_days"] == 10, made.text
    status = await client.get(f"/api/v1/communities/invite/{made.json()['code']}")
    assert status.json()["guest_days"] == 10

    joined = await client.post(
        "/api/v1/communities/invite/accept",
        json={"code": made.json()["code"]},
        headers=joiner.headers,
    )

    assert joined.status_code == 200, joined.text
    membership = await guilds_service.get_membership(
        session, guild_id=guild_id, user_id=joiner.user.id
    )
    assert membership is not None and membership.role == CommunityRole.guest
    assert membership.guest_until is not None
    assert 9.9 < _days_from_now(membership.guest_until) <= 10


async def test_an_admin_lists_extends_and_makes_a_guest_a_member(
    client, acting_user, session
):
    a = await acting_user(guild_role=CommunityRole.admin)
    member = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    seat = await acting_user(guild_role=CommunityRole.superadmin, guild=a.guild)
    await _platform(session, guests_enabled=False)
    guest = await create_guest(session, a.guild)
    guild_id, guest_id = a.guild.id, guest.id
    guests_url = f"/api/v1/communities/{guild_id}/guests/{guest_id}"

    # Admins see their guests while guests are off.
    while_off = await client.get(
        a.g("/users"), params={"guests": True}, headers=a.headers
    )
    assert [row["id"] for row in while_off.json()["items"]] == [guest_id], (
        while_off.text
    )

    await _platform(session)
    # A guest's rung is not changed as a member role.
    rung = await client.patch(
        f"/api/v1/communities/{guild_id}/members/{guest_id}",
        json={"role": "member"},
        headers=seat.headers,
    )
    assert rung.status_code == 403
    assert rung.json()["code"] == GuildMessages.COMMUNITY_ROLE_NOT_ASSIGNABLE

    listed = await client.get(a.g("/users"), params={"guests": True}, headers=a.headers)
    refused = await client.get(
        a.g("/users"), params={"guests": True}, headers=member.headers
    )
    extended = await client.patch(guests_url, json={"days": 5}, headers=a.headers)
    extended_until = (
        await guilds_service.get_membership(
            session, guild_id=guild_id, user_id=guest_id
        )
    ).guest_until
    made_member = await client.post(f"{guests_url}/member", headers=a.headers)
    session.expire_all()
    after_joining = await guilds_service.get_membership(
        session, guild_id=guild_id, user_id=guest_id
    )

    assert [row["id"] for row in listed.json()["items"]] == [guest_id], listed.text
    assert listed.json()["items"][0]["guest_until"] is not None
    assert refused.status_code == 403
    assert extended.status_code == 204, extended.text
    assert extended_until is not None and 4.9 < _days_from_now(extended_until) <= 5
    assert made_member.status_code == 204, made_member.text
    assert after_joining is not None
    assert after_joining.guest_until is None
    assert after_joining.role == CommunityRole.member
    again = await client.patch(guests_url, json={"days": 5}, headers=a.headers)
    assert again.status_code == 404
    assert again.json()["code"] == GuildMessages.NOT_A_GUEST


async def test_bringing_back_an_ended_guest_takes_a_place(session):
    await _platform(session)
    for max_guests, brought_back in ((None, True), (1, False)):
        guild = await create_guild(session, max_guests=max_guests)
        ended = await create_guest(session, guild, ends_in=-HOUR)
        await create_guest(session, guild)
        admin_id, guild_id, ended_id = guild.created_by, guild.id, ended.id

        extend = guilds_service.extend_guest(
            session,
            guild_id=guild_id,
            user_id=ended_id,
            days=3,
            actor_user_id=admin_id,
        )

        if brought_back:
            assert (await extend).guest_until > datetime.now(UTC), max_guests
        else:
            with pytest.raises(guilds_service.GuildCapacityError):
                await extend


async def test_an_ended_guest_spends_no_invite_before_the_sweep(
    client, acting_user, session
):
    a = await acting_user(guild_role=CommunityRole.admin)
    await _platform(session)
    ended = await create_guest(session, a.guild, ends_in=-HOUR)
    invite, code = await guilds_service.create_guild_invite(
        session, guild_id=a.guild.id, created_by=a.user.id, guest_days=7
    )
    await session.commit()
    invite_id = invite.id

    response = await client.post(
        "/api/v1/communities/invite/accept",
        json={"code": code},
        headers=get_auth_headers(ended),
    )

    assert response.status_code == 409, response.text
    assert response.json()["code"] == GuildMessages.GUEST_TIME_ENDED
    session.expire_all()
    assert (await session.get(GuildInvite, invite_id)).uses == 0


async def test_a_guest_invite_gives_what_it_names_where_the_community_holds_it(
    client, acting_user, session
):
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    joined_whole = await create_initiative(session, a.guild, a.user)
    joiner = await acting_user()
    await _platform(session)
    ids = (a.guild.id, a.initiative.id, a.project.id, joined_whole.id)
    guild_id, initiative_id, project_id, whole_id = ids
    invites_url = f"/api/v1/communities/{guild_id}/invites"

    # A project named under an initiative that does not hold it is refused.
    mismatched = await client.post(
        invites_url,
        json={
            "guest_days": 7,
            "grants": [
                {
                    "initiative_id": whole_id,
                    "resource_type": "project",
                    "resource_id": project_id,
                    "level": "read",
                }
            ],
        },
        headers=a.headers,
    )
    assert mismatched.status_code == 404, mismatched.text
    assert mismatched.json()["code"] == GuildMessages.GUEST_GRANT_NOT_FOUND

    item = {
        "initiative_id": initiative_id,
        "resource_type": "project",
        "resource_id": project_id,
    }
    for body, code in (
        ({"guest_days": 7, "grants": [item]}, GuildMessages.INVITE_GRANT_INCOMPLETE),
        (
            {"grants": [{**item, "level": "read"}]},
            GuildMessages.INVITE_GRANT_WRONG_FOR_INVITE,
        ),
    ):
        refused = await client.post(invites_url, json=body, headers=a.headers)
        assert refused.status_code == 422, refused.text
        assert refused.json()["code"] == code

    made = await client.post(
        invites_url,
        json={
            "guest_days": 7,
            "grants": [
                {"initiative_id": whole_id},
                {
                    "initiative_id": initiative_id,
                    "resource_type": "project",
                    "resource_id": project_id,
                    "level": "write",
                },
            ],
        },
        headers=a.headers,
    )
    assert made.status_code == 201, made.text
    listed = await client.get(invites_url, headers=a.headers)
    assert len(listed.json()["items"][0]["grants"]) == 2

    joined = await client.post(
        "/api/v1/communities/invite/accept",
        json={"code": made.json()["code"]},
        headers=joiner.headers,
    )
    opened = await client.get(
        f"/api/v1/c/{guild_id}/projects/{project_id}", headers=joiner.headers
    )

    assert joined.status_code == 200, joined.text
    assert opened.status_code == 200, opened.text
    await set_rls_context(session, SystemGuild(guild_id))
    assert (
        await session.exec(
            select(InitiativeMember.initiative_id).where(
                InitiativeMember.user_id == joiner.user.id
            )
        )
    ).all() == [whole_id]
    assert (
        await session.exec(
            select(ResourceGrant.level).where(ResourceGrant.user_id == joiner.user.id)
        )
    ).all() == [ResourceAccessLevel.write]


async def test_a_guest_invite_gives_a_tool_plugins_row(client, acting_user, session):
    """An item a guest invite names may be a tool plug-in's row, shared as a
    built-in tool's is; a kind the community does not have names nothing."""
    from app.testing import add_counter, install_tool_plugin

    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    joiner = await acting_user()
    seat = await acting_user(guild=a.guild, guild_role=CommunityRole.superadmin)
    await install_tool_plugin(client, session, seat)
    tools, group, _counter = await add_counter(session, a.guild.id, a.initiative.id)
    kind = tools.installed[0].kind
    await _platform(session)

    async def invite(resource_type: str):
        return await client.post(
            f"/api/v1/communities/{a.guild.id}/invites",
            json={
                "guest_days": 7,
                "grants": [
                    {
                        "initiative_id": a.initiative.id,
                        "resource_type": resource_type,
                        "resource_id": group,
                        "level": "read",
                    }
                ],
            },
            headers=a.headers,
        )

    unknown = await invite(f"stranger.{'x' * 14}")
    assert unknown.status_code == 404, unknown.text
    assert unknown.json()["code"] == GuildMessages.GUEST_GRANT_NOT_FOUND
    made = await invite(kind)
    assert made.status_code == 201, made.text
    joined = await client.post(
        "/api/v1/communities/invite/accept",
        json={"code": made.json()["code"]},
        headers=joiner.headers,
    )
    assert joined.status_code == 200, joined.text
    await set_rls_context(session, SystemGuild(a.guild.id))
    assert (
        await session.exec(
            select(ResourceGrant.resource_type, ResourceGrant.resource_id).where(
                ResourceGrant.user_id == joiner.user.id
            )
        )
    ).all() == [(kind, group)]


async def test_what_an_invite_gives_is_its_administrations_alone(
    acting_user, session, role_session
):
    """The community's administrators read and write every row; a manager who
    makes invites only the whole of an initiative they manage; a manager who
    doesn't, none."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    manager = await acting_user(
        guild_role=CommunityRole.member, guild=a.guild, initiative=a.initiative
    )
    doors = await acting_user(
        guild_role=CommunityRole.member, guild=a.guild, initiative=a.initiative
    )
    other = await create_initiative(session, a.guild, a.user)
    await _platform(session)
    invite, _ = await guilds_service.create_guild_invite(
        session, guild_id=a.guild.id, created_by=a.user.id, guest_days=7
    )
    await set_rls_context(session, SystemGuild(a.guild.id))
    role = CustomRole(
        name="Doors",
        base_rung=CommunityRole.member.value,
        surfaces=[AdminSurface.invites.value],
    )
    session.add(role)
    await session.flush()
    session.add(CustomRoleMember(user_id=doors.user.id, role_id=role.id))
    own_id, other_id = a.initiative.id, other.id
    session.add_all(
        [
            InviteGrant(invite_id=invite.id, initiative_id=own_id),
            InviteGrant(invite_id=invite.id, initiative_id=other_id),
            InviteGrant(
                invite_id=invite.id,
                initiative_id=own_id,
                resource_type=Tool.project.value,
                resource_id=1,
                level=ResourceAccessLevel.read,
            ),
        ]
    )
    await session.commit()
    guild_id, invite_id = a.guild.id, invite.id

    async def routed(user_id: int):
        s = await role_session("app_user")
        await route_as(s, user_id=user_id, guild_id=guild_id)
        return s

    async def initiatives(s) -> list[int]:
        rows = await s.exec(select(InviteGrant))
        return sorted(row.initiative_id for row in rows.all())

    async def refused(s, grant: InviteGrant) -> None:
        s.add(grant)
        with pytest.raises(DBAPIError):
            await s.flush()
        await s.rollback()

    assert await initiatives(await routed(a.user.id)) == sorted(
        [own_id, own_id, other_id]
    )
    as_manager = await routed(manager.user.id)
    assert await initiatives(as_manager) == []
    await refused(as_manager, InviteGrant(invite_id=invite_id, initiative_id=own_id))

    as_doors = await routed(doors.user.id)
    assert await initiatives(as_doors) == [own_id]
    as_doors.add(InviteGrant(invite_id=invite_id, initiative_id=own_id))
    await as_doors.flush()
    await as_doors.rollback()
    await refused(as_doors, InviteGrant(invite_id=invite_id, initiative_id=other_id))
    await refused(
        as_doors,
        InviteGrant(
            invite_id=invite_id,
            initiative_id=own_id,
            resource_type=Tool.project.value,
            resource_id=1,
            level=ResourceAccessLevel.read,
        ),
    )


async def test_what_was_archived_since_an_invite_was_made_is_not_given(
    client, acting_user, session
):
    """An item archived since is skipped and the rest given; an invite naming
    an archived initiative can still be withdrawn."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    joiner = await acting_user()
    await _platform(session)
    guild_id, initiative_id, project_id = a.guild.id, a.initiative.id, a.project.id
    _, code = await guilds_service.create_guild_invite(
        session,
        guild_id=guild_id,
        created_by=a.user.id,
        guest_days=7,
        grants=[
            CommunityInviteGrant(initiative_id=initiative_id),
            CommunityInviteGrant(
                initiative_id=initiative_id,
                resource_type=Tool.project,
                resource_id=project_id,
                level="read",
            ),
        ],
    )
    withdrawable, _ = await guilds_service.create_guild_invite(
        session,
        guild_id=guild_id,
        created_by=a.user.id,
        guest_days=7,
        grants=[CommunityInviteGrant(initiative_id=initiative_id)],
    )
    withdrawable_id = withdrawable.id
    a.project.archived_at = datetime.now(UTC)
    session.add(a.project)
    await session.commit()

    joined = await client.post(
        "/api/v1/communities/invite/accept",
        json={"code": code},
        headers=joiner.headers,
    )
    assert joined.status_code == 200, joined.text

    a.initiative.archived_at = datetime.now(UTC)
    session.add(a.initiative)
    await session.commit()
    withdrawn = await client.delete(
        f"/api/v1/communities/{guild_id}/invites/{withdrawable_id}", headers=a.headers
    )
    assert withdrawn.status_code == 204, withdrawn.text
    joiner_id = joiner.user.id
    session.expire_all()
    assert await session.get(GuildInvite, withdrawable_id) is None

    await set_rls_context(session, SystemGuild(guild_id))
    assert (
        await session.exec(
            select(InitiativeMember.initiative_id).where(
                InitiativeMember.user_id == joiner_id
            )
        )
    ).all() == [initiative_id]
    assert (
        await session.exec(
            select(ResourceGrant.id).where(ResourceGrant.user_id == joiner_id)
        )
    ).all() == []


async def test_a_guest_given_only_an_item_keeps_no_grant_on_leaving(
    client, acting_user, session
):
    """Leaving, being removed and running out of time each take the guest's
    shares with them, an archived item's included."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    await _platform(session)
    archived = await create_project(session, a.initiative, a.user)
    leaves = await create_guest(session, a.guild)
    removed = await create_guest(session, a.guild)
    expires = await create_guest(session, a.guild, ends_in=-HOUR)
    for guest in (leaves, removed, expires):
        await create_resource_grant(session, a.project, user=guest)
        await create_resource_grant(session, archived, user=guest)
    archived.archived_at = datetime.now(UTC)
    session.add(archived)
    await session.commit()
    guild_id, leaves_id = a.guild.id, leaves.id
    guest_ids = [leaves.id, removed.id, expires.id]

    left = await client.delete(
        f"/api/v1/communities/{guild_id}/leave", headers=get_auth_headers(leaves)
    )
    assert left.status_code == 204, left.text
    gone = await client.delete(a.g(f"/users/{removed.id}"), headers=a.headers)
    assert gone.status_code == 204, gone.text
    await guests.end_expired_guests()
    await sweep_timers.process_due_timers()

    session.expire_all()
    assert (
        await guilds_service.get_membership(
            session, guild_id=guild_id, user_id=leaves_id
        )
        is None
    )
    await set_rls_context(session, SystemGuild(guild_id))
    assert (
        await session.exec(
            select(ResourceGrant.user_id).where(
                col(ResourceGrant.user_id).in_(guest_ids)
            )
        )
    ).all() == []
