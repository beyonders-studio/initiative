"""Tests for the calendar container endpoints — CRUD, sharing, and the
authorization gates (initiative isolation, role create gate, feature gate,
DAC levels, guild-admin override)."""

from datetime import timedelta

import icalendar
from httpx2 import AsyncClient
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.tools import Tool
from app.models.platform.api_key import UserApiKey
from app.models.platform.guild import AdminSurface, CommunityRole
from app.models.tenant.calendar_event import (
    CalendarEvent,
    CalendarEventAnswer,
    CalendarEventAttendee,
    RSVPStatus,
)
from app.models.tenant.custom_role import CustomRole, CustomRoleMember
from app.models.tenant.resource_grant import ResourceAccessLevel, ResourceGrant
from app.testing import (
    create_calendar,
    create_calendar_event,
    create_guild_calendar,
    create_guild_plugin,
    create_initiative,
    create_resource_grant,
    route_session_to_guild,
    strip_non_owner_grants,
    switch_tools,
)

CALENDAR_PLUGIN = {
    "plugin_kind": "tool_instance",
    "tool": "calendar",
    "default_name": "Community calendar",
}


async def _install_calendar_plugin(session, guild, creator):
    """The guild calendar plug-in, which is what holds a guild's calendars."""
    return await create_guild_plugin(
        session,
        guild,
        creator,
        definition=CALENDAR_PLUGIN,
        name="Community calendar",
        plugin_kind="tool_instance",
    )


async def _calendars_enabled(session: AsyncSession, initiative) -> None:
    await switch_tools(session, initiative, {Tool.calendar: True})


