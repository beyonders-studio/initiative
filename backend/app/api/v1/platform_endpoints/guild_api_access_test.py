"""A member whose API access the community turned off: the setting, and what
it means.

The rule is answered in three places and they have to agree — the seat's
setting on the roster, the mint, and every path that reaches the guild's
content with a key in hand.
"""

from httpx2 import AsyncClient
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.audit_events import AuditEventType
from app.models.platform.guild import CommunityRole
from app.models.platform.user import UserRole
from app.models.tenant._mixins import ActorKind
from app.testing import emitted
from app.testing.factories import (
    create_access_grant,
    create_calendar,
    create_guild,
    create_guild_membership,
    create_initiative,
    create_initiative_member,
    create_project,
    create_user,
    get_auth_headers,
    guild_administration,
)
from app.testing.schema_harness import route_session_to_guild


async def _key_headers(client: AsyncClient, headers: dict, **body) -> dict[str, str]:
    """Mint a key for the caller and return the headers that present it."""
    created = await client.post(
        "/api/v1/me/api-keys", headers=headers, json={"name": "k", **body}
    )
    assert created.status_code == 201, created.text
    return {"Authorization": f"Bearer {created.json()['secret']}"}


def _api_access(guild_id: int, user_id: int) -> str:
    return f"/api/v1/communities/{guild_id}/members/{user_id}/api-access"


async def test_the_seat_turns_a_members_api_access_off_everywhere_a_key_reaches(
    client: AsyncClient, session: AsyncSession, capfd, tmp_path, monkeypatch
):
    """Each change is recorded against the member; a restatement is not. Only
    the seat sees or sets it, and off is a rule that needs the
    ``restrictions`` option, while on only ever admits more.

    The answer is decided when a key is used, not when it was made, and
    applies while the guild holds the option it needs: no key is minted into
    a guild that declines the member, a key minted before stops reaching it,
    and a calendar subscription link is a key too. ``/uploads`` reaches its
    guild through the same seam as REST, so it declines the key there as well.
    The same account's own sign-in still reaches everything, so what is
    refused is the credential rather than the membership. A grantee reaches a
    community signed in, and never with a personal API key, whatever its
    options."""
    from app.core.config import settings
    from app.models.tenant.upload import Upload
    from app.services.storage import get_guild_storage

    monkeypatch.setattr(settings, "UPLOADS_DIR", str(tmp_path / "uploads"))
    seat = await create_user(session)
    admin = await create_user(session)
    member = await create_user(session)
    guild = await create_guild(session, creator=seat)
    await create_guild_membership(
        session, user=seat, guild=guild, role=CommunityRole.superadmin
    )
    await create_guild_membership(
        session, user=admin, guild=guild, role=CommunityRole.admin
    )
    await create_guild_membership(session, user=member, guild=guild)
    await guild_administration(session, guild, auth_options=["restrictions"])
    initiative = await create_initiative(session, guild, seat)
    await create_initiative_member(session, initiative, member)
    calendar = await create_calendar(session, initiative, seat)
    get_guild_storage(guild.id).write("note.txt", b"hello")
    await route_session_to_guild(session, guild.id)
    session.add(
        Upload(
            filename="note.txt",
            created_by=seat.id,
            created_by_kind=ActorKind.member,
            size_bytes=5,
            content_type="text/plain",
        )
    )
    await session.commit()
    seat_headers = get_auth_headers(seat)
    headers = get_auth_headers(member)
    initiatives = f"/api/v1/c/{guild.id}/initiatives"
    upload = f"/uploads/{guild.id}/note.txt"
    roster = f"/api/v1/c/{guild.id}/users"

    def allowed(response) -> bool:
        return next(
            m["api_keys_allowed"]
            for m in response.json()["items"]
            if m["id"] == member.id
        )

    async def use_api() -> bool:
        """What the member's community list says, which Subscribe reads."""
        listed = await client.get("/api/v1/communities", headers=headers)
        return next(c for c in listed.json()["items"] if c["id"] == guild.id)["can"][
            "use_api"
        ]

    admin_headers = get_auth_headers(admin)
    admins_roster = await client.get(roster, headers=admin_headers)
    assert {m["api_keys_allowed"] for m in admins_roster.json()["items"]} == {None}
    refused = await client.put(
        _api_access(guild.id, member.id),
        headers=admin_headers,
        json={"api_keys_allowed": False},
    )
    assert refused.status_code == 403

    key_headers = await _key_headers(client, headers, community_id=guild.id)
    assert (await client.get(initiatives, headers=key_headers)).status_code == 200
    seat_key = await _key_headers(client, seat_headers)
    assert (await client.get(upload, headers=seat_key)).status_code == 200
    link = {
        "name": "k",
        "community_id": guild.id,
        "resource_type": "calendar",
        "resource_id": calendar.id,
    }
    created = await client.post("/api/v1/me/api-keys", headers=headers, json=link)
    assert created.status_code == 201, created.text
    feed = (
        f"/api/v1/c/{guild.id}/calendars/{calendar.id}/feed.ics"
        f"?token={created.json()['secret']}"
    )
    assert (await client.get(feed)).status_code == 200
    assert await use_api() is True
    assert allowed(await client.get(roster, headers=seat_headers)) is True

    capfd.readouterr()
    off = await client.put(
        _api_access(guild.id, member.id),
        headers=seat_headers,
        json={"api_keys_allowed": False},
    )
    assert off.status_code == 204, off.text
    assert allowed(await client.get(roster, headers=seat_headers)) is False
    (row,) = emitted(capfd, AuditEventType.GUILD_MEMBER_API_ACCESS_CHANGED)
    assert (row["actor_user_id"], row["target_user_id"], row["guild_id"]) == (
        seat.id,
        member.id,
        guild.id,
    )
    assert row["target"] == {"type": "guild", "id": guild.id}
    assert row["detail"] == {"api_keys_allowed": False}

    again = await client.put(
        _api_access(guild.id, member.id),
        headers=seat_headers,
        json={"api_keys_allowed": False},
    )
    assert again.status_code == 204, again.text
    assert emitted(capfd, AuditEventType.GUILD_MEMBER_API_ACCESS_CHANGED) == []

    for what, response in (
        ("a key minted before", await client.get(initiatives, headers=key_headers)),
        ("the calendar feed", await client.get(feed)),
        (
            "a new key",
            await client.post(
                "/api/v1/me/api-keys",
                headers=headers,
                json={"name": "no", "community_id": guild.id},
            ),
        ),
        (
            "a new calendar link",
            await client.post("/api/v1/me/api-keys", headers=headers, json=link),
        ),
    ):
        got = (response.status_code, response.json()["code"])
        assert got == (403, "COMMUNITY_API_KEYS_REFUSED"), (what, got)
    assert await use_api() is False
    assert (await client.get(initiatives, headers=headers)).status_code == 200

    await create_guild_membership(
        session,
        user=seat,
        guild=guild,
        role=CommunityRole.superadmin,
        api_keys_allowed=False,
    )
    refused = await client.get(upload, headers=seat_key)
    assert refused.status_code == 403
    assert refused.json()["code"] == "COMMUNITY_API_KEYS_REFUSED"
    assert (await client.get(upload, headers=seat_headers)).status_code == 200

    await guild_administration(session, guild, auth_options=[])
    lapsed = await client.get(initiatives, headers=key_headers)
    assert lapsed.status_code == 200
    off = await client.put(
        _api_access(guild.id, member.id),
        headers=seat_headers,
        json={"api_keys_allowed": False},
    )
    assert off.status_code == 404
    on = await client.put(
        _api_access(guild.id, member.id),
        headers=seat_headers,
        json={"api_keys_allowed": True},
    )
    assert on.status_code == 204, on.text

    support = await create_user(session, role=UserRole.support)
    await create_access_grant(
        session, user=support, guild=guild, access_level="read_write"
    )
    support_headers = get_auth_headers(support)
    support_key = await _key_headers(client, support_headers)
    assert (await client.get(initiatives, headers=support_headers)).status_code == 200
    refused = await client.get(initiatives, headers=support_key)
    assert refused.status_code == 403
    assert refused.json()["code"] == "COMMUNITY_API_KEYS_REFUSED"

    await guild_administration(session, guild, auth_options=["restrictions"])
    assert allowed(await client.get(roster, headers=seat_headers)) is True


