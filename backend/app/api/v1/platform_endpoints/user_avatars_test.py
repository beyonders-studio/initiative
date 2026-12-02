"""Integration tests for profile pictures.

Covers who may fetch a picture (anyone), who may set one (only its owner), and
who may take one down (its owner, or a platform moderator).
"""

import pytest
from httpx2 import AsyncClient
from sqlalchemy import text
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.image_headers import validate_image
from app.db.public_rls import platform_tier, role_name
from app.models.platform.notification import Notification, NotificationType
from app.models.platform.user import UserRole
from app.models.platform.user_avatar import AVATAR_SPEC, UserAvatar
from app.services.platform import user_avatars as service
from app.services.platform.user_avatars_test import jpeg, png
from app.testing import drain_notices
from app.testing.factories import (
    create_federated_identity,
    create_user,
    get_auth_headers,
)


async def _assume(session, tier: str, user_id: int) -> None:
    """Drop the connection to a real platform role with a request context, so
    the policies decide rather than the superuser fixture.

    Transaction-scoped, like ``set_rls_context``: this session is an
    ``app_user`` one, which reaches Postgres through the pooler, where a
    connection is only ever this caller's for the length of a transaction. So
    the read that follows has to stay inside the one this opens — no commit
    between the two.
    """
    await session.exec(
        text(
            "SELECT set_config('app.current_user_id', :uid, true), "
            "set_config('role', :role, true)"
        ),
        params={"uid": str(user_id), "role": role_name(platform_tier(tier))},
    )


async def _upload(client: AsyncClient, headers: dict, data: bytes | None = None):
    return await client.put(
        "/api/v1/me/avatar",
        headers=headers,
        files={"file": ("avatar.png", data or png(256, 256), "image/png")},
    )


async def _stored(session: AsyncSession, user_id: int) -> UserAvatar | None:
    return (
        await session.exec(select(UserAvatar).where(UserAvatar.user_id == user_id))
    ).first()


async def test_the_owner_sets_replaces_and_drops_a_picture_anyone_may_fetch(
    client: AsyncClient, session: AsyncSession, monkeypatch
):
    """A refused upload stores nothing. The serve route asks for no session,
    so a shared proxy may cache it, under the URL that was asked for: a digest
    that is no longer current, or a removed picture's, answers 404.
    ``avatar_url`` reads as the path this API serves and writes as a picture
    hosted elsewhere at an https address, so a read payload handed straight
    back, or any other address, is refused, and setting one drops the
    uploaded picture. Storing is an upsert keyed by user, not conditional on a
    read, and deleting the user takes the picture with it."""
    user = await create_user(session)
    await create_federated_identity(session, user)
    headers = get_auth_headers(user)

    for data, filename, status, detail in (
        (
            b'<svg xmlns="http://www.w3.org/2000/svg" width="256" height="256"/>',
            "a.svg",
            400,
            "USER_AVATAR_INVALID_IMAGE",
        ),
        (png(512, 512), "big.png", 400, "USER_AVATAR_TOO_LARGE_DIMENSIONS"),
        (png(256, 100), "wide.png", 400, "USER_AVATAR_NOT_SQUARE"),
        (b"", "empty.png", 400, "IMAGE_EMPTY"),
        (
            png(256, 256, pad=AVATAR_SPEC.max_bytes),
            "heavy.png",
            413,
            "IMAGE_TOO_LARGE",
        ),
    ):
        response = await client.put(
            "/api/v1/me/avatar",
            headers=headers,
            files={"file": (filename, data, "image/png")},
        )
        assert (response.status_code, response.json()["detail"]) == (
            status,
            detail,
        ), filename
    assert await _stored(session, user.id) is None

    response = await _upload(client, headers)
    assert response.status_code == 200
    body = response.json()
    stale = validate_image(AVATAR_SPEC, png(256, 256)).sha256
    assert body["avatar_url"] == f"/api/v1/users/{user.id}/avatar/{stale}"
    # The blob does not travel in the payload any more.
    assert "avatar_base64" not in body
    # The account's own record, as /me gives it: how it confirms a change.
    assert body["has_federated_identity"] is True
    assert body["has_password"] is True
    assert body["password_required"] is True

    served = await client.get(f"/api/v1/users/{user.id}/avatar/{stale}")
    assert served.status_code == 200
    assert served.headers["content-type"] == "image/png"
    assert served.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert served.headers["x-content-type-options"] == "nosniff"
    assert served.content == png(256, 256)

    await _upload(client, headers, jpeg(128, 128))
    current = validate_image(AVATAR_SPEC, jpeg(128, 128)).sha256
    assert (
        await client.get(f"/api/v1/users/{user.id}/avatar/{stale}")
    ).status_code == 404
    assert (
        await client.get(f"/api/v1/users/{user.id}/avatar/{current}")
    ).status_code == 200

    deleted = await client.delete("/api/v1/me/avatar", headers=headers)
    assert deleted.status_code == 204
    assert (
        await client.get(f"/api/v1/users/{user.id}/avatar/{current}")
    ).status_code == 404

    for refused in (
        f"/api/v1/users/{user.id}/avatar/{'ab' * 32}",
        "http://example.com/me.png",
        "data:image/png;base64,AAAA",
    ):
        response = await client.patch(
            "/api/v1/me", headers=headers, json={"avatar_url": refused}
        )
        assert response.status_code == 422, refused

    await _upload(client, headers)
    response = await client.patch(
        "/api/v1/me",
        headers=headers,
        json={"avatar_url": "https://idp.example/pic.png"},
    )
    assert response.status_code == 200
    assert response.json()["avatar_url"] == "https://idp.example/pic.png"
    assert await _stored(session, user.id) is None

    await service.store_avatar(
        session, user=user, avatar=validate_image(AVATAR_SPEC, png(256, 256))
    )
    await session.commit()

    # A second store whose read saw no picture still replaces the first.
    async def saw_nothing(*args, **kwargs):
        return None

    monkeypatch.setattr(service, "get_avatar", saw_nothing)
    await service.store_avatar(
        session, user=user, avatar=validate_image(AVATAR_SPEC, jpeg(256, 256))
    )
    await session.commit()
    rows = (
        await session.exec(select(UserAvatar).where(UserAvatar.user_id == user.id))
    ).all()
    assert len(rows) == 1
    assert rows[0].content_type == "image/jpeg"

    await session.exec(
        text("DELETE FROM public.users WHERE id = :uid"), params={"uid": user.id}
    )
    await session.commit()
    assert await _stored(session, user.id) is None


