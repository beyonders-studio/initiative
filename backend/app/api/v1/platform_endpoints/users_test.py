"""
Integration tests for user endpoints.

Tests the user API endpoints at /api/v1/users including:
- Getting current user info
- Listing users in a guild
- Updating user profile
- User deletion
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text, update
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.profile_decorations import SHIPPED_DECORATIONS
from app.db.query import MAX_ID_FILTER_VALUES
from app.models.platform.guild import CommunityRole, GuildMembership
from app.models.platform.user import Presence, User, UserStatus
from app.models.platform.user_decoration import UserDecoration
from app.models.platform.user_dm_settings import DmPolicy
from app.models.platform.user_passkey import UserPasskey
from app.models.tenant.batched_notice import BatchedNotice, BatchedNoticeKind
from app.schemas.platform.user import STATUS_TEXT_MAX_LENGTH
from app.schemas.tenant.brand import ThemeColors
from app.services.content_sockets import sockets as content_sockets
from app.services.marketplace import catalog as marketplace_catalog
from app.services.marketplace.builtin import load_builtin_manifests
from app.services.platform import profile_decorations as profile_decorations_service
from app.services.platform import rules
from app.testing import route_as
from app.testing.factories import (
    create_federated_identity,
    create_guild,
    create_guild_membership,
    create_initiative,
    create_marketplace_listing,
    create_profile_pack,
    create_project,
    create_task,
    create_user,
    signed_in_headers,
)
from app.testing.sockets import (
    FakeWebSocket,
    open_account_socket,
    watch_events_bus,
)

#: Every test here drives the API through the real app and a real database.


PROFILE_URL = "/api/v1/users/{handle}/profile"


def _profile_url(user: User) -> str:
    return PROFILE_URL.format(handle=f"{user.username}{user.discriminator:04d}")


#: A theme as a person keeps it, in the form the server writes it back.
_THEME = {
    "name": "Ours",
    "colors": ThemeColors.model_validate(
        {"primary": "#112233", "secondary": "#445566", "accent": "#778899"}
    ).model_dump(),
    "fonts": {"heading": "Georgia", "body": "Verdana"},
}


async def test_the_users_router_answers_only_to_the_standing_it_asks_for(
    client, session, acting_user, monkeypatch
):
    """Every read of a person needs a signed-in account, and a deactivated
    account is turned away. A route answers 403 to a caller without the
    standing it asks for: an account in no guild, a member of another guild,
    and a plain member on a guild admin's route.

    A guild admin removes a member the way leaving removes them: billing hears
    of it, the member's account stream is told their memberships changed, and
    their contact channels are re-tested. The member's platform role plays no
    part: here they are the platform owner."""
    from app.services.platform import account_stream
    from app.services.platform import contact_grants as contact_grants_service
    from app.testing.billing_boundary import change_rows
    from app.testing.billing_managed import billing_manages_plans

    for path in ("/api/v1/me", "/api/v1/users/nobody0001/profile"):
        assert (await client.get(path)).status_code == 401, path

    deactivated = await acting_user(status=UserStatus.deactivated)
    response = await client.get("/api/v1/me", headers=deactivated.headers)
    assert response.status_code == 400
    assert "inactive" in response.json()["code"].lower()

    admin = await acting_user(guild_role=CommunityRole.admin)
    stranger = await acting_user()  # a platform owner, in no guild
    elsewhere = await acting_user(guild_role=CommunityRole.member)
    member = await acting_user(guild_role=CommunityRole.member, guild=admin.guild)
    target = await acting_user(
        "owner", guild_role=CommunityRole.member, guild=admin.guild
    )
    guild_id, target_id = admin.guild.id, target.user.id

    for method, path, caller, detail in (
        ("GET", "/users/search", stranger, None),
        ("GET", "/users/roster", stranger, None),
        ("GET", "/initiatives", elsewhere, "COMMUNITY_ACCESS_DENIED"),
        ("GET", "/users/export.csv", member, None),
        ("DELETE", f"/users/{target_id}", member, None),
    ):
        response = await client.request(method, admin.g(path), headers=caller.headers)
        assert response.status_code == 403, (method, path)
        if detail is not None:
            assert response.json()["code"] == detail

    signalled: list[tuple[int | None, str]] = []
    swept: list[int | None] = []
    monkeypatch.setattr(
        account_stream,
        "queue_account_signal",
        lambda _session, user_id, action="changed": signalled.append((user_id, action)),
    )
    monkeypatch.setattr(
        contact_grants_service,
        "queue_stale_grant_sweep",
        lambda _session, user_id: swept.append(user_id),
    )

    async with billing_manages_plans(session):
        response = await client.delete(
            admin.g(f"/users/{target_id}"), headers=admin.headers
        )
        assert response.status_code == 204
        session.expire_all()
        assert await session.get(GuildMembership, (guild_id, target_id)) is None
        # Billing is told the count changed; it is counted when served.
        assert await change_rows(session, guild_id, kinds=("community.members",)) == [
            ("community.members", {})
        ]
    assert signalled == [(target_id, "membership")]
    assert swept == [target_id]


async def test_an_account_reads_and_changes_its_own_settings(
    client, session, acting_user
):
    """The account read answers with the account's own details and a default
    for each preference; each option round-trips through PATCH /me, and a
    write that leaves the field out keeps it as it was. A timezone the library
    doesn't know, a weekday past Saturday, and a value no option is named are
    refused. The address does not change through PATCH /me, and an older
    client that still sends an account name is not refused; the name has
    nowhere to go.

    /me carries sign_in_provider_ids — the providers the prompt to prove it
    is you offers. PATCH /me reads the caller's own identity links on their
    platform tier and carries the answer back, for an empty update and a real
    one."""
    a = await acting_user(email="test@example.com")
    linked = await acting_user()
    provider_id = (await create_federated_identity(session, linked.user)).provider_id

    preferences = [
        ("time_format", "system", ("12", "system", "24")),
        ("units", "auto", ("metric", "imperial", "auto")),
        (
            "task_completion_visual_feedback",
            "none",
            ("none", "confetti", "heart", "d20", "gold_coin", "random"),
        ),
        ("task_completion_audio_feedback", True, (True, False)),
        ("task_completion_haptic_feedback", True, (True, False)),
        # Reading a new task's title is on until the account turns it off.
        ("smart_task_titles", True, (True, False)),
        # The themes a person made for documents and spreadsheets.
        ("custom_themes", [], ([_THEME], [])),
    ]

    me = await client.get("/api/v1/me", headers=a.headers)
    assert me.status_code == 200
    data = me.json()
    assert data["id"] == a.user.id
    assert data["email"] == "test@example.com"
    assert data["status"] == "active"
    for field, default, _values in preferences:
        assert data[field] == default, field

    for field, _default, values in preferences:
        for value in values:
            response = await client.patch(
                "/api/v1/me", headers=a.headers, json={field: value}
            )
            assert response.status_code == 200, (field, value)
            assert response.json()[field] == value
        response = await client.patch(
            "/api/v1/me", headers=a.headers, json={"locale": "en"}
        )
        assert response.json()[field] == values[-1], field

    # A choice of units holds in any zone, and ``auto`` goes by the zone.
    for zone, by_zone in (("Europe/Berlin", True), ("America/New_York", False)):
        for units, metric in (("metric", True), ("imperial", False), ("auto", by_zone)):
            response = await client.patch(
                "/api/v1/me", headers=a.headers, json={"timezone": zone, "units": units}
            )
            assert response.json()["metric_units"] is metric, (zone, units)

    for payload, accepted, in_detail in (
        ({"timezone": "Invalid/Timezone"}, (400,), "timezone"),
        ({"week_starts_on": 7}, (400, 422), None),
        ({"units": "cubits"}, (422,), None),
        # A clock convention the app has no name for never reaches the column.
        ({"time_format": "48"}, (400,), "user_invalid_time_format"),
        (
            {"task_completion_visual_feedback": "fireworks"},
            (422,),
            "user_invalid_task_completion_visual_feedback",
        ),
    ):
        response = await client.patch("/api/v1/me", headers=a.headers, json=payload)
        assert response.status_code in accepted, (payload, response.status_code)
        if in_detail:
            assert in_detail in response.json()["code"].lower(), payload

    response = await client.patch(
        "/api/v1/me", headers=a.headers, json={"email": "hacked@example.com"}
    )
    assert response.status_code == 200
    assert response.json()["email"] == "test@example.com"

    response = await client.patch(
        "/api/v1/me",
        headers=a.headers,
        json={"full_name": "New Name", "timezone": "America/New_York"},
    )
    assert response.status_code == 200
    assert "full_name" not in response.json()
    assert response.json()["timezone"] == "America/New_York"

    for answer, headers in (([provider_id], linked.headers), ([], a.headers)):
        response = await client.get("/api/v1/me", headers=headers)
        assert response.status_code == 200
        assert response.json()["sign_in_provider_ids"] == answer

        for body in ({}, {"timezone": "Europe/Berlin"}):
            response = await client.patch("/api/v1/me", headers=headers, json=body)
            assert response.status_code == 200, response.text
            assert response.json()["sign_in_provider_ids"] == answer


async def _queue_assignment_item(session: AsyncSession, user, guild) -> None:
    """Put one pending batched line in ``guild``'s schema for ``user``."""
    initiative = await create_initiative(session, guild, user, name="Queue")
    project = await create_project(session, initiative, user, name="Queue Project")
    task = await create_task(session, project, title="Queued")
    await route_as(session, user_id=user.id, guild_id=guild.id)
    session.add(
        BatchedNotice(
            user_id=user.id,
            kind=BatchedNoticeKind.task_assignment,
            actor_name="Assigner",
            target_type="task",
            target_id=task.id,
            target_path=f"/go/task/{task.id}",
            title="Queued",
            project_id=project.id,
            project_name=project.name,
        )
    )
    await session.commit()


