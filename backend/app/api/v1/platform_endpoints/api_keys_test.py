"""
Integration tests for user-scoped API key endpoints.

Tests the API key endpoints at /api/v1/me/api-keys including:
- Listing API keys
- Creating API keys
- Deleting API keys
- Authentication with API keys
"""

import uuid
from datetime import UTC, datetime, timedelta

from httpx2 import AsyncClient
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.audit_events import AuditEventType
from app.core.config import INSTALL_HEADER
from app.models.platform.api_key import UserApiKey
from app.models.platform.guild import CommunityRole
from app.testing.audit import emitted
from app.testing.factories import (
    create_guild,
    create_guild_membership,
    create_user,
    get_auth_headers,
    signed_in_headers,
)


def _where(row: dict) -> tuple:
    return (
        row["actor_user_id"],
        row["target_user_id"],
        row["guild_id"],
        row["target"],
    )


async def test_create_list_and_delete_api_key(
    client: AsyncClient, session: AsyncSession, capfd
):
    """The routes want a signed-in caller. A key is minted, listed by its
    prefix only, and dropped; the audit record of each carries its scope and
    never the key's name. A key that does not exist, or is another user's,
    reads as absent, and nothing is recorded."""
    for method, path in (
        ("POST", "/api/v1/me/api-keys"),
        ("GET", "/api/v1/me/api-keys"),
        ("DELETE", "/api/v1/me/api-keys/1"),
    ):
        body = {"name": "Unauthorized Key"} if method == "POST" else None
        response = await client.request(method, path, json=body)
        assert response.status_code == 401, (method, path)

    user = await create_user(session, email="test@example.com")
    user_id = user.id
    headers = get_auth_headers(user)

    empty = await client.get("/api/v1/me/api-keys", headers=headers)
    assert empty.status_code == 200
    assert empty.json()["keys"] == []
    capfd.readouterr()

    response = await client.post(
        "/api/v1/me/api-keys",
        headers=headers,
        json={"name": "Test API Key", "expires_at": None},
    )
    assert response.status_code == 201
    data = response.json()
    assert data["api_key"]["name"] == "Test API Key"
    assert data["api_key"]["is_active"] is True
    assert data["secret"].startswith("ppk_")
    assert len(data["secret"]) > 20
    key_id = data["api_key"]["id"]

    created = emitted(capfd, AuditEventType.API_KEY_CREATED)
    assert [_where(row) for row in created] == [
        (user_id, user_id, None, {"type": "user_api_key", "id": key_id})
    ]
    assert created[0]["detail"] == {
        "read_only": False,
        "expires_at": None,
        "guild_bound": False,
        "resource_type": None,
    }

    await client.post("/api/v1/me/api-keys", headers=headers, json={"name": "Key 2"})
    listed = await client.get("/api/v1/me/api-keys", headers=headers)
    assert listed.status_code == 200
    keys = {key["name"]: key for key in listed.json()["keys"]}
    assert set(keys) == {"Test API Key", "Key 2"}
    assert keys["Test API Key"]["token_prefix"] == data["secret"][:12]
    assert "secret" not in keys["Test API Key"]

    missing = await client.delete("/api/v1/me/api-keys/99999", headers=headers)
    assert missing.status_code == 404
    assert missing.json()["detail"] == "USER_API_KEY_NOT_FOUND"
    other = await create_user(session, email="user2@example.com")
    capfd.readouterr()
    refused = await client.delete(
        f"/api/v1/me/api-keys/{key_id}", headers=get_auth_headers(other)
    )
    assert refused.status_code == 404
    assert emitted(capfd, AuditEventType.API_KEY_DELETED) == []

    delete_response = await client.delete(
        f"/api/v1/me/api-keys/{key_id}", headers=headers
    )
    assert delete_response.status_code == 204
    deleted = emitted(capfd, AuditEventType.API_KEY_DELETED)
    assert [_where(row) for row in deleted] == [
        (user_id, user_id, None, {"type": "user_api_key", "id": key_id})
    ]

    list_response = await client.get("/api/v1/me/api-keys", headers=headers)
    assert [key["name"] for key in list_response.json()["keys"]] == ["Key 2"]