async def test_only_a_moderator_takes_someone_elses_picture_down_and_tells_them(
    client: AsyncClient, session: AsyncSession, role_session, monkeypatch
):
    """Below moderator the takedown is refused. Own-row is a database rule for
    writes: as ``app_user`` with another user's id in the request context, a
    delete or update of the picture touches no row, while reads are
    unconditional because the picture is public. The notice to the owner is
    written with the takedown, so a takedown whose notice fails leaves the
    picture in place."""
    from app.services.platform import notice_outbox

    owner = await create_user(session)
    other = await create_user(session)
    moderator = await create_user(session, role=UserRole.moderator)
    await _upload(client, get_auth_headers(owner))
    takedown = f"/api/v1/operator/users/{owner.id}/avatar"

    response = await client.delete(takedown, headers=get_auth_headers(other))
    assert response.status_code == 403
    assert await _stored(session, owner.id) is not None

    s = await role_session("app_user")
    await _assume(s, "member", other.id)
    deleted = await s.exec(
        text("DELETE FROM public.user_avatars WHERE user_id = :uid"),
        params={"uid": owner.id},
    )
    updated = await s.exec(
        text("UPDATE public.user_avatars SET sha256 = 'x' WHERE user_id = :uid"),
        params={"uid": owner.id},
    )
    await s.commit()
    assert deleted.rowcount == 0
    assert updated.rowcount == 0

    await _assume(s, "member", other.id)
    found = (
        await s.exec(
            text("SELECT sha256 FROM public.user_avatars WHERE user_id = :uid"),
            params={"uid": owner.id},
        )
    ).first()
    assert found is not None
    assert await _stored(session, owner.id) is not None

    async def boom(*args, **kwargs):
        raise RuntimeError("notification store is down")

    with monkeypatch.context() as patched:
        patched.setattr(notice_outbox, "enqueue", boom)
        with pytest.raises(RuntimeError):
            await client.delete(takedown, headers=get_auth_headers(moderator))
    assert await _stored(session, owner.id) is not None

    response = await client.delete(takedown, headers=get_auth_headers(moderator))
    assert response.status_code == 204
    assert await _stored(session, owner.id) is None
    await drain_notices()
    notifications = (
        await session.exec(select(Notification).where(Notification.user_id == owner.id))
    ).all()
    assert [n.type for n in notifications] == [NotificationType.avatar_removed]