async def test_a_key_addresses_only_the_guilds_that_take_it(
    client: AsyncClient, session: AsyncSession
):
    """A key pinned to no guild addresses every one the account belongs to, so
    the guild's answer cannot rest on what the key names. ``/me/*`` visits each
    guild itself rather than through the guild path, so it drops a guild that
    declines the member rather than being the way around the refusal, and a
    key limited to one guild visits that one and no other. A key is shown the
    communities it can address: listing one that would refuse it offers a door
    that does not open."""
    user = await create_user(session)
    names = {}
    guilds = {}
    for name in ("Open", "Other", "Closed"):
        guild = guilds[name] = await create_guild(session, creator=user, name=name)
        await create_guild_membership(
            session,
            user=user,
            guild=guild,
            role=CommunityRole.member,
            api_keys_allowed=name != "Closed",
        )
        initiative = await create_initiative(session, guild, user)
        project = await create_project(session, initiative, user)
        names[name] = project.name
    open_id, closed = guilds["Open"].id, guilds["Closed"]

    headers = get_auth_headers(user)
    key_headers = await _key_headers(client, headers)
    pinned_headers = await _key_headers(client, headers, community_id=open_id)

    reached = await client.get(f"/api/v1/c/{open_id}/initiatives", headers=key_headers)
    assert reached.status_code == 200
    refused = await client.get(
        f"/api/v1/c/{closed.id}/initiatives", headers=key_headers
    )
    assert refused.status_code == 403
    assert refused.json()["code"] == "COMMUNITY_API_KEYS_REFUSED"

    async def projects(credential: dict) -> set[str]:
        listed = await client.get("/api/v1/me/projects", headers=credential)
        assert listed.status_code == 200, listed.text
        return {p["name"] for p in listed.json()["items"]}

    async def communities(credential: dict) -> list[str]:
        listed = await client.get("/api/v1/communities", headers=credential)
        return [c["name"] for c in listed.json()["items"]]

    assert await projects(headers) == set(names.values())
    assert await projects(key_headers) == {names["Open"], names["Other"]}
    assert await projects(pinned_headers) == {names["Open"]}

    assert set(await communities(headers)) == {"Open", "Other", "Closed"}
    assert set(await communities(key_headers)) == {"Open", "Other"}
    assert await communities(pinned_headers) == ["Open"]

    # Without the ``restrictions`` option the setting needs, it declines nothing.
    await guild_administration(session, closed, auth_options=[])
    assert await projects(key_headers) == set(names.values())