async def _pending_assignment_items(session: AsyncSession, user, guild) -> int:
    session.expunge_all()
    await route_as(session, user_id=user.id, guild_id=guild.id)
    rows = (
        await session.exec(
            select(BatchedNotice).where(BatchedNotice.processed_at.is_(None))
        )
    ).all()
    return len(rows)


async def test_notification_preferences_keep_only_what_differs(
    client, session, acting_user
):
    """Quiet hours round-trip. Being told your account was acted on is not a
    preference, so that switch stays on. Sparseness is what makes "on by
    default" true by construction: returning a switch to its default leaves no
    trace. One queue backs both assignment channels: the items stay while
    either channel is on and go with the last one. A row switched off in one
    community, and a community muted; a row a community cannot switch on its
    own does not move. And every switch the grid renders actually moves — the
    grid is rendered from the registry the response carries, so this walks that
    same registry rather than a list of its own, and a category added tomorrow
    is covered without editing this test."""
    a = await acting_user(guild_role=CommunityRole.member)
    prefs = "/api/v1/me/notification-preferences"

    saved = await client.patch(
        prefs,
        headers=a.headers,
        json={"quiet_hours": {"start": "22:00", "end": "07:00"}},
    )
    assert saved.json()["quiet_hours"] == {"start": "22:00", "end": "07:00"}
    cleared = await client.patch(
        prefs, headers=a.headers, json={"clear_quiet_hours": True}
    )
    assert cleared.json()["quiet_hours"] is None

    response = await client.patch(
        prefs,
        headers=a.headers,
        json={
            "channels": [{"category": "account", "channel": "in_app", "enabled": False}]
        },
    )
    assert response.status_code == 200
    assert "in_app" not in response.json()["settings"].get("account", {})

    for enabled in (False, True):
        response = await client.patch(
            prefs,
            headers=a.headers,
            json={
                "channels": [
                    {"category": "subscriptions", "channel": "push", "enabled": enabled}
                ]
            },
        )
        if enabled:
            assert response.json()["settings"] == {}
        else:
            assert response.json()["settings"]["subscriptions"]["push"] is False

    await _queue_assignment_item(session, a.user, a.guild)
    for switched_off, still_queued in ((["email"], 1), (["email", "push"], 0)):
        response = await client.patch(
            prefs,
            headers=a.headers,
            json={
                "channels": [
                    {"category": "assignments", "channel": channel, "enabled": False}
                    for channel in switched_off
                ]
            },
        )
        assert response.status_code == 200
        assert response.json()["settings"]["assignments"]["email"] is False
        pending = await _pending_assignment_items(session, a.user, a.guild)
        assert pending == still_queued, switched_off

    response = await client.patch(
        prefs,
        headers=a.headers,
        json={
            "rows": [
                {"community_id": a.guild.id, "category": "news", "enabled": False},
                {"community_id": a.guild.id, "category": "approvals", "enabled": False},
            ]
        },
    )
    assert response.status_code == 200, response.text
    listed = {g["community_id"]: g for g in response.json()["communities"]}
    assert listed[a.guild.id] == {
        "community_id": a.guild.id,
        "community_name": a.guild.name,
        "muted": False,
        "off": ["news"],
    }

    response = await client.patch(
        prefs,
        headers=a.headers,
        json={
            "rows": [{"community_id": a.guild.id, "category": "news", "enabled": True}],
            "mutes": [{"community_id": a.guild.id, "muted": True}],
        },
    )
    listed = {g["community_id"]: g for g in response.json()["communities"]}
    assert listed[a.guild.id]["muted"] is True
    assert listed[a.guild.id]["off"] == []

    registry = (await client.get(prefs, headers=a.headers)).json()["categories"]
    changes = [
        {"category": row["category"], "channel": channel, "enabled": False}
        for row in registry
        for channel in row["mutable_channels"]
    ]
    assert changes
    defaults = {row["category"]: row["defaults"] for row in registry}

    response = await client.patch(prefs, headers=a.headers, json={"channels": changes})

    assert response.status_code == 200
    settings = response.json()["settings"]
    missing = [
        (change["category"], change["channel"])
        for change in changes
        # What the account now has: what it stored, or the default where it
        # stored nothing, as a channel that starts off does.
        if settings.get(change["category"], {}).get(
            change["channel"], defaults[change["category"]][change["channel"]]
        )
        is not False
    ]
    assert missing == []


