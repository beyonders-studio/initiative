"""Integration tests for /api/v1/push token registration.

These run through the real-role ``client`` (bare ``app_user`` login +
``SET ROLE platform_<tier>``), guarding the 0.54.0 regression where the
endpoints ran as the de-granted bare login role and failed with
``permission denied for table push_tokens``.
"""

from __future__ import annotations

from httpx2 import AsyncClient
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.platform import push_tokens as push_tokens_service
from app.testing import signed_in_headers
from app.testing.factories import create_user, get_auth_headers


async def test_a_sign_in_registers_one_device_and_unregisters_only_its_own(
    client: AsyncClient, session: AsyncSession
):
    """A device is registered in the person's own sign-in, never with a key,
    and is recorded against the session that registered it. A new token from
    the same sign-in replaces the one it held, so one account cannot pile up
    tokens the push relay will answer as dead; two devices are two sign-ins,
    and one registering leaves the other's. Unregistering removes only the
    caller's own tokens."""
    user = await create_user(session)
    other = await create_user(session)
    phone = await signed_in_headers(session, user)
    tablet = await signed_in_headers(session, user)

    create = await client.post(
        "/api/v1/me/api-keys",
        headers=get_auth_headers(user),
        json={"name": "Pinned"},
    )
    assert create.status_code == 201, create.text
    keyed = await client.post(
        "/api/v1/push/register",
        headers={"Authorization": f"Bearer {create.json()['secret']}"},
        json={"push_token": "key-push-token", "platform": "ios"},
    )
    assert keyed.status_code == 403
    assert keyed.json()["detail"] == "SESSION_REQUIRED"
    assert (
        await push_tokens_service.get_push_tokens_for_user(session, user_id=user.id)
        == []
    )

    for headers, token in (
        (phone, "first-push-token-abc"),
        (phone, "second-push-token-abc"),
        (tablet, "tablet-push-token-abc"),
    ):
        response = await client.post(
            "/api/v1/push/register",
            headers=headers,
            json={"push_token": token, "platform": "android"},
        )
        assert response.status_code == 200, response.text
        assert response.json() == {"status": "registered"}

    rows = await push_tokens_service.get_push_tokens_for_user(session, user_id=user.id)
    assert sorted(row.push_token for row in rows) == [
        "second-push-token-abc",
        "tablet-push-token-abc",
    ]
    for row in rows:
        await session.refresh(row)
        assert row.session_id is not None, row.push_token

    await client.request(
        "DELETE",
        "/api/v1/push/unregister",
        headers=get_auth_headers(other),
        json={"push_token": "second-push-token-abc"},
    )
    remaining = await push_tokens_service.get_push_tokens_for_user(
        session, user_id=user.id
    )
    assert sorted(t.push_token for t in remaining) == [
        "second-push-token-abc",
        "tablet-push-token-abc",
    ]

    unregister = await client.request(
        "DELETE",
        "/api/v1/push/unregister",
        headers=phone,
        json={"push_token": "second-push-token-abc"},
    )
    assert unregister.status_code == 200
    assert unregister.json() == {"status": "unregistered"}
    remaining = await push_tokens_service.get_push_tokens_for_user(
        session, user_id=user.id
    )
    assert [t.push_token for t in remaining] == ["tablet-push-token-abc"]