async def test_an_initiative_calendar_is_made_read_changed_and_deleted_by_its_gates(
    client: AsyncClient, acting_user, session
):
    """A PM creates a calendar: creator owner grant + the default
    all-initiative-members read grant; a plain member lacks the create
    permission. A guild member NOT in the initiative gets 404 (RLS hides the
    row), not 403. The list applies calendar sharing and spans initiatives, so
    it answers what has been shared with the reader, a guild admin included;
    naming the initiative asks about their standing in it. Rename needs write;
    delete is owner or guild admin, and the soft delete cascades to the
    calendar's events. The calendar switch off means 403 even for a guild
    admin."""
    pm = await acting_user(guild_role=CommunityRole.member, initiative=True)
    await _calendars_enabled(session, pm.initiative)
    reader = await acting_user(
        guild_role=CommunityRole.member,
        guild=pm.guild,
        initiative=pm.initiative,
        initiative_role="member",
    )
    outsider = await acting_user(guild_role=CommunityRole.member, guild=pm.guild)
    admin = await acting_user(guild_role=CommunityRole.admin, guild=pm.guild)

    forbidden = await client.post(
        reader.g("/calendars/"),
        headers=reader.headers,
        json={"name": "Forbidden", "initiative_id": pm.initiative.id},
    )
    assert forbidden.status_code == 403

    response = await client.post(
        pm.g("/calendars/"),
        headers=pm.headers,
        json={
            "name": "Raid Nights",
            "description": "Weekly schedule",
            "color": "#7c3aed",
            "initiative_id": pm.initiative.id,
        },
    )
    assert response.status_code == 201
    data = response.json()
    assert data["name"] == "Raid Nights"
    assert data["description"] == "Weekly schedule"
    assert data["color"] == "#7c3aed"
    assert data["initiative_id"] == pm.initiative.id
    assert data["created_by"] == pm.user.id
    assert data["can"]["delete"] is True
    grant_shapes = {
        (g["level"], g["all_initiative_members"], g["user_id"]) for g in data["grants"]
    }
    assert ("owner", False, pm.user.id) in grant_shapes
    assert ("read", True, None) in grant_shapes
    calendar_url = pm.g(f"/calendars/{data['id']}")
    read = await client.get(calendar_url, headers=pm.headers)
    assert read.status_code == 200
    assert read.json()["can"]["delete"] is True

    hidden = await client.get(calendar_url, headers=outsider.headers)
    assert hidden.status_code == 404

    secret = await create_calendar(session, pm.initiative, pm.user, name="Secret")
    await strip_non_owner_grants(session, secret, pm.user.id)
    member_list = await client.get(reader.g("/calendars/"), headers=reader.headers)
    assert member_list.status_code == 200
    member_names = {c["name"] for c in member_list.json()["items"]}
    assert "Raid Nights" in member_names
    assert secret.name not in member_names
    admin_list = await client.get(admin.g("/calendars/"), headers=admin.headers)
    assert secret.name not in {c["name"] for c in admin_list.json()["items"]}
    within = await client.get(
        admin.g(f"/calendars/?initiative_id={pm.initiative.id}"),
        headers=admin.headers,
    )
    assert within.status_code == 200, within.text
    assert {"Raid Nights", secret.name} <= {c["name"] for c in within.json()["items"]}

    # Rename needs write: the default all-members read grant is not enough.
    denied = await client.patch(
        calendar_url, headers=reader.headers, json={"name": "Hijacked"}
    )
    assert denied.status_code == 403
    renamed = await client.patch(
        calendar_url, headers=pm.headers, json={"name": "After", "color": "teal"}
    )
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "After"
    assert renamed.json()["color"] == "teal"
    # A name is omitted to keep it, never nulled; a null colour is none.
    response = await client.patch(calendar_url, headers=pm.headers, json={"name": None})
    assert response.status_code == 422
    assert "FIELD_CANNOT_BE_NULL" in response.text
    response = await client.patch(
        calendar_url, headers=pm.headers, json={"color": None}
    )
    assert response.json()["color"] is None

    doomed = await create_calendar(session, pm.initiative, pm.user, name="Doomed")
    event = await create_calendar_event(session, doomed, pm.user, title="Going too")
    # Upgrade the reader to write (still not owner).
    grants = await client.put(
        pm.g(f"/calendars/{doomed.id}/grants"),
        headers=pm.headers,
        json=[
            {"all_initiative_members": True, "level": "read"},
            {"user_id": reader.user.id, "level": "write"},
        ],
    )
    assert grants.status_code == 200
    denied = await client.delete(
        reader.g(f"/calendars/{doomed.id}"), headers=reader.headers
    )
    assert denied.status_code == 403
    deleted = await client.delete(pm.g(f"/calendars/{doomed.id}"), headers=pm.headers)
    assert deleted.status_code == 204
    gone = await client.get(pm.g(f"/calendars/{doomed.id}"), headers=pm.headers)
    assert gone.status_code == 404
    # The event is soft-deleted with its calendar.
    await route_session_to_guild(session, pm.guild.id)
    row = (
        await session.exec(
            select(CalendarEvent)
            .where(CalendarEvent.id == event.id)
            .execution_options(include_deleted=True)
        )
    ).one()
    assert row.deleted_at is not None
    # The guild admin deletes anyone's.
    response = await client.delete(
        admin.g(f"/calendars/{data['id']}"), headers=admin.headers
    )
    assert response.status_code == 204

    # The factory switches every tool on, so a test about one being OFF
    # turns it off.
    await switch_tools(session, pm.initiative, {Tool.calendar: False})
    too_soon = await client.post(
        admin.g("/calendars/"),
        headers=admin.headers,
        json={"name": "Too Soon", "initiative_id": pm.initiative.id},
    )
    assert too_soon.status_code == 403
    assert too_soon.json() == Tool.calendar.disabled().body


