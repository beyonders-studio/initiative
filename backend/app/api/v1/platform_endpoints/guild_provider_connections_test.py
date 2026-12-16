"""What a community can say about who signs in, and what it cannot.

The shape under test: **the operator holds providers, a community connects to
one.** So nothing here takes an issuer, a client id or a secret, a community
sees only the providers it is allowed to, and the narrowing it sets is what
decides whether somebody arriving is one of theirs.
"""

import json

from httpx2 import AsyncClient
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.audit_events import AuditEventType
from app.core.login_methods import LoginMethod
from app.core.messages import AuthProviderMessages, GuildMessages
from app.core.rules import SURFACE_CUSTOM_ROLES, SetBy, SignInRequirement
from app.models.platform.guild import CommunityRole
from app.services.platform import rules
from app.testing import emitted
from app.testing.factories import (
    create_auth_provider,
    create_guild,
    create_guild_membership,
    create_guild_provider_connection,
    create_user,
    get_auth_headers,
    guild_administration,
)


async def _seat(session: AsyncSession, *, auth_options: list[str] | None = None):
    """A community with somebody in the seat that decides who may enter."""
    admin = await create_user(session)
    kwargs = {} if auth_options is None else {"auth_options": auth_options}
    guild = await create_guild(session, creator=admin, **kwargs)
    await create_guild_membership(
        session, user=admin, guild=guild, role=CommunityRole.superadmin
    )
    return admin, guild


def _base(guild_id: int) -> str:
    return f"/api/v1/communities/{guild_id}/auth/connections"