async def test_a_key_authenticates_until_the_password_changes(
    client: AsyncClient, session: AsyncSession, capfd
):
    """A key signs its owner in, and its use is recorded, though a key used
    again within the hour is not rewritten. One created without an expiry
    never expires, and a far-future expiry is kept verbatim (no enforced
    ceiling) — revocation is the kill switch. A read_only key may issue safe
    reads but is refused on any write, which is recorded against the key that
    overreached. Changing the password, a credential reset, deactivates the
    outstanding keys."""
    user = await create_user(session, email="test@example.com")
    headers = get_auth_headers(user)

    create_response = await client.post(
        "/api/v1/me/api-keys", headers=headers, json={"name": "Forever"}
    )
    assert create_response.status_code == 201
    assert create_response.json()["api_key"]["expires_at"] is None
    api_key_headers = {"Authorization": f"Bearer {create_response.json()['secret']}"}

    auth_response = await client.get("/api/v1/me", headers=api_key_headers)
    assert auth_response.status_code == 200
    assert auth_response.json()["email"] == "test@example.com"
    key = (
        await session.exec(select(UserApiKey).where(UserApiKey.user_id == user.id))
    ).one()
    first_use = key.last_used_at
    assert first_use is not None
    await client.get("/api/v1/me", headers=api_key_headers)
    await session.refresh(key)
    assert key.last_used_at == first_use
    key.last_used_at = first_use - timedelta(hours=2)
    session.add(key)
    await session.commit()
    await client.get("/api/v1/me", headers=api_key_headers)
    await session.refresh(key)
    assert key.last_used_at > first_use

    far = (datetime.now(UTC) + timedelta(days=3650)).isoformat()
    long_lived = await client.post(
        "/api/v1/me/api-keys",
        headers=headers,
        json={"name": "Far", "expires_at": far},
    )
    returned = datetime.fromisoformat(long_lived.json()["api_key"]["expires_at"])
    expected = datetime.fromisoformat(far)
    assert abs((returned - expected).total_seconds()) < 5

    create = await client.post(
        "/api/v1/me/api-keys",
        headers=headers,
        json={"name": "RO", "read_only": True},
    )
    assert create.status_code == 201
    assert create.json()["api_key"]["read_only"] is True
    ro_headers = {"Authorization": f"Bearer {create.json()['secret']}"}
    read = await client.get("/api/v1/me", headers=ro_headers)
    assert read.status_code == 200
    emitted(capfd)
    write = await client.post(
        "/api/v1/me/api-keys", headers=ro_headers, json={"name": "nope"}
    )
    assert write.status_code == 403
    assert write.json()["detail"] == "USER_API_KEY_READ_ONLY"
    (line,) = emitted(capfd, AuditEventType.API_KEY_SCOPE_VIOLATION)
    assert line["target"] == {"type": "api_key", "id": create.json()["api_key"]["id"]}
    assert line["detail"]["scope"] == "read_only"

    changed = await client.patch(
        "/api/v1/me",
        headers=await signed_in_headers(session, user, proved_with=["pwd"]),
        json={"password": "brand-new-secret-123"},
    )
    assert changed.status_code == 200
    for key_headers in (api_key_headers, ro_headers):
        after = await client.get("/api/v1/me", headers=key_headers)
        assert after.status_code == 401


async def test_guild_bound_key_is_pinned_to_its_guild(
    client: AsyncClient, session: AsyncSession, capfd
):
    """A guild-bound key reaches only its own guild; a different guild the user
    is otherwise a member of is refused (proving the block is the key pin).
    Its audit record says which community it is bound to. Scoping a key to a
    guild the caller doesn't belong to, or to no guild at all, is refused
    rather than minting a key that could never reach its claimed scope. Keys
    and account addresses are managed in the person's own sign-in, never with
    a key. A key names one resource only in its community and of a tool that
    serves a feed; anything else is refused before any key is made."""
    user = await create_user(session, email="pinned@example.com")
    guild_a = await create_guild(session, creator=user)
    guild_b = await create_guild(session, creator=user)
    await create_guild_membership(
        session, user=user, guild=guild_a, role=CommunityRole.member
    )
    await create_guild_membership(
        session, user=user, guild=guild_b, role=CommunityRole.member
    )
    stranger_guild = await create_guild(session)
    headers = get_auth_headers(user)
    user_id, guild_a_id = user.id, guild_a.id
    capfd.readouterr()

    create = await client.post(
        "/api/v1/me/api-keys",
        headers=headers,
        json={"name": "GuildA", "community_id": guild_a.id, "read_only": True},
    )
    assert create.json()["api_key"]["community_id"] == guild_a.id
    key_id = create.json()["api_key"]["id"]
    created = emitted(capfd, AuditEventType.API_KEY_CREATED)
    assert [_where(row) for row in created] == [
        (user_id, user_id, guild_a_id, {"type": "user_api_key", "id": key_id})
    ]
    assert created[0]["detail"] == {
        "read_only": True,
        "expires_at": None,
        "guild_bound": True,
        "resource_type": None,
    }
    key_headers = {"Authorization": f"Bearer {create.json()['secret']}"}

    own = await client.get(f"/api/v1/c/{guild_a.id}/initiatives/", headers=key_headers)
    assert own.status_code == 200
    other = await client.get(
        f"/api/v1/c/{guild_b.id}/initiatives/", headers=key_headers
    )
    assert other.status_code == 403
    assert other.json()["detail"] == "COMMUNITY_ACCESS_DENIED"
    # The same user's session JWT reaches guild B — so the block was the key
    # pin, not a membership problem.
    jwt_other = await client.get(
        f"/api/v1/c/{guild_b.id}/initiatives/", headers=headers
    )
    assert jwt_other.status_code == 200

    for community_id in (stranger_guild.id, 999999):
        response = await client.post(
            "/api/v1/me/api-keys",
            headers=headers,
            json={"name": "Sneaky", "community_id": community_id},
        )
        assert response.status_code == 403, community_id
        assert response.json()["detail"] == "USER_API_KEY_COMMUNITY_FORBIDDEN"

    pinned = await client.post(
        "/api/v1/me/api-keys",
        headers=headers,
        json={"name": "Pinned", "community_id": guild_a.id},
    )
    assert pinned.status_code == 201, pinned.text
    pinned_headers = {"Authorization": f"Bearer {pinned.json()['secret']}"}
    for method, path, body in (
        ("POST", "/api/v1/me/api-keys", {"name": "Wider"}),
        ("DELETE", "/api/v1/me/api-keys/1", None),
        ("POST", "/api/v1/me/emails", {"email": "elsewhere@example.com"}),
        ("POST", "/api/v1/me/emails/1/remove", {}),
        ("PUT", "/api/v1/me/emails/1/primary", {}),
    ):
        response = await client.request(method, path, headers=pinned_headers, json=body)
        assert response.status_code == 403, (method, path)
        assert response.json()["detail"] == "SESSION_REQUIRED"

    async def _key_count() -> int:
        return len(
            (
                await session.exec(
                    select(UserApiKey).where(UserApiKey.user_id == user_id)
                )
            ).all()
        )

    before = await _key_count()
    for body in (
        {"resource_type": "calendar", "resource_id": 1},
        {"community_id": guild_a_id, "resource_type": "project", "resource_id": 1},
        {"community_id": guild_a_id, "resource_type": "calendar"},
    ):
        refused = await client.post(
            "/api/v1/me/api-keys", headers=headers, json={"name": "k", **body}
        )
        assert refused.status_code == 422, body
    assert await _key_count() == before