async def test_a_guild_calendar_is_the_admin_s_held_by_the_plugin_and_shared(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """No initiative means no initiative gate: a guild calendar is the guild
    admin's to make, and needs the calendar plug-in, whose install owns it.
    ``scope=community`` lists the guild's own and no initiative's, and grouped
    counts never count one. The admin decides who writes what a guild calendar
    holds, while changing the calendar itself stays theirs; a member whose
    custom role holds Community calendars makes and changes the community's
    calendars as an admin does, and reaches no initiative's. Guild scope clears
    the initiative gate, not the sharing one: an unshared guild calendar is
    refused rather than hidden."""
    admin = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    await _calendars_enabled(session, admin.initiative)
    member = await acting_user(guild_role=CommunityRole.member, guild=admin.guild)

    # Without the plug-in nothing reaches a guild calendar, so one is refused
    # rather than created where nothing links to it.
    no_plugin = await client.post(
        admin.g("/calendars/"), headers=admin.headers, json={"name": "Holidays"}
    )
    assert no_plugin.status_code == 403
    assert no_plugin.json()["detail"] == "COMMUNITY_PLUGIN_REQUIRED"

    plugin = await _install_calendar_plugin(session, admin.guild, admin.user)
    refused = await client.post(
        member.g("/calendars/"), headers=member.headers, json={"name": "Holidays"}
    )
    assert refused.status_code == 403
    assert refused.json()["detail"] == "COMMUNITY_ADMIN_REQUIRED"
    response = await client.post(
        admin.g("/calendars/"),
        headers=admin.headers,
        json={"name": "Holidays", "color": "#22c55e"},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["initiative_id"] is None
    assert body["can"]["delete"] is True

    await route_session_to_guild(session, admin.guild.id)
    grants = (
        await session.exec(
            select(ResourceGrant).where(
                ResourceGrant.resource_type == "calendar",
                ResourceGrant.resource_id == body["id"],
            )
        )
    ).all()
    # The install owns it, and the default sharing reads as the whole guild.
    assert {
        (g.plugin_install_id, g.user_id, str(g.level), g.all_initiative_members)
        for g in grants
    } == {(plugin.id, None, "owner", False), (None, None, "read", True)}
    assert all(g.initiative_id is None for g in grants)
    listed = await client.get(admin.g(f"/plugins/{plugin.id}"), headers=admin.headers)
    assert listed.json()["artifacts"] == [{"type": "calendar", "id": body["id"]}]

    await create_calendar(session, admin.initiative, admin.user, name="Team")
    community = await client.get(
        admin.g("/calendars/"), headers=admin.headers, params={"scope": "community"}
    )
    assert community.status_code == 200, community.text
    assert [c["id"] for c in community.json()["items"]] == [body["id"]]
    assert community.json()["total_count"] == 1
    every = await client.get(admin.g("/calendars/"), headers=admin.headers)
    assert sorted(c["name"] for c in every.json()["items"]) == ["Holidays", "Team"]
    scoped = await client.get(
        admin.g("/calendars/"),
        headers=admin.headers,
        params={"initiative_id": admin.initiative.id},
    )
    assert [c["name"] for c in scoped.json()["items"]] == ["Team"]
    counts = await client.get(
        admin.g("/tools/counts/by-initiative"), headers=admin.headers
    )
    assert counts.status_code == 200, counts.text
    assert counts.json()["counts"]["calendar"] == {str(admin.initiative.id): 1}

    held = await create_guild_calendar(session, admin.guild, admin.user, plugin=plugin)
    await create_resource_grant(
        session, held, level=ResourceAccessLevel.write, user=member.user
    )
    renamed = await client.patch(
        member.g(f"/calendars/{held.id}"),
        headers=member.headers,
        json={"name": "Mine now"},
    )
    assert renamed.status_code == 403
    assert renamed.json() == Tool.calendar.write_required().body
    archived = await client.post(
        member.g(f"/archive/calendar/{held.id}"), headers=member.headers
    )
    assert archived.status_code == 403
    event = await client.post(
        member.g("/calendar-events/"),
        headers=member.headers,
        json={
            "calendar_id": held.id,
            "title": "Club night",
            "start_at": "2026-07-01T19:00:00Z",
            "end_at": "2026-07-01T22:00:00Z",
            "all_day": False,
        },
    )
    assert event.status_code == 201, event.text

    owner = await acting_user(guild_role=CommunityRole.member, guild=admin.guild)
    private = await create_guild_calendar(
        session, admin.guild, owner.user, name="Mine", shared_with_everyone=False
    )
    listed = await client.get(
        member.g("/calendars/"), headers=member.headers, params={"scope": "community"}
    )
    assert listed.status_code == 200, listed.text
    assert private.id not in {c["id"] for c in listed.json()["items"]}
    assert (
        await client.get(member.g(f"/calendars/{private.id}"), headers=member.headers)
    ).status_code == 403

    unshared = await create_calendar(session, admin.initiative, admin.user)
    await strip_non_owner_grants(session, unshared, admin.user.id)
    holder = await acting_user(
        guild_role=CommunityRole.member,
        guild=admin.guild,
        initiative=admin.initiative,
        initiative_role="member",
    )
    await route_session_to_guild(session, admin.guild.id)
    role = CustomRole(
        name="Calendars",
        base_rung=CommunityRole.member.value,
        surfaces=[AdminSurface.community_calendars.value],
    )
    session.add(role)
    await session.flush()
    session.add(CustomRoleMember(user_id=holder.user.id, role_id=role.id))
    await session.commit()
    made = await client.post(
        holder.g("/calendars/"), headers=holder.headers, json={"name": "Feasts"}
    )
    assert made.status_code == 201, made.text
    calendar_id = made.json()["id"]
    event = await client.post(
        holder.g("/calendar-events/"),
        headers=holder.headers,
        json={
            "calendar_id": calendar_id,
            "title": "Midwinter",
            "start_at": "2026-12-21T19:00:00Z",
            "end_at": "2026-12-21T22:00:00Z",
            "all_day": False,
        },
    )
    assert event.status_code == 201, event.text
    renamed = await client.patch(
        holder.g(f"/calendars/{calendar_id}"),
        headers=holder.headers,
        json={"name": "Feast days"},
    )
    assert renamed.status_code == 200, renamed.text
    initiatives = await client.patch(
        holder.g(f"/calendars/{unshared.id}"),
        headers=holder.headers,
        json={"name": "Mine now"},
    )
    assert initiatives.status_code in (403, 404)


async def test_a_calendar_s_copy_carries_its_events_where_they_can_go(
    client: AsyncClient, acting_user, session
):
    """An occurrence changed on its own follows its series' copy, and an
    invitee comes along with their answer starting over; copied into another
    initiative, invitees who cannot read it there are let go. Copied beside
    itself, the community's calendar stays the community's, held by the
    plug-in that holds the source, whichever of the community's calendar
    plug-ins that is; naming an initiative copies it there instead."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    b = await acting_user(
        guild_role=CommunityRole.member, guild=a.guild, initiative=a.initiative
    )
    await _calendars_enabled(session, a.initiative)

    calendar = await create_calendar(session, a.initiative, a.user)
    weekly = await create_calendar_event(
        session, calendar, a.user, title="Standup", recurrence="RRULE:FREQ=WEEKLY"
    )
    week_two = weekly.start_at + timedelta(days=7)
    await create_calendar_event(
        session,
        calendar,
        a.user,
        title="Standup, moved",
        series_id=weekly.id,
        original_start=week_two,
        start_at=week_two + timedelta(hours=2),
        end_at=week_two + timedelta(hours=3),
        overridden_fields=["title", "start_at", "end_at"],
    )
    session.add(CalendarEventAttendee(calendar_event_id=weekly.id, user_id=a.user.id))
    session.add(
        CalendarEventAnswer(
            calendar_event_id=weekly.id,
            user_id=a.user.id,
            rsvp_status=RSVPStatus.accepted,
        )
    )
    await session.commit()

    response = await client.post(
        a.g(f"/calendars/{calendar.id}/duplicate"), headers=a.headers
    )
    assert response.status_code == 201, response.text
    await route_session_to_guild(session, a.guild.id)
    events = (
        await session.exec(
            select(CalendarEvent).where(
                CalendarEvent.calendar_id == response.json()["id"]
            )
        )
    ).all()
    (series,) = [e for e in events if e.series_id is None]
    (moved,) = [e for e in events if e.series_id is not None]
    assert (series.title, series.recurrence) == ("Standup", "RRULE:FREQ=WEEKLY")
    assert (moved.series_id, moved.title, moved.original_start) == (
        series.id,
        "Standup, moved",
        week_two,
    )
    invited = (
        await session.exec(
            select(CalendarEventAttendee.user_id).where(
                CalendarEventAttendee.calendar_event_id == series.id
            )
        )
    ).all()
    assert invited == [a.user.id]
    # The copy invites them again; what they answered was to the original.
    answered = await session.exec(
        select(CalendarEventAnswer).where(
            CalendarEventAnswer.calendar_event_id == series.id
        )
    )
    assert answered.all() == []

    elsewhere = await create_initiative(
        session, a.guild, a.user, tools={Tool.calendar: True}
    )
    both = await create_calendar(session, a.initiative, a.user)
    event = await create_calendar_event(session, both, a.user)
    session.add_all(
        CalendarEventAttendee(calendar_event_id=event.id, user_id=user.id)
        for user in (a.user, b.user)
    )
    await session.commit()
    response = await client.post(
        a.g(f"/calendars/{both.id}/duplicate"),
        headers=a.headers,
        json={"target_initiative_id": elsewhere.id},
    )
    assert response.status_code == 201, response.text
    await route_session_to_guild(session, a.guild.id)
    invited = (
        await session.exec(
            select(CalendarEventAttendee.user_id)
            .join(CalendarEvent)
            .where(CalendarEvent.calendar_id == response.json()["id"])
        )
    ).all()
    assert invited == [a.user.id]

    first = await _install_calendar_plugin(session, a.guild, a.user)
    plugin = await create_guild_plugin(
        session,
        a.guild,
        a.user,
        definition=CALENDAR_PLUGIN,
        name="Club calendar",
        plugin_kind="tool_instance",
        listing_uid="TESTAPP0000002",
    )
    holidays = await create_guild_calendar(
        session, a.guild, a.user, plugin=plugin, name="Holidays"
    )
    path = a.g(f"/calendars/{holidays.id}/duplicate")
    beside = await client.post(path, headers=a.headers)
    placed = await client.post(
        path, headers=a.headers, json={"target_initiative_id": a.initiative.id}
    )
    assert beside.status_code == 201, beside.text
    assert beside.json()["initiative_id"] is None
    assert beside.json()["name"] == "Holidays (Copy)"
    copy = {"type": "calendar", "id": beside.json()["id"]}
    held = await client.get(a.g(f"/plugins/{plugin.id}"), headers=a.headers)
    assert copy in held.json()["artifacts"]
    other = await client.get(a.g(f"/plugins/{first.id}"), headers=a.headers)
    assert copy not in other.json()["artifacts"]
    assert placed.status_code == 201, placed.text
    assert placed.json()["initiative_id"] == a.initiative.id


# ---------------------------------------------------------------------------
# Subscription feed
# ---------------------------------------------------------------------------


async def _feed_link(client: AsyncClient, actor, calendar) -> str:
    """A subscription link's token, made as the calendar page makes it."""
    created = await client.post(
        "/api/v1/me/api-keys",
        headers=actor.headers,
        json={
            "name": calendar.name,
            "community_id": actor.guild.id,
            "resource_type": "calendar",
            "resource_id": calendar.id,
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["api_key"]["read_only"] is True
    return created.json()["secret"]


def _feed(actor, calendar_id: int, token: str) -> str:
    return actor.g(f"/calendars/{calendar_id}/feed.ics") + f"?token={token}"


async def _member_with_calendar(session, acting_user):
    """An admin's calendar, shared with the initiative, one event on it, and a
    member who reads it."""
    admin = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    member = await acting_user(
        guild_role=CommunityRole.member,
        guild=admin.guild,
        initiative=admin.initiative,
        initiative_role="member",
    )
    await _calendars_enabled(session, admin.initiative)
    calendar = await create_calendar(session, admin.initiative, admin.user)
    await create_calendar_event(session, calendar, admin.user, title="Standup")
    return admin, member, calendar


async def test_a_feed_link_serves_its_calendar_while_its_reader_may_read_it(
    client: AsyncClient, acting_user, session
):
    """A link serves the calendar it names and nothing else, and a new link
    replaces the old. On every fetch it follows the reader's access: kept in,
    no longer shared, out of the community (and the link gone with them)."""
    admin, member, calendar = await _member_with_calendar(session, acting_user)
    other = await create_calendar(session, admin.initiative, admin.user)
    token = await _feed_link(client, member, calendar)
    member.user.timezone = "Europe/London"
    session.add(member.user)
    await session.commit()

    served = await client.get(_feed(member, calendar.id, token))
    assert served.status_code == 200, served.text
    assert served.headers["content-type"].startswith("text/calendar")
    assert "SUMMARY:Standup" in served.text
    # Named with its initiative, and listed in the subscriber's zone.
    feed = icalendar.Calendar.from_ical(served.text)
    assert feed.calendar_name == f"{calendar.name} · {admin.initiative.name}"
    assert feed["X-WR-TIMEZONE"] == "Europe/London"
    unchanged = await client.get(
        _feed(member, calendar.id, token),
        headers={"If-None-Match": f'"other", W/{served.headers["ETag"]}'},
    )
    assert unchanged.status_code == 304

    # The calendar it names, by its feed, and nothing else: not another
    # calendar's feed, not the same id in another community, and not the API.
    elsewhere = f"/api/v1/c/{admin.guild.id + 1}/calendars/{calendar.id}/feed.ics"
    for refused in (
        await client.get(_feed(member, other.id, token)),
        await client.get(f"{elsewhere}?token={token}"),
        await client.get(
            member.g(f"/calendars/{calendar.id}"),
            headers={"Authorization": f"Bearer {token}"},
        ),
    ):
        assert refused.status_code == 403
        assert refused.json()["detail"] == "USER_API_KEY_RESOURCE_ONLY"

    # A key that names no calendar is not a feed link.
    plain = await client.post(
        "/api/v1/me/api-keys", headers=admin.headers, json={"name": "k"}
    )
    assert (
        await client.get(_feed(admin, calendar.id, plain.json()["secret"]))
    ).status_code == 403

    # A new link replaces the old one.
    token_again = await _feed_link(client, member, calendar)
    assert (await client.get(_feed(member, calendar.id, token))).status_code == 401
    admin_token = await _feed_link(client, admin, calendar)

    # Kept in: refused, as the calendar page's export is.
    admin.initiative.keep_content_in = True
    session.add(admin.initiative)
    await session.commit()
    kept = await client.get(_feed(admin, calendar.id, admin_token))
    assert kept.status_code == 403
    assert kept.json()["detail"] == "INITIATIVE_CONTENT_KEPT_IN"
    admin.initiative.keep_content_in = False
    session.add(admin.initiative)
    await session.commit()

    # No longer shared with them.
    await strip_non_owner_grants(session, calendar, admin.user.id)
    assert (
        await client.get(_feed(member, calendar.id, token_again))
    ).status_code == 403

    # Out of the community: refused, and the link is gone with them.
    removed = await client.delete(
        admin.g(f"/users/{member.user.id}"), headers=admin.headers
    )
    assert removed.status_code == 204, removed.text
    assert (
        await client.get(_feed(member, calendar.id, token_again))
    ).status_code == 401
    assert (
        await session.exec(
            select(UserApiKey).where(UserApiKey.user_id == member.user.id)
        )
    ).all() == []


async def test_a_feeds_rate_limit_counts_each_person(
    client: AsyncClient, acting_user, session, rate_limit_of_one_per_minute
):
    """Calendar apps fetch from a few addresses of their own, so the limit
    counts the person a link names rather than the address asking."""
    admin, member, calendar = await _member_with_calendar(session, acting_user)
    token = await _feed_link(client, member, calendar)
    admin_token = await _feed_link(client, admin, calendar)

    for _ in range(30):
        assert (await client.get(_feed(member, calendar.id, token))).status_code == 200
    assert (await client.get(_feed(member, calendar.id, token))).status_code == 429
    assert (await client.get(_feed(admin, calendar.id, admin_token))).status_code == 200