async def test_a_guild_finds_its_members_and_nobody_elses(client, acting_user):
    """The roster is this guild's members and nobody else's, a page at a time.
    Members are named by handle; an address is never a guild's to hand out, so
    it is absent from the shape entirely. Pages are ordered by name.

    The slim search endpoint returns a UserSummary envelope (no email, role or
    initiative_roles) and honours page_size; ``self_first`` puts the caller at
    the top of page one, wherever their handle would sort. ``search`` matches
    the handle without regard to case, and a dropped letter or a transposition
    still finds the person; looser matching still searches only this guild's
    members. ``user_id`` resolves a known selection and only ever narrows what
    the caller can already see, up to a bounded number of ids; and somebody
    outside an initiative cannot list who is in it."""
    caller = await acting_user(
        guild_role=CommunityRole.member, username="thorn-ironforge", initiative=True
    )
    await acting_user(
        guild_role=CommunityRole.admin, guild=caller.guild, username="asmith"
    )
    bob = await acting_user(guild=caller.guild, username="bjones")
    # Somebody in another guild, with a name nothing in this one resembles.
    stranger = await acting_user(
        guild_role=CommunityRole.member, username="quill-vexley"
    )
    search = caller.g("/users/search")

    response = await client.get(caller.g("/users"), headers=caller.headers)
    assert response.status_code == 200
    data = response.json()
    assert data["total_count"] == 3
    assert {u["username"] for u in data["items"]} == {
        "thorn-ironforge",
        "asmith",
        "bjones",
    }
    assert all("email" not in user for user in data["items"])
    [roles] = [
        u["initiative_roles"] for u in data["items"] if u["id"] == caller.user.id
    ]
    assert [(r["initiative_id"], r["role"]) for r in roles] == [
        (caller.initiative.id, "project_manager")
    ]

    pages = [
        (
            await client.get(
                caller.g(f"/users?page={page}&page_size=1"), headers=caller.headers
            )
        ).json()
        for page in (1, 2, 3)
    ]
    assert [p["items"][0]["username"] for p in pages] == [
        "asmith",
        "bjones",
        "thorn-ironforge",
    ]
    assert [(p["has_next"], p["has_prev"]) for p in pages] == [
        (True, False),
        (True, True),
        (False, True),
    ]
    searched = await client.get(caller.g("/users?search=jones"), headers=caller.headers)
    assert [u["username"] for u in searched.json()["items"]] == ["bjones"]

    response = await client.get(
        search, headers=caller.headers, params={"page_size": 2, "page": 1}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["total_count"] == 3
    assert body["page"] == 1
    assert body["page_size"] == 2
    assert body["has_next"] is True
    assert body["has_prev"] is False
    assert [item["username"] for item in body["items"]] == ["asmith", "bjones"]
    # Slim projection: no email, no platform tier, no initiative_roles. What
    # stays is what it takes to draw a person and say where they stand here —
    # the avatar, what is worn around it, and the guild role — none of which
    # costs a query beyond the one already run.
    summary = body["items"][0]
    assert set(summary.keys()) == {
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
    # in. The roster says who runs the place.
    assert [item["community_role"] for item in body["items"]] == ["admin", "member"]
    # Nobody set a name in this guild.
    assert summary["display_name"] is None

    response = await client.get(
        search, headers=caller.headers, params={"self_first": True, "page_size": 2}
    )
    assert response.status_code == 200, response.text
    assert [item["username"] for item in response.json()["items"]] == [
        "thorn-ironforge",
        "asmith",
    ]

    for typed, expect in (
        ("SMITH", {"asmith"}),
        ("irnforge", {"thorn-ironforge"}),
        ("ironfroge", {"thorn-ironforge"}),
        # Only this guild's members are searched, exact spelling or not.
        ("quill-vexley", set()),
        ("qill-vexley", set()),
        ("vexley", set()),
    ):
        response = await client.get(
            search, headers=caller.headers, params={"search": typed}
        )
        assert response.status_code == 200, response.text
        found = {item["username"] for item in response.json()["items"]}
        assert found == expect, typed

    # An id outside the guild is filtered out, not resolved.
    for asked in ([bob.user.id], [bob.user.id, stranger.user.id]):
        response = await client.get(
            search, headers=caller.headers, params={"user_id": asked}
        )
        assert response.status_code == 200
        body = response.json()
        assert body["total_count"] == 1
        assert [item["id"] for item in body["items"]] == [bob.user.id]

    oversized = await client.get(
        search,
        headers=caller.headers,
        params={"user_id": list(range(MAX_ID_FILTER_VALUES + 1))},
    )
    assert oversized.status_code == 422

    narrowed = await client.get(
        search, headers=caller.headers, params={"initiative_id": caller.initiative.id}
    )
    assert narrowed.status_code == 200, narrowed.text
    names = {item["username"] for item in narrowed.json()["items"]}
    assert "thorn-ironforge" in names
    assert "bjones" not in names

    refused = await client.get(
        bob.g("/users/search"),
        headers=bob.headers,
        params={"initiative_id": caller.initiative.id},
    )
    assert refused.status_code == 403, refused.text
    assert refused.json()["code"] == "INITIATIVE_NOT_A_MEMBER"


async def _dm_policy(session, policy: DmPolicy, *users) -> None:
    await session.exec(
        text(
            "UPDATE public.user_dm_settings "
            "SET dm_policy = CAST(:p AS user_dm_policy) "
            "WHERE user_id = ANY(CAST(:ids AS int[]))"
        ).bindparams(p=policy.value, ids=[user.id for user in users])
    )
    await session.commit()


async def test_roster_groups_by_presence_and_leaves_out_private_accounts(
    client, session, acting_user
):
    """Who is here comes first, a group at a time. Somebody whose direct
    messages are private is not listed at all, the reader included, and nor is
    somebody on "My communities" who switched this one off. With no direct
    messages on the deployment there is no policy to keep, and everyone is."""
    reader = await acting_user(guild_role=CommunityRole.member, username="reader")
    here = await acting_user(guild=reader.guild, username="zed-here")
    busy = await acting_user(guild=reader.guild, username="amy-busy")
    away = await acting_user(guild=reader.guild, username="bob-away")
    hidden = await acting_user(guild=reader.guild, username="cat-hidden")
    opted_out = await acting_user(guild=reader.guild, username="dan-opted-out")
    await _dm_policy(session, DmPolicy.community, here.user, busy.user, opted_out.user)
    await _dm_policy(session, DmPolicy.public, away.user)
    await session.exec(
        text(
            "INSERT INTO public.user_dm_guild_optouts (user_id, guild_id, created_at) "
            "VALUES (:u, :g, now())"
        ).bindparams(u=opted_out.user.id, g=reader.guild.id)
    )
    await session.commit()

    sockets = [
        open_account_socket(here.user.id),
        open_account_socket(busy.user.id, chosen_presence=Presence.busy),
        open_account_socket(hidden.user.id),
    ]
    try:
        response = await client.get(reader.g("/users/roster"), headers=reader.headers)
    finally:
        for socket in sockets:
            content_sockets.leave(socket)  # type: ignore[arg-type]

    assert response.status_code == 200, response.text
    body = response.json()
    assert [(item["username"], item["presence"]) for item in body["items"]] == [
        ("zed-here", "online"),
        ("amy-busy", "busy"),
        ("bob-away", "offline"),
    ]
    assert body["presence_counts"] == {"online": 1, "idle": 0, "busy": 1, "offline": 1}
    assert body["total_count"] == 3

    await rules.put(session, "community_directory_enabled", False)
    await rules.put(session, "direct_messages_enabled", False)
    await session.commit()

    response = await client.get(reader.g("/users/roster"), headers=reader.headers)

    assert response.status_code == 200, response.text
    assert {item["id"] for item in response.json()["items"]} == {
        who.user.id for who in (reader, here, busy, away, hidden, opted_out)
    }


async def test_changing_your_password_takes_a_proof_and_ends_other_sessions(
    client, session, acting_user
):
    """Changing your own password takes a proof made at the prompt, and
    records when it was set. It invalidates other outstanding JWTs and every
    session, the app's included, as every password write does."""
    from app.models.platform.auth_session import AuthSession
    from app.services.auth import sessions as session_service

    a = await acting_user()
    old = await signed_in_headers(session, a.user, proved_with=["pwd"])
    phone = await session_service.create_session(
        session,
        user_id=a.user.id,
        amr=["pwd"],
        satisfied_providers=[],
        install_id=uuid.uuid4(),
    )
    phone_id = phone.session.id
    a.user.password_set_at = None
    session.add(a.user)
    await session.commit()
    user_id = a.user.id

    unproved = await client.patch(
        "/api/v1/me", headers=a.headers, json={"password": "newpassword123"}
    )
    assert unproved.status_code == 403
    assert unproved.json()["code"] == "RECENT_PROOF_REQUIRED"

    ok = await client.patch(
        "/api/v1/me", json={"password": "brand-new-secret-123"}, headers=old
    )
    assert ok.status_code == 200

    # The pre-change JWT is rejected (token_version bumped).
    stale = await client.get("/api/v1/me", headers=old)
    assert stale.status_code == 401

    # The phone's session was ended too.
    session.expire_all()
    ended = await session.get(AuthSession, phone_id)
    assert ended is not None
    assert ended.revoked_at is not None
    refreshed = await session.get(User, user_id)
    assert refreshed.password_set_at is not None


async def test_password_change_keeps_this_device_signed_in_or_changes_nothing(
    client, session, monkeypatch
):
    """The change keeps this device signed in by opening a fresh session. With
    the session store down there is no session to open, so the request ends
    there — signing in again is the way back — and the account still holds
    what it had. A change sent with another field is refused and leaves the
    password and the sessions as they were. Otherwise every other session is
    revoked, but THIS device gets a fresh server-side session: both cookies
    are re-issued, the new refresh chain rotates, and it claims what was
    proved at the prompt and no provider's sign-in."""
    from app.models.platform.auth_session import AuthSession
    from app.services.auth import sessions as session_service

    user = await create_user(session, email="pwkeep@example.com")
    user_id = user.id
    credentials = {"username": "pwkeep@example.com", "password": "testpassword123"}

    login = await client.post("/api/v1/auth/token", data=credentials)
    assert login.status_code == 200
    assert login.cookies.get("refresh_token")

    async def prove() -> None:
        proved = await client.post(
            "/api/v1/auth/step-up/password", json={"password": "testpassword123"}
        )
        assert proved.status_code == 200, proved.text

    await prove()

    async def _store_down(*args, **kwargs):
        raise RuntimeError("session store down")

    with monkeypatch.context() as patched:
        patched.setattr(session_service, "create_session", _store_down)
        failed = await client.patch("/api/v1/me", json={"password": "newpassword456"})
    assert failed.status_code == 503
    assert failed.json()["code"] == "SESSION_STORE_UNAVAILABLE"

    # The revocations were staged alongside the replacement, so the account
    # still holds what it had. The session opened before the attempt is the
    # thing to ask: it rotates, which it could not do if its chain had been
    # revoked on its own. Signing in afresh would pass either way.
    refreshed = await client.post("/api/v1/auth/refresh")
    assert refreshed.status_code == 200, refreshed.text
    # And the password is the one it always was.
    again = await client.post("/api/v1/auth/token", data=credentials)
    assert again.status_code == 200

    await session.exec(
        update(AuthSession)
        .where(AuthSession.user_id == user_id)
        .values(satisfied_providers=[7])
    )
    await session.commit()

    refused = await client.patch(
        "/api/v1/me",
        json={"password": "newpassword456", "locale": "fr"},
    )
    assert refused.status_code == 422
    assert refused.json()["code"] == "USER_PASSWORD_CHANGED_ALONE"
    assert not refused.cookies.get("refresh_token")

    await prove()
    change = await client.patch("/api/v1/me", json={"password": "newpassword456"})
    assert change.status_code == 200
    assert change.cookies.get("refresh_token")  # fresh chain for this device
    assert change.json()["has_password"] is True

    session.expire_all()
    live = (
        await session.exec(
            select(AuthSession).where(
                AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None)
            )
        )
    ).all()
    assert [(row.amr, row.satisfied_providers) for row in live] == [(["pwd"], [])]

    rotated = await client.post("/api/v1/auth/refresh")
    assert rotated.status_code == 200
    me = await client.get(
        "/api/v1/me",
        headers={"Authorization": f"Bearer {rotated.json()['access_token']}"},
    )
    assert me.status_code == 200


async def test_deleting_your_own_account_takes_a_proof(client, session, acting_user):
    """The eligibility read hands back the verdict and what is behind it. What
    makes a community's sole seat is proved at the service
    (``app/services/platform/users_test.py``); the last platform owner is
    answered here as the delete route refuses it.

    Whatever the account signs in with — a password, a provider, a passkey —
    the deletion takes a proof made at the prompt beside the phrase, and a
    sign-in a moment ago is not one."""
    # Plain accounts, so the answer is about the password and nothing else:
    # the last holder of a platform capability is stopped a step earlier.
    plain = await acting_user("member", guild_role=CommunityRole.member)
    linked = await acting_user("member")
    await create_federated_identity(session, linked.user, subject="linked-local-1")

    response = await client.get(
        "/api/v1/me/deletion-eligibility", headers=plain.headers
    )
    assert response.status_code == 200
    body = response.json()
    assert body["can_delete"] is True
    assert body["last_owner"] is False
    assert body["sole_superadmin_communities"] == []

    owner = await acting_user("owner")
    alone = await client.get("/api/v1/me/deletion-eligibility", headers=owner.headers)
    assert alone.status_code == 200
    assert alone.json()["can_delete"] is False
    assert alone.json()["last_owner"] is True

    for who in (plain, linked):
        response = await client.post(
            "/api/v1/me/delete-account",
            headers=await signed_in_headers(session, who.user),
            json={"action": "soft_delete", "confirmation_text": "DELETE MY ACCOUNT"},
        )
        assert response.status_code == 403
        assert response.json()["code"] == "RECENT_PROOF_REQUIRED"

    federated = await create_user(session, hashed_password=None)
    await create_federated_identity(session, federated, subject="oidc-subject-123")
    with_a_passkey = await create_user(session, hashed_password=None)
    session.add(
        UserPasskey(
            user_id=with_a_passkey.id,
            credential_id=b"delete-account-key",
            public_key=b"public-key-bytes",
            rp_id="localhost",
            sign_count=0,
            transports=["internal"],
            name="Laptop",
        )
    )
    await session.commit()

    for user, proof in ((federated, ["oidc:corp"]), (with_a_passkey, ["hwk", "mfa"])):
        response = await client.post(
            "/api/v1/me/delete-account",
            headers=await signed_in_headers(session, user, proved_with=proof),
            json={"action": "soft_delete", "confirmation_text": "DELETE MY ACCOUNT"},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["success"] is True
        assert body["action"] == "soft_delete"


def _parse_csv(body: bytes) -> tuple[list[str], list[list[str]]]:
    """Strip the UTF-8 BOM and parse the CSV body into (headers, rows)."""
    import csv
    import io

    text = body.decode("utf-8")
    text = text.removeprefix("﻿")
    reader = csv.reader(io.StringIO(text))
    rows = list(reader)
    return rows[0], rows[1:]


#: Ids no account in the fixture below has.
_NO_SUCH_USER = {"missing": 99998, "gone": 99999}


@pytest.fixture
async def csv_guild(acting_user):
    """A guild with an admin and two members to export, plus somebody who
    belongs to a different guild."""
    admin = await acting_user(guild_role=CommunityRole.admin)
    return {
        "admin": admin,
        "one": await acting_user(guild=admin.guild),
        "two": await acting_user(guild=admin.guild),
        "outsider": await acting_user(guild_role=CommunityRole.member),
    }


def _export_id(members: dict, name: str) -> int:
    return _NO_SUCH_USER.get(name) or members[name].user.id


async def test_export_users_csv_returns_the_members_it_was_asked_for(
    client, session, csv_guild
):
    """``user_id`` narrows the export to the members it names, and a name only
    resolves from inside the guild. A request that resolves to nobody is a 404;
    one that resolves to a single member is filed under them, and any wider
    export under the guild. Unnarrowed, a guild admin exports its members: a
    BOM'd CSV attachment carrying one row per member of this guild it lists,
    each named by handle."""
    admin = csv_guild["admin"]

    for ask, expect in (
        (["one"], ["one"]),
        (["one", "two"], ["one", "two"]),
        (["one", "missing"], ["one"]),
        (["missing", "gone"], []),
        (["outsider"], []),
    ):
        query = "&".join(f"user_id={_export_id(csv_guild, name)}" for name in ask)
        response = await client.get(
            f"{admin.g('/users/export.csv')}?{query}", headers=admin.headers
        )

        if not expect:
            assert response.status_code == 404, ask
            continue

        assert response.status_code == 200, ask
        _, data_rows = _parse_csv(response.content)
        assert {row[0] for row in data_rows} == {
            str(csv_guild[name].user.id) for name in expect
        }, ask

        disposition = response.headers["content-disposition"]
        if len(expect) == 1:
            only = csv_guild[expect[0]].user
            assert f"user-{only.id}-{only.username}" in disposition
            assert data_rows[0][1] == f"{only.username}#{only.discriminator:04d}"
        else:
            assert "-users-" in disposition

    suspended = await session.get(User, csv_guild["two"].user.id)
    suspended.status = UserStatus.suspended
    session.add(suspended)
    await session.commit()

    response = await client.get(admin.g("/users/export.csv"), headers=admin.headers)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment; filename=" in response.headers["content-disposition"]
    assert response.content.startswith("﻿".encode())

    header_row, data_rows = _parse_csv(response.content)
    # No platform tier and no verification state: both are the platform's
    # business rather than this guild's.
    assert header_row == [
        "user_id",
        "handle",
        "display_name",
        "community_role",
        "oidc_managed",
        "status",
        "created_at",
        "initiative_roles",
    ]
    assert {row[1] for row in data_rows} == {
        f"{who.user.username}#{who.user.discriminator:04d}"
        for who in (admin, csv_guild["one"])
    }
    # No address anywhere in the file.
    assert not any("@" in cell for row in data_rows for cell in row)


async def test_a_profile_is_addressed_by_handle_and_carries_the_basics(
    client, session, acting_user
):
    """A profile: the handle, the face, the line they wrote, the look they
    picked, and when they joined. The handle is the name here, and the page is
    the same one for everyone, so it carries nothing a guild decides the
    visibility of — the name somebody set in a guild included. A suspended
    account vanishes from rosters, and from the page they lead to.

    ``jordan1234`` is the handle as one URL segment — the name and the four
    digits it is always written with, run together, because ``#`` never
    survives a URL. The number is always four wide, which is what keeps
    ``user2`` + ``0007`` from reading as ``user`` + ``20007``. No number, a
    number with a letter in it, too short a name, and a name where the number
    should be are no handle at all."""
    caller = await acting_user()
    subject = await create_user(
        session,
        username="tinker",
        avatar_url="https://example.com/tinker.png",
        custom_status={"emoji": "\N{GAME DIE}", "text": "rolling for initiative"},
        profile_decorations={"banner": "core.aurora", "trophies": ["core.fan"]},
    )
    suspended = await create_user(session, status=UserStatus.suspended)

    response = await client.get(_profile_url(subject), headers=caller.headers)

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == subject.id
    assert body["username"] == "tinker"
    assert body["avatar_url"] == "https://example.com/tinker.png"
    assert body["custom_status"] == {
        "emoji": "\N{GAME DIE}",
        "text": "rolling for initiative",
        "clear_at": None,
    }
    assert body["profile_decorations"] == {
        "banner": "core.aurora",
        "frame_tint": [],
        "grad_year": None,
        "frame": None,
        "trophies": ["core.fan"],
    }
    assert body["presence"] == "offline"
    assert body["joined_at"]
    # Nothing the account keeps to itself.
    assert set(body.keys()) == {
        "id",
        "username",
        "discriminator",
        "avatar_url",
        "status",
        "custom_status",
        "profile_decorations",
        "presence",
        "joined_at",
    }

    hidden = await client.get(_profile_url(suspended), headers=caller.headers)
    assert hidden.status_code == 404
    assert hidden.json()["code"] == "USER_NOT_FOUND"

    for username, discriminator, handle in (
        ("jordan", 1234, "jordan1234"),
        ("user2", 7, "user20007"),
    ):
        person = await create_user(
            session, username=username, discriminator=discriminator
        )
        response = await client.get(
            f"/api/v1/users/{handle}/profile", headers=caller.headers
        )
        assert response.status_code == 200, handle
        body = response.json()
        assert body["id"] == person.id
        assert body["username"] == username
        assert body["discriminator"] == discriminator

    for handle in ("jordan", "jordan12a4", "ab0001", "jordan1234x"):
        response = await client.get(
            f"/api/v1/users/{handle}/profile", headers=caller.headers
        )
        assert response.status_code == 404, handle


async def test_a_profile_says_how_someone_appears(client, session, acting_user):
    """How someone appears is a fact about the person, not about a guild: a
    reader who shares no guild with them still sees it, and every channel a tab
    can hold open answers for it — including the notification stream, which is
    the only one open while a tab sits outside a guild. It reads offline again
    once the sockets close, and two channels feed one roll, so closing one tab
    does not sign the other one out.

    A choice is shown as itself rather than flattened to online — the choice to
    appear offline included, which holds with a tab open. Setting a new one is
    followed live, without a reconnect, and outlives the socket that set it:
    the choice is a column, so a new tab appears the way the last one did."""
    caller = await acting_user()
    subject = await acting_user()
    profile_url = _profile_url(subject.user)
    guild = await create_guild(session)
    await create_guild_membership(session, user=subject.user, guild=guild)
    shown: list[str] = []

    events = FakeWebSocket()
    watch_events_bus(guild.id, [], events, user_id=subject.user.id)
    try:
        response = await client.get(profile_url, headers=caller.headers)
        assert response.status_code == 200
        shown.append(response.json()["presence"])
    finally:
        content_sockets.leave(events)  # type: ignore[arg-type]
    response = await client.get(profile_url, headers=caller.headers)
    shown.append(response.json()["presence"])

    bell, events = open_account_socket(subject.user.id), FakeWebSocket()
    watch_events_bus(guild.id, [], events, user_id=subject.user.id)
    try:
        content_sockets.leave(events)  # type: ignore[arg-type]
        response = await client.get(profile_url, headers=caller.headers)
        shown.append(response.json()["presence"])
    finally:
        content_sockets.leave(bell)  # type: ignore[arg-type]
    response = await client.get(profile_url, headers=caller.headers)
    shown.append(response.json()["presence"])

    assert shown == ["online", "offline", "online", "offline"]

    for chosen in ("idle", "busy", "offline"):
        socket = open_account_socket(subject.user.id, chosen_presence=Presence(chosen))
        try:
            response = await client.get(profile_url, headers=caller.headers)
        finally:
            content_sockets.leave(socket)  # type: ignore[arg-type]
        assert response.json()["presence"] == chosen

    socket = open_account_socket(subject.user.id)
    try:
        assert (await client.get(profile_url, headers=caller.headers)).json()[
            "presence"
        ] == "online"

        saved = await client.patch(
            "/api/v1/me", headers=subject.headers, json={"presence": "offline"}
        )
        assert saved.status_code == 200
        assert saved.json()["presence"] == "offline"

        assert (await client.get(profile_url, headers=caller.headers)).json()[
            "presence"
        ] == "offline"
    finally:
        content_sockets.leave(socket)  # type: ignore[arg-type]

    saved = await client.patch(
        "/api/v1/me", headers=subject.headers, json={"presence": "busy"}
    )
    assert saved.status_code == 200
    await session.refresh(subject.user)
    socket = open_account_socket(subject.user.id, chosen_presence=subject.user.presence)
    try:
        response = await client.get(profile_url, headers=caller.headers)
    finally:
        content_sockets.leave(socket)  # type: ignore[arg-type]
    assert response.json()["presence"] == "busy"


async def test_custom_status_and_decorations_take_only_their_shape(
    client, acting_user, session: AsyncSession
):
    """Text where an emoji goes, a key nothing wears, a path where an id goes,
    more trophies than a profile has room for, a colour that is not one, and a
    presence that is not one are refused. A status is a line, so the longest
    one it takes is a short one. One column, one write: the emoji, the line and
    when it ends are set together, and a status past its end reads as none."""
    a = await acting_user()

    for payload in (
        {"custom_status": {"emoji": "not an emoji"}},
        {"custom_status": {"mood": "chipper"}},
        {"profile_decorations": {"banner": "../../etc/passwd"}},
        {"profile_decorations": {"hat": "core.aurora"}},
        {"profile_decorations": {"trophies": ["a", "b", "c", "d", "e", "f", "g"]}},
        {"profile_decorations": {"frame": "core.gold", "frame_tint": ["puce"]}},
        {"presence": "invisible"},
    ):
        response = await client.patch("/api/v1/me", headers=a.headers, json=payload)
        assert response.status_code == 422, payload

    at_the_bound = await client.patch(
        "/api/v1/me",
        headers=a.headers,
        json={"custom_status": {"text": "x" * STATUS_TEXT_MAX_LENGTH}},
    )
    assert at_the_bound.status_code == 200
    over_it = await client.patch(
        "/api/v1/me",
        headers=a.headers,
        json={"custom_status": {"text": "x" * (STATUS_TEXT_MAX_LENGTH + 1)}},
    )
    assert over_it.status_code == 422

    ends = datetime.now(UTC) + timedelta(hours=1)
    response = await client.patch(
        "/api/v1/me",
        headers=a.headers,
        json={
            "custom_status": {
                "emoji": "\N{ROCKET}",
                "text": "  shipping  ",
                "clear_at": ends.isoformat(),
            }
        },
    )

    assert response.status_code == 200
    body = response.json()["custom_status"]
    assert (body["emoji"], body["text"]) == ("\N{ROCKET}", "shipping")
    assert datetime.fromisoformat(body["clear_at"]) == ends

    a.user.custom_status = {
        **a.user.custom_status,
        "clear_at": (datetime.now(UTC) - timedelta(minutes=1)).isoformat(),
    }
    session.add(a.user)
    await session.commit()

    none = {"emoji": None, "text": None, "clear_at": None}
    ended = await client.get("/api/v1/me", headers=a.headers)
    assert ended.json()["custom_status"] == none

    cleared = await client.patch(
        "/api/v1/me", headers=a.headers, json={"custom_status": None}
    )
    assert cleared.status_code == 200
    assert cleared.json()["custom_status"] == none


async def test_you_wear_what_your_library_holds(client, session, acting_user):
    """An account has the shipped set, none of which names a pack — nobody
    granted it. An acquired decoration joins it and says where it came from, so
    a picker can group by pack — and somebody else's acquisitions are not in
    it.

    You wear what you have, in the slot you have it for: a decoration nobody
    granted, a frame worn as a banner, and a pack that is on the shelf but not
    in this library are refused, and the acquired half of the library is
    wearable on the same terms as the shipped half. The colours a wearer picks
    are stored beside the frame they picked them for: each frame keeps as many
    as it takes, and the frame worn before it leaves none of its own behind.
    Every frame that ships takes at least one, so the frame that takes none is
    one a pack granted."""
    a = await acting_user()
    other = await create_user(session)
    await create_profile_pack(session, uid="PACKTABTP00001", slug="tt")

    response = await client.get("/api/v1/me/decorations", headers=a.headers)

    assert response.status_code == 200
    items = response.json()["items"]
    assert {item["id"] for item in items} == set(SHIPPED_DECORATIONS)
    assert all(item["source"] is None for item in items)
    assert {item["kind"] for item in items} == {"banner", "frame", "trophy"}

    for worn in (
        {"banner": "pack.midnight"},
        {"banner": "core.gold"},
        {"trophies": ["tt.trophy"]},
    ):
        response = await client.patch(
            "/api/v1/me", headers=a.headers, json={"profile_decorations": worn}
        )
        assert response.status_code == 422, worn
        assert response.json()["code"] == "USER_DECORATION_NOT_OWNED"

    session.add(
        UserDecoration(
            user_id=a.user.id,
            decoration_id="pack.midnight",
            kind="banner",
            source="studio.midnight-pack",
        )
    )
    session.add(
        UserDecoration(user_id=other.id, decoration_id="pack.elsewhere", kind="banner")
    )
    await session.commit()

    response = await client.get("/api/v1/me/decorations", headers=a.headers)

    assert response.status_code == 200
    items = response.json()["items"]
    granted = next(item for item in items if item["id"] == "pack.midnight")
    assert granted == {
        "id": "pack.midnight",
        "kind": "banner",
        # No listing behind this row in this test, so no name to carry.
        "name": None,
        "source": "studio.midnight-pack",
        # Nor a picture of its own.
        "image_url": None,
    }
    assert len(items) == len(SHIPPED_DECORATIONS) + 1
    assert "pack.elsewhere" not in {item["id"] for item in items}

    response = await client.patch(
        "/api/v1/me",
        headers=a.headers,
        json={
            "profile_decorations": {
                "banner": "pack.midnight",
                "frame": "core.gold",
                "trophies": ["core.fan", "core.fan"],
            }
        },
    )

    assert response.status_code == 200
    assert response.json()["profile_decorations"] == {
        "banner": "pack.midnight",
        "frame": "core.gold",
        "frame_tint": [],
        "grad_year": None,
        # The same trophy twice is a duplicate, not a second trophy.
        "trophies": ["core.fan"],
    }

    session.add(
        UserDecoration(
            user_id=a.user.id,
            decoration_id="pack.ironwork",
            kind="frame",
            source="studio.ironwork-pack",
        )
    )
    await session.commit()

    for frame, tint, kept in (
        ("core.gold", ["#AA0011", "#223344"], ["#aa0011"]),
        ("pack.ironwork", ["#AA0011"], []),
    ):
        # A frame that takes two, wearing two.
        primed = await client.patch(
            "/api/v1/me",
            headers=a.headers,
            json={
                "profile_decorations": {
                    "frame": "core.split",
                    "frame_tint": ["#1B5E32", "#F2C230"],
                }
            },
        )
        assert primed.status_code == 200
        assert primed.json()["profile_decorations"]["frame_tint"] == [
            "#1b5e32",
            "#f2c230",
        ]

        response = await client.patch(
            "/api/v1/me",
            headers=a.headers,
            json={"profile_decorations": {"frame": frame, "frame_tint": tint}},
        )

        assert response.status_code == 200
        assert response.json()["profile_decorations"]["frame_tint"] == kept, frame


async def test_the_shelf_is_the_marketplace_catalog(client, session, acting_user):
    """A pack is a listing, named by its publisher and identified by the uid a
    granted row records, and a pack is a set you take together: one of each
    slot. The packs and home layouts this build ships reach a person the way
    any listing does — through the catalog, seeded from their manifests — and
    a home layout comes with the widgets it places. Only home layouts are
    offered as one: a pack is not a page. A uid names a listing; only a profile
    pack installs to a person."""
    a = await acting_user()
    for manifest in load_builtin_manifests():
        if manifest.get("kind") in ("profile_pack", "home_layout"):
            await marketplace_catalog.upsert_listing(
                session, manifest, source="builtin"
            )
    await session.commit()
    listing = await create_profile_pack(session, uid="PACKTABTP00001", slug="tt")
    dashboard = await create_marketplace_listing(session, uid="DASHBRD0000001")

    response = await client.get("/api/v1/me/decoration-packs", headers=a.headers)

    assert response.status_code == 200
    entry = next(
        item for item in response.json()["items"] if item["uid"] == listing.uid
    )
    assert entry["installed"] is False
    assert entry["public_id"] == listing.public_id
    assert entry["name"] == listing.name
    assert entry["publisher"] == listing.publisher
    assert {content["kind"] for content in entry["contents"]} == {
        "banner",
        "frame",
        "trophy",
    }
    assert all(content["source"] == listing.uid for content in entry["contents"])
    shipped = {item["public_id"] for item in response.json()["items"]}
    assert {"core.gaming", "core.soundcheck", "core.observatory"} <= shipped

    response = await client.get("/api/v1/me/home-layouts", headers=a.headers)

    assert response.status_code == 200
    items = {item["public_id"]: item for item in response.json()["items"]}
    assert {"core.home-week-ahead", "core.home-study-session"} <= set(items)
    timer = next(
        w for w in items["core.home-study-session"]["widgets"] if w["type"] == "clock"
    )
    assert timer["options"] == {"mode": "timer", "timer": {"duration": 1500}}
    assert not any(
        public_id.startswith("core.") and "home" not in public_id for public_id in items
    )

    for uid in ("NSCHPACK000001", dashboard.uid):
        response = await client.post(
            f"/api/v1/me/decoration-packs/{uid}", headers=a.headers
        )
        assert response.status_code == 404, uid
        assert response.json()["code"] == "USER_DECORATION_PACK_NOT_FOUND"


async def test_installing_a_pack_and_giving_it_back(client, session, acting_user):
    """What the store grants is what the pickers then offer, and what the
    profile may then wear — the whole point of taking one — and a second click
    on a slow connection is not a second copy. A decoration id names one
    thing, so a row can only be attributed to one pack: a second pack claiming
    it says so rather than half-succeeding. Giving a pack back undresses the
    profile of its pieces, and leaves another pack's alone — and somebody
    else's library. A pack is not frozen at the moment it was installed: a
    piece added in a later version is in the library on the next read rather
    than only for whoever installs it after today."""
    a = await acting_user()
    other = await acting_user()
    tabletop = await create_profile_pack(session, uid="PACKTABTP00001", slug="tt")
    music = await create_profile_pack(
        session, uid="PACKBAND000001", public_id="test.music", slug="mu"
    )
    # A second pack claiming an id the first already grants.
    squatter = await create_marketplace_listing(
        session,
        uid="PACKSQAT000001",
        public_id="test.squatter",
        kind="profile_pack",
        definition={
            "schema_version": 1,
            "kind": "profile_pack",
            "decorations": [
                {"id": "tt.trophy", "slot": "trophy", "name": "Also a trophy"}
            ],
        },
    )
    decorations = "/api/v1/me/decorations"

    install = await client.post(
        f"/api/v1/me/decoration-packs/{tabletop.uid}", headers=a.headers
    )
    assert install.status_code == 200
    assert install.json()["installed"] is True

    library = await client.get(decorations, headers=a.headers)
    owned = {item["id"]: item for item in library.json()["items"]}
    assert owned["tt.trophy"]["kind"] == "trophy"
    # The grant records the listing uid — the one name for this pack anywhere.
    assert owned["tt.trophy"]["source"] == tabletop.uid

    worn = await client.patch(
        "/api/v1/me",
        headers=a.headers,
        json={
            "profile_decorations": {
                "banner": "tt.banner",
                "frame": "tt.frame",
                "trophies": ["tt.trophy"],
            }
        },
    )
    assert worn.status_code == 200
    assert worn.json()["profile_decorations"]["trophies"] == ["tt.trophy"]

    for _ in range(2):
        assert (
            await client.post(
                f"/api/v1/me/decoration-packs/{music.uid}", headers=a.headers
            )
        ).status_code == 200
    library = await client.get(decorations, headers=a.headers)
    assert [item["id"] for item in library.json()["items"]].count("mu.frame") == 1

    claimed = await client.post(
        f"/api/v1/me/decoration-packs/{squatter.uid}", headers=a.headers
    )
    assert claimed.status_code == 409
    assert claimed.json()["code"] == "USER_DECORATION_ALREADY_GRANTED"
    # And the first pack's grant is untouched, still attributed to it.
    library = await client.get(decorations, headers=a.headers)
    owned = {item["id"]: item for item in library.json()["items"]}
    assert owned["tt.trophy"]["source"] == tabletop.uid
    listed = await client.get("/api/v1/me/decoration-packs", headers=a.headers)
    installed = {item["uid"] for item in listed.json()["items"] if item["installed"]}
    assert installed == {tabletop.uid, music.uid}

    await client.post(
        f"/api/v1/me/decoration-packs/{tabletop.uid}", headers=other.headers
    )
    await client.patch(
        "/api/v1/me",
        headers=a.headers,
        json={
            "profile_decorations": {
                "banner": "tt.banner",
                "frame": "mu.frame",
                "trophies": ["tt.trophy", "mu.trophy"],
            }
        },
    )

    removed = await client.delete(
        f"/api/v1/me/decoration-packs/{tabletop.uid}", headers=a.headers
    )

    assert removed.status_code == 200
    assert removed.json()["installed"] is False

    me = await client.get("/api/v1/me", headers=a.headers)
    worn = me.json()["profile_decorations"]
    # The tabletop pieces came off; the other pack's stayed on.
    assert worn["banner"] is None
    assert worn["frame"] == "mu.frame"
    assert worn["trophies"] == ["mu.trophy"]

    library = await client.get(decorations, headers=a.headers)
    assert "tt.trophy" not in {item["id"] for item in library.json()["items"]}
    library = await client.get(decorations, headers=other.headers)
    assert "tt.trophy" in {item["id"] for item in library.json()["items"]}

    grew = await create_profile_pack(
        session, uid="PACKGREW000001", public_id="studio.grew", slug="grew"
    )
    pack = await profile_decorations_service.pack_by_uid(session, grew.uid)
    await profile_decorations_service.install_pack(
        session, user_id=a.user.id, pack=pack
    )

    # The pack publishes a version with one more piece in it.
    await marketplace_catalog.upsert_listing(
        session,
        {
            "uid": grew.uid,
            "public_id": grew.public_id,
            "kind": "profile_pack",
            "name": grew.name,
            "publisher": "Studio",
            "description": grew.description,
            "version": "2.0.0",
            "definition": {
                "schema_version": 1,
                "kind": "profile_pack",
                "decorations": [
                    {"id": "grew.banner", "slot": "banner", "name": "A banner"},
                    {"id": "grew.frame", "slot": "frame", "name": "A frame"},
                    {"id": "grew.trophy", "slot": "trophy", "name": "A trophy"},
                    {"id": "grew.later", "slot": "trophy", "name": "Added later"},
                ],
            },
        },
        source="builtin",
    )
    await session.commit()

    library = await client.get(decorations, headers=a.headers)
    assert library.status_code == 200
    assert "grew.later" in {item["id"] for item in library.json()["items"]}


async def test_giving_a_pack_back_takes_off_only_what_it_gave(session: AsyncSession):
    """Two installs that cannot see each other's rows: calling the service twice
    before anything is flushed reproduces two requests in flight together,
    deterministically, and the second finds every row already there and
    attributed to this same pack, which is not a conflict.

    The library and the profile move together: rolling back before the commit
    leaves both exactly as they were, which two transactions could not do.
    Install grants what the version of the day lists, so giving the pack back
    takes off what *its rows* gave — not what its current definition happens
    to list. A pack may include a decoration that also ships; handing it back
    does not take that one off. And undressing works from the value in the
    database, not one read earlier: the read happens inside the transaction,
    under a row lock, so a look changed in between survives minus only the
    given-back pack's piece."""
    listing = await create_profile_pack(session, uid="PACKTABTP00001", slug="tt")
    uid = listing.uid
    pack = await profile_decorations_service.pack_by_uid(session, uid)
    wearing = {"banner": "tt.banner", "frame": None, "trophies": ["tt.trophy"]}

    first = await create_user(session)
    first_id = first.id
    held_by_first = select(UserDecoration.decoration_id).where(
        UserDecoration.user_id == first_id
    )
    for _ in range(2):
        assert (
            await profile_decorations_service.install_pack(
                session, user_id=first_id, pack=pack
            )
            == []
        )
    first.profile_decorations = wearing
    session.add(first)
    await session.commit()
    held = (await session.exec(held_by_first)).all()
    assert sorted(held) == sorted(pack.decorations)

    await profile_decorations_service.remove_pack(session, user_id=first_id, pack=pack)
    await session.rollback()

    held = (await session.exec(held_by_first)).all()
    fresh = (await session.exec(select(User).where(User.id == first_id))).one()
    assert len(held) == len(pack.decorations)
    assert fresh.profile_decorations["banner"] == "tt.banner"

    # The pack publishes again without the banner it had granted. The rollback
    # expired every instance, so the listing is read afresh.
    pack = await profile_decorations_service.pack_by_uid(session, uid)
    thinner = profile_decorations_service.Pack(
        listing=pack.listing, decorations={"tt.frame": "frame", "tt.trophy": "trophy"}
    )
    await profile_decorations_service.remove_pack(
        session, user_id=first_id, pack=thinner
    )
    await session.commit()

    fresh = (await session.exec(select(User).where(User.id == first_id))).one()
    held = (await session.exec(held_by_first)).all()
    assert held == []
    # The banner came off even though the pack no longer lists it.
    assert fresh.profile_decorations["banner"] is None

    ships = await create_marketplace_listing(
        session,
        uid="PACKSHPS000001",
        public_id="test.ships",
        kind="profile_pack",
        definition={
            "schema_version": 1,
            "kind": "profile_pack",
            "decorations": [
                {"id": "sh.banner", "slot": "banner", "name": "A banner"},
                {"id": "core.gold", "slot": "frame", "name": "The default frame"},
            ],
        },
    )
    ships_pack = await profile_decorations_service.pack_by_uid(session, ships.uid)
    await profile_decorations_service.install_pack(
        session, user_id=first_id, pack=ships_pack
    )
    await session.exec(
        update(User)
        .where(User.id == first_id)
        .values(
            profile_decorations={
                "banner": "sh.banner",
                "frame": "core.gold",
                "trophies": [],
            }
        )
    )
    await session.commit()

    await profile_decorations_service.remove_pack(
        session, user_id=first_id, pack=ships_pack
    )
    await session.commit()

    fresh = (await session.exec(select(User).where(User.id == first_id))).one()
    # The pack's own banner comes off; a slot emptied is the default a bare
    # profile has always had.
    assert fresh.profile_decorations["banner"] is None
    # The frame stays: every account has it, pack or no pack.
    assert fresh.profile_decorations["frame"] == "core.gold"

    second = await create_user(session)
    second_id = second.id
    await profile_decorations_service.install_pack(
        session, user_id=second_id, pack=pack
    )
    second.profile_decorations = wearing
    session.add(second)
    await session.commit()

    music = await create_profile_pack(
        session, uid="PACKBAND000001", public_id="test.music", slug="mu"
    )
    music_pack = await profile_decorations_service.pack_by_uid(session, music.uid)
    await profile_decorations_service.install_pack(
        session, user_id=second_id, pack=music_pack
    )
    await session.commit()

    # Somebody changes their look after that value was last read anywhere.
    await session.exec(
        update(User)
        .where(User.id == second_id)
        .values(
            profile_decorations={
                "banner": "mu.banner",
                "frame": "tt.frame",
                "trophies": ["mu.trophy"],
            }
        )
    )
    await session.commit()

    await profile_decorations_service.remove_pack(session, user_id=second_id, pack=pack)
    await session.commit()

    fresh = (await session.exec(select(User).where(User.id == second_id))).one()
    # The newer choice survived; only the given-back pack's pieces came off.
    assert fresh.profile_decorations["banner"] == "mu.banner"
    assert fresh.profile_decorations["frame"] is None
    assert fresh.profile_decorations["trophies"] == ["mu.trophy"]


async def test_billing_opens_to_its_capabilities_and_to_whom_billing_names(
    client, session: AsyncSession, acting_user, monkeypatch, handoff_signing_key
) -> None:
    """One handoff into billing, under its own audience: it carries the
    ``billing.*`` capabilities the person holds and nothing about any
    community. A person holding none opens it only while billing's row says
    yes, and their own record says which they have. With no signing key the
    button says so (503), and with no portal there is nowhere to go (404)."""
    import jwt

    from app.core.config import settings as app_settings
    from app.models.platform.billing import BillingAccess

    handoff = "/api/v1/me/billing-handoff"
    monkeypatch.setattr(app_settings, "BILLING_URL", "https://billing.example.com")
    owner = await acting_user("owner")
    operator = await acting_user("operator")
    member = await acting_user("member")
    member_id = member.user.id

    async def claims(actor) -> dict:
        response = await client.post(handoff, headers=actor.headers)
        assert response.status_code == 200, response.text
        return jwt.decode(
            response.json()["handoff_token"],
            handoff_signing_key,
            algorithms=["EdDSA"],
            audience="initiative:billing",
            issuer="initiative",
        )

    async def me(actor) -> dict:
        response = await client.get("/api/v1/me", headers=actor.headers)
        assert response.status_code == 200, response.text
        return response.json()

    assert {"billing.control", "billing.directory"} <= set(
        (await claims(owner))["capabilities"]
    )
    operated = await claims(operator)
    assert "billing.insights" in operated["capabilities"]
    assert "billing.control" not in operated["capabilities"]
    assert operated["sub"].startswith("ubil_")
    for absent in ("guild_ref", "guild_id", "community_ref", "grant_id", "user_id"):
        assert absent not in operated

    refused = await client.post(handoff, headers=member.headers)
    assert refused.status_code == 403
    assert refused.json()["code"] == "INSUFFICIENT_PRIVILEGES"
    assert (await me(member))["opens_billing"] is False

    session.add(BillingAccess(user_id=member_id, opens_billing=True, billing_version=1))
    await session.commit()
    assert (await claims(member))["capabilities"] == []
    record = await me(member)
    assert (record["opens_billing"], record["can_open_billing"]) == (True, False)
    assert (await me(operator))["can_open_billing"] is True

    signing = app_settings.HANDOFF_SIGNING_PRIVATE_KEY_PEM
    monkeypatch.setattr(app_settings, "HANDOFF_SIGNING_PRIVATE_KEY_PEM", None)
    assert (await me(member))["opens_billing"] is False
    assert (await me(operator))["can_open_billing"] is False
    unsigned = await client.post(handoff, headers=operator.headers)
    assert unsigned.status_code == 503
    assert unsigned.json()["code"] == "BILLING_PORTAL_SIGNING_NOT_CONFIGURED"

    monkeypatch.setattr(app_settings, "HANDOFF_SIGNING_PRIVATE_KEY_PEM", signing)
    monkeypatch.setattr(app_settings, "BILLING_URL", None)
    no_portal = await client.post(handoff, headers=operator.headers)
    assert no_portal.status_code == 404
    assert no_portal.json()["code"] == "BILLING_PORTAL_NOT_CONFIGURED"