async def test_a_phone_keeps_one_key_for_its_widgets_while_it_is_signed_in(
    client: AsyncClient, session: AsyncSession
):
    """Made by the app for the install asking, and only there; listed with its
    device rather than among the account's keys; read by the widget routes
    and nothing else, while the install is signed in. Making it again
    replaces it."""
    user = await create_user(session, email="phone-widgets@example.com")
    install = uuid.uuid4()
    app_headers = {
        "Origin": "https://studio.beyonders.initiative",
        INSTALL_HEADER: str(install),
    }
    signed_in = await client.post(
        "/api/v1/auth/token",
        data={
            "username": "phone-widgets@example.com",
            "password": "testpassword123",
            "device_name": "phone",
        },
        headers=app_headers,
    )
    assert signed_in.status_code == 200, signed_in.text
    phone = app_headers | {
        "Authorization": f"Bearer {signed_in.json()['access_token']}"
    }
    body = {"name": "Phone widgets", "device": True}

    browser = await client.post(
        "/api/v1/me/api-keys", headers=get_auth_headers(user), json=body
    )
    assert browser.status_code == 400
    assert browser.json()["detail"] == "USER_API_KEY_DEVICE_ONLY"
    first = await client.post("/api/v1/me/api-keys", headers=phone, json=body)
    made = await client.post("/api/v1/me/api-keys", headers=phone, json=body)
    assert first.status_code == made.status_code == 201, made.text
    rows = (
        await session.exec(select(UserApiKey).where(UserApiKey.user_id == user.id))
    ).all()
    assert [(row.install_id, row.read_only) for row in rows] == [(install, True)]

    assert (await client.get("/api/v1/me/api-keys", headers=phone)).json()["keys"] == []
    listed = (await client.get("/api/v1/auth/sessions", headers=phone)).json()
    devices = [row for row in listed if row["device"]]
    assert [row["widgets"] for row in listed] == [row["device"] for row in listed]
    assert len(devices) == 1

    key = {"Authorization": f"Bearer {made.json()['secret']}"}
    widget = await client.get("/api/v1/me/widgets/progress", headers=key)
    assert widget.status_code == 200, widget.text
    assert widget.json()["v"] == 2
    assert (await client.get("/api/v1/me/tasks", headers=key)).status_code == 403
    assert (
        await client.get("/api/v1/me/widgets/progress", headers=phone)
    ).status_code == 403
    stale = {"Authorization": f"Bearer {first.json()['secret']}"}
    assert (
        await client.get("/api/v1/me/widgets/progress", headers=stale)
    ).status_code == 401

    ended = await client.delete(
        f"/api/v1/auth/sessions/{devices[0]['id']}", headers=phone
    )
    assert ended.status_code == 204
    assert (
        await client.get("/api/v1/me/widgets/progress", headers=key)
    ).status_code == 401

    # Signing in there again leaves the ended key ended.
    again = await client.post(
        "/api/v1/auth/token",
        data={
            "username": "phone-widgets@example.com",
            "password": "testpassword123",
            "device_name": "phone",
        },
        headers=app_headers,
    )
    assert again.status_code == 200, again.text
    assert (
        await client.get("/api/v1/me/widgets/progress", headers=key)
    ).status_code == 401
    rows = (
        await session.exec(select(UserApiKey).where(UserApiKey.user_id == user.id))
    ).all()
    assert rows == []