async def test_the_seat_connects_narrows_and_disconnects(
    client: AsyncClient, session: AsyncSession, capfd
):
    """Each change is recorded against the community; the claim and the
    values that count are strings, named but never copied, and an edit that
    changes nothing records nothing.

    The picker is every way in the deployment offers, by name only: they are
    all public sign-in buttons, and what a community decides is which
    arrivals are its own. An enabled connection says who counts, and a
    community connects to a provider once. Somebody else's connection is
    indistinguishable from one that is not there. Running a community is not
    the seat that decides who may enter it, and a refused connection records
    nothing. Without the operator's grant the whole surface 404s."""
    admin, guild = await _seat(session)
    provider = await create_auth_provider(session, slug="google", display_name="Google")
    headers = get_auth_headers(admin)
    admin_id, guild_id, provider_id = admin.id, guild.id, provider.id
    capfd.readouterr()

    created = await client.post(
        _base(guild.id),
        headers=headers,
        json={"provider_id": provider.id, "claim": "hd", "claim_values": ["morels.me"]},
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["provider_display_name"] == "Google"
    assert body["claim"] == "hd"
    assert body["claim_values"] == ["morels.me"]
    # Nothing about the provider's internals comes back on a community's
    # surface, because a community holds none of it.
    assert "issuer" not in body
    assert "client_id" not in body

    listed = await client.get(_base(guild.id), headers=headers)
    assert [row["provider_slug"] for row in listed.json()["items"]] == ["google"]

    same = await client.patch(
        f"{_base(guild.id)}/{body['id']}",
        headers=headers,
        json={"enabled": True, "auto_join": False},
    )
    assert same.status_code == 200, same.text

    narrowed = await client.patch(
        f"{_base(guild.id)}/{body['id']}",
        headers=headers,
        json={"claim_values": ["morels.me", "morels.dev"], "auto_join": True},
    )
    assert narrowed.status_code == 200, narrowed.text
    assert narrowed.json()["claim_values"] == ["morels.me", "morels.dev"]

    gone = await client.delete(f"{_base(guild.id)}/{body['id']}", headers=headers)
    assert gone.status_code == 204, gone.text
    assert (await client.get(_base(guild.id), headers=headers)).json()["items"] == []

    written = emitted(capfd)
    target = {"type": "guild_provider_connection", "id": body["id"]}
    by_type = {}
    for row in written:
        by_type.setdefault(row["event_type"], []).append(row)
    for event in (
        AuditEventType.GUILD_PROVIDER_CONNECTED,
        AuditEventType.GUILD_PROVIDER_CONNECTION_UPDATED,
        AuditEventType.GUILD_PROVIDER_DISCONNECTED,
    ):
        rows = by_type[event.value]
        assert [(r["actor_user_id"], r["guild_id"], r["target"]) for r in rows] == [
            (admin_id, guild_id, target)
        ], event
        assert rows[0]["detail"]["provider_id"] == provider_id
    born = by_type[AuditEventType.GUILD_PROVIDER_CONNECTED.value][0]["detail"]
    assert {"provider_id", "claim", "claim_values", "enabled"} <= set(born["changed"])
    assert "claim" not in born["values"]
    assert "claim_values" not in born["values"]
    assert born["values"]["enabled"] == {"from": None, "to": True}
    moved = by_type[AuditEventType.GUILD_PROVIDER_CONNECTION_UPDATED.value][0]
    assert set(moved["detail"]["changed"]) == {"claim_values", "auto_join"}
    assert "claim_values" not in moved["detail"]["values"]
    assert moved["detail"]["values"]["auto_join"] == {"from": False, "to": True}
    assert "morels.me" not in json.dumps(written)

    theirs = await create_auth_provider(
        session, slug="acme-okta", display_name="Acme Okta"
    )
    await create_guild_provider_connection(session, guild=guild, provider=theirs)
    available = await client.get(f"{_base(guild_id)}/available", headers=headers)
    assert available.status_code == 200, available.text
    names = {row["display_name"] for row in available.json()["items"]}
    assert {"Google", "Acme Okta"} <= names
    assert provider_id in {row["id"] for row in available.json()["items"]}
    # A community picks by name. No issuer, no client, no secret.
    row = next(r for r in available.json()["items"] if r["display_name"] == "Google")
    assert set(row) == {"id", "display_name", "icon", "login_ready"}

    # A narrowing is both halves or neither; half of one narrows nothing.
    half = await client.post(
        _base(guild_id),
        headers=headers,
        json={"provider_id": provider_id, "claim": "hd", "claim_values": []},
    )
    assert half.status_code == 422, half.text
    assert half.json()["code"] == AuthProviderMessages.CONNECTION_HALF_NARROWED

    # And neither half is refused too, while the connection is on:
    # communities here are separate tenants, so a provider vouching for
    # somebody is not the same as them belonging to this one.
    neither = await client.post(
        _base(guild_id), headers=headers, json={"provider_id": provider_id}
    )
    assert neither.status_code == 422, neither.text
    assert neither.json()["code"] == AuthProviderMessages.CONNECTION_NEEDS_NARROWING

    # Off, it may name nobody: that is how a community declines the
    # deployment's answer for a provider, and it admits nobody by being off.
    declined = await client.post(
        _base(guild_id),
        headers=headers,
        json={"provider_id": provider_id, "enabled": False},
    )
    assert declined.status_code == 201, declined.text
    assert declined.json()["claim"] is None

    # Two narrowings of one provider would be two answers to one question.
    again = await client.post(
        _base(guild_id),
        headers=headers,
        json={
            "provider_id": provider_id,
            "claim": "hd",
            "claim_values": ["example.com"],
        },
    )
    assert again.status_code == 409, again.text
    assert again.json()["code"] == AuthProviderMessages.CONNECTION_EXISTS

    _, other_guild = await _seat(session)
    elsewhere = await create_guild_provider_connection(
        session, guild=other_guild, provider=theirs
    )
    response = await client.patch(
        f"{_base(guild_id)}/{elsewhere.id}",
        headers=headers,
        json={"enabled": False},
    )
    assert response.status_code == 404, response.text
    assert response.json()["code"] == AuthProviderMessages.CONNECTION_NOT_FOUND

    ordinary = await create_user(session)
    await create_guild_membership(
        session, user=ordinary, guild=guild, role=CommunityRole.admin
    )
    ordinary_headers = get_auth_headers(ordinary)
    okta = await create_auth_provider(session, slug="okta")
    capfd.readouterr()
    assert (
        await client.get(_base(guild_id), headers=ordinary_headers)
    ).status_code == 200
    refused = await client.post(
        _base(guild_id),
        headers=ordinary_headers,
        json={"provider_id": okta.id, "claim": "hd", "claim_values": ["example.com"]},
    )
    assert refused.status_code == 403, refused.text
    assert emitted(capfd, AuditEventType.GUILD_PROVIDER_CONNECTED) == []

    # The connections a community already has are left intact, so its members
    # keep signing in through them.
    await guild_administration(session, guild, auth_options=[])
    assert (await client.get(_base(guild_id), headers=headers)).status_code == 404
    assert (
        await client.get(f"{_base(guild_id)}/available", headers=headers)
    ).status_code == 404
    assert (
        await client.delete(
            f"{_base(guild_id)}/{declined.json()['id']}", headers=headers
        )
    ).status_code == 404


# ── What a requirement keeps ───────────────────────────────────────────────


async def test_a_requirement_keeps_the_connections_it_needs(
    client: AsyncClient, session: AsyncSession
):
    """A provider either half of the community requires cannot be disconnected
    or disabled, and nor can the last connection that answers a requirement
    for any of its own; one of several can go."""
    admin, guild = await _seat(session)
    headers = get_auth_headers(admin)
    provider = await create_auth_provider(session, slug="corp")
    connection = await create_guild_provider_connection(
        session, guild=guild, provider=provider
    )
    url = f"{_base(guild.id)}/{connection.id}"

    for half in ("", "guest_"):
        await rules.put(
            session,
            f"{half}auth_policy",
            SignInRequirement("required", provider.id),
            guild_id=guild.id,
        )
        await session.commit()
        response = await client.delete(url, headers=headers)
        assert response.status_code == 409, (half, response.text)
        assert response.json()["code"] == AuthProviderMessages.IN_USE, half
        if not half:
            disabled = await client.patch(url, headers=headers, json={"enabled": False})
            assert disabled.status_code == 409, disabled.text
            assert disabled.json()["code"] == AuthProviderMessages.IN_USE
        await rules.put(
            session, f"{half}auth_policy", SignInRequirement(), guild_id=guild.id
        )

    await rules.put(
        session,
        "auth_policy",
        SignInRequirement("required", None, frozenset({LoginMethod.sso})),
        guild_id=guild.id,
    )
    await session.commit()
    last = await client.delete(url, headers=headers)
    assert last.status_code == 409, last.text
    assert last.json()["code"] == AuthProviderMessages.IN_USE

    second = await create_auth_provider(session, slug="second")
    await create_guild_provider_connection(session, guild=guild, provider=second)
    response = await client.delete(url, headers=headers)
    assert response.status_code == 204, response.text


async def test_the_seat_orders_the_groups_that_give_custom_roles(
    client: AsyncClient, session: AsyncSession
):
    """Rules naming which custom role a group gives: added after the others,
    put in a new order, and closed with the rest of the community's custom
    roles."""
    admin, guild = await _seat(session)
    provider = await create_auth_provider(session, slug="corp")
    await create_guild_provider_connection(session, guild=guild, provider=provider)
    await session.commit()
    headers = get_auth_headers(admin)
    roles = f"/api/v1/c/{guild.id}/custom-roles"
    doors = (
        await client.post(
            roles,
            headers=headers,
            json={"name": "Doors", "base_rung": "member", "surfaces": ["invites"]},
        )
    ).json()["id"]
    url = f"/api/v1/communities/{guild.id}/auth/role-rules"

    ids = []
    for group in ("staff", "crew"):
        made = await client.post(
            url,
            headers=headers,
            json={"provider_id": provider.id, "claim_value": group, "role_id": doors},
        )
        assert made.status_code == 201, made.text
        ids.append(made.json()["id"])
    # A sign-in matches a group whatever its capitals, so a rule does too.
    again = await client.post(
        url,
        headers=headers,
        json={"provider_id": provider.id, "claim_value": "Staff", "role_id": doors},
    )
    assert again.status_code == 409

    ordered = await client.put(
        f"{url}/order", headers=headers, json={"rule_ids": list(reversed(ids))}
    )
    assert ordered.status_code == 200, ordered.text
    assert [r["claim_value"] for r in ordered.json()["items"]] == ["crew", "staff"]

    # A rule's group is changed in place, and still cannot repeat another's.
    renamed = await client.patch(
        f"{url}/{ids[0]}", headers=headers, json={"claim_value": " deck "}
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["claim_value"] == "deck"
    taken = await client.patch(
        f"{url}/{ids[0]}", headers=headers, json={"claim_value": "CREW"}
    )
    assert taken.status_code == 409, taken.text
    blank = await client.patch(
        f"{url}/{ids[0]}", headers=headers, json={"claim_value": "   "}
    )
    assert blank.status_code == 422, blank.text

    await rules.put(
        session,
        SURFACE_CUSTOM_ROLES,
        False,
        guild_id=guild.id,
        set_by=SetBy.deployment,
    )
    await session.commit()
    closed = await client.delete(f"{url}/{ids[0]}", headers=headers)
    assert closed.status_code == 403
    assert closed.json()["code"] == GuildMessages.COMMUNITY_SURFACE_CLOSED
    unchanged = await client.patch(
        f"{url}/{ids[0]}", headers=headers, json={"claim_value": "galley"}
    )
    assert unchanged.status_code == 403
