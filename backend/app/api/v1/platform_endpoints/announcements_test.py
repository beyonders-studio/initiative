"""Integration tests for /api/v1/announcements."""

from __future__ import annotations

import struct
from datetime import UTC, datetime, timedelta

import pytest
from httpx2 import AsyncClient
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.platform.announcement import (
    Announcement,
    AnnouncementImage,
    AnnouncementReadReceipt,
)
from app.models.platform.user import UserRole
from app.testing.factories import create_user, get_auth_headers


@pytest.fixture(autouse=True)
def _no_shipped_builtins(monkeypatch):
    """See the service suite: what this build ships is not this suite's subject."""
    from app.core import builtin_announcements as builtins_module
    from app.services.platform import announcements as service

    monkeypatch.setattr(builtins_module, "BUILTIN_ANNOUNCEMENTS", ())
    monkeypatch.setattr(service, "BUILTIN_ANNOUNCEMENTS", ())


def _png(width: int = 8, height: int = 8, padding: int = 0) -> bytes:
    return (
        b"\x89PNG\r\n\x1a\n"
        + struct.pack(">I", 13)
        + b"IHDR"
        + struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
        + b"\x00" * padding
    )


def _body(**overrides) -> dict:
    payload = {
        "title": "Board view is new",
        "category": "feature",
        "sections": [{"heading": "Look", "body": "At this"}],
        "published_at": (datetime.now(UTC) - timedelta(minutes=1)).isoformat(),
    }
    payload.update(overrides)
    return payload


async def _author(session: AsyncSession):
    user = await create_user(session, role=UserRole.operator)
    return user, get_auth_headers(user)


async def test_a_reader_sees_only_what_is_published_for_them(
    client: AsyncClient, session: AsyncSession
):
    """Not a draft, not a scheduled notice, and not one for existing accounts
    when the account was made since it was published. Pages and a trigger
    route survive the round trip."""
    _, author_headers = await _author(session)
    published = datetime.now(UTC) - timedelta(days=7)
    reader = await create_user(session)
    reader.created_at = published - timedelta(days=1)
    newcomer = await create_user(session)
    newcomer.created_at = published + timedelta(days=1)
    session.add_all([reader, newcomer])
    await session.commit()

    for body in (
        _body(
            trigger_route="/c/*/i/*/projects/**",
            sections=[
                {"heading": "First", "body": "one"},
                {"heading": "Second", "body": "two", "starts_page": True},
            ],
        ),
        _body(title="Drafted", published_at=None),
        _body(
            title="Scheduled",
            published_at=(datetime.now(UTC) + timedelta(days=1)).isoformat(),
        ),
        _body(
            title="For those who were here",
            published_at=published.isoformat(),
            audience_accounts="existing",
        ),
    ):
        created = await client.post(
            "/api/v1/announcements/operator", headers=author_headers, json=body
        )
        assert created.status_code == 201, created.text
    assert created.json()["audience_accounts"] == "existing"

    listed = await client.get(
        "/api/v1/announcements", headers=get_auth_headers(newcomer)
    )
    assert listed.status_code == 200
    items = listed.json()["items"]
    assert [item["title"] for item in items] == ["Board view is new"]
    item = items[0]
    assert item["key"].startswith("db:")
    assert item["is_builtin"] is False
    assert item["trigger_route"] == "/c/*/i/*/projects/**"
    assert [section["heading"] for section in item["sections"]] == ["First", "Second"]
    assert [section["starts_page"] for section in item["sections"]] == [False, True]

    listed = await client.get("/api/v1/announcements", headers=get_auth_headers(reader))
    assert {item["title"] for item in listed.json()["items"]} == {
        "Board view is new",
        "For those who were here",
    }


async def test_dismissing_removes_it_from_the_next_fetch(
    client: AsyncClient, session: AsyncSession
):
    """Seeing a notice keeps it; dismissing it removes it, and seeing it again
    neither undoes the dismissal nor moves its date. A notice that asks for two
    dismissals survives the first. A receipt names a notice that exists, by a
    key that parses."""
    _, author_headers = await _author(session)
    reader = await create_user(session)
    reader_headers = get_auth_headers(reader)

    created = await client.post(
        "/api/v1/announcements/operator", headers=author_headers, json=_body()
    )
    key = created.json()["key"]

    seen = await client.post(
        f"/api/v1/announcements/{key}/seen", headers=reader_headers
    )
    assert seen.status_code == 204
    still_there = await client.get("/api/v1/announcements", headers=reader_headers)
    assert len(still_there.json()["items"]) == 1

    dismissed = await client.post(
        f"/api/v1/announcements/{key}/dismiss", headers=reader_headers
    )
    assert dismissed.status_code == 204

    async def archive() -> list[dict]:
        listed = await client.get(
            "/api/v1/announcements",
            headers=reader_headers,
            params={"include_dismissed": True},
        )
        return listed.json()["items"]

    dismissed_at = (await archive())[0]["dismissed_at"]
    assert dismissed_at is not None
    seen_again = await client.post(
        f"/api/v1/announcements/{key}/seen", headers=reader_headers
    )
    assert seen_again.status_code == 204

    after = await client.get("/api/v1/announcements", headers=reader_headers)
    assert after.json()["items"] == []
    assert [(item["title"], item["dismissed_at"]) for item in await archive()] == [
        ("Board view is new", dismissed_at)
    ]

    twice = await client.post(
        "/api/v1/announcements/operator",
        headers=author_headers,
        json=_body(dismissals_required=2),
    )
    key = twice.json()["key"]
    await client.post(f"/api/v1/announcements/{key}/dismiss", headers=reader_headers)
    after_one = await client.get("/api/v1/announcements", headers=reader_headers)
    assert len(after_one.json()["items"]) == 1
    assert after_one.json()["items"][0]["dismiss_count"] == 1
    await client.post(f"/api/v1/announcements/{key}/dismiss", headers=reader_headers)
    after_two = await client.get("/api/v1/announcements", headers=reader_headers)
    assert after_two.json()["items"] == []

    missing = await client.post(
        "/api/v1/announcements/db:424242/dismiss", headers=reader_headers
    )
    assert missing.status_code == 404
    assert missing.json()["detail"] == "ANNOUNCEMENT_NOT_FOUND"
    malformed = await client.post(
        "/api/v1/announcements/whatever/dismiss", headers=reader_headers
    )
    assert malformed.status_code == 422


async def test_an_author_on_their_own_tier_writes_edits_and_deletes(
    client: AsyncClient, session: AsyncSession
):
    """Writing needs the capability. Authoring runs on the author's platform
    tier: a draft is written, read back in the operator list and edited there;
    an edit publishes and unpublishes, and one that does not mention the date
    leaves it published; deleting a notice takes every reader's receipt for it
    along. A notice needs a section with something in it, a section picture is
    a path or an http URL, and a trigger route is a path."""
    member = await create_user(session, role=UserRole.member)
    moderator = await create_user(session, role=UserRole.moderator)
    for user in (member, moderator):
        response = await client.post(
            "/api/v1/announcements/operator",
            headers=get_auth_headers(user),
            json=_body(),
        )
        assert response.status_code == 403
    listed = await client.get(
        "/api/v1/announcements/operator", headers=get_auth_headers(member)
    )
    assert listed.status_code == 403

    reader = await create_user(session)
    reader_id = reader.id
    reader_headers = get_auth_headers(reader)

    async def titles() -> list[str]:
        listed = await client.get("/api/v1/announcements", headers=reader_headers)
        return [item["title"] for item in listed.json()["items"]]

    for tier in (UserRole.operator, UserRole.owner):
        author_headers = get_auth_headers(await create_user(session, role=tier))
        operator = "/api/v1/announcements/operator"

        for invalid in (
            _body(sections=[{"heading": "   "}]),
            _body(sections=[{"body": "x", "image_url": "javascript:alert(1)"}]),
            _body(trigger_route="https://elsewhere.example/x"),
        ):
            response = await client.post(operator, headers=author_headers, json=invalid)
            assert response.status_code == 422, (tier, invalid)

        draft = await client.post(
            operator,
            headers=author_headers,
            json=_body(title="Still drafting", published_at=None),
        )
        assert draft.status_code == 201, draft.text
        draft_id = draft.json()["id"]
        assert await titles() == []
        published = await client.patch(
            f"{operator}/{draft_id}",
            headers=author_headers,
            json={
                "published_at": (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
            },
        )
        assert published.status_code == 200, published.text
        edited = await client.patch(
            f"{operator}/{draft_id}", headers=author_headers, json={"title": "Drafted"}
        )
        assert edited.status_code == 200, edited.text
        listed = await client.get(operator, headers=author_headers)
        assert "Drafted" in {item["title"] for item in listed.json()["items"]}
        assert await titles() == ["Drafted"]
        await client.patch(
            f"{operator}/{draft_id}",
            headers=author_headers,
            json={"clear_published_at": True},
        )
        assert await titles() == []

        live = await client.post(operator, headers=author_headers, json=_body())
        live_id, key = live.json()["id"], live.json()["key"]
        dismissed = await client.post(
            f"/api/v1/announcements/{key}/dismiss", headers=reader_headers
        )
        assert dismissed.status_code == 204

        deleted = await client.delete(f"{operator}/{live_id}", headers=author_headers)
        assert deleted.status_code == 204, deleted.text
        session.expire_all()
        assert await session.get(Announcement, live_id) is None
        assert await session.get(AnnouncementReadReceipt, (reader_id, key)) is None
        missing = await client.delete(f"{operator}/{live_id}", headers=author_headers)
        assert missing.status_code == 404


async def test_an_uploaded_picture_is_served_even_after_a_re_upload(
    client: AsyncClient, session: AsyncSession
):
    """Uploading needs the capability and an image. The upload path prunes on
    its way out; what it just returned must live."""
    _, author_headers = await _author(session)
    member = await create_user(session)
    member_headers = get_auth_headers(member)
    images = "/api/v1/announcements/operator/images"
    data = _png(padding=64)

    refused = await client.post(
        images, headers=member_headers, files={"file": ("shot.png", data, "image/png")}
    )
    assert refused.status_code == 403
    invalid = await client.post(
        images,
        headers=author_headers,
        files={"file": ("notes.txt", b"just some text, honestly", "image/png")},
    )
    assert invalid.status_code == 400
    assert invalid.json()["detail"] == "IMAGE_INVALID"

    first = await client.post(
        images, headers=author_headers, files={"file": ("shot.png", data, "image/png")}
    )
    assert first.status_code == 201
    payload = first.json()
    assert payload["url"].endswith(payload["sha256"])
    assert payload["content_type"] == "image/png"
    served = await client.get(payload["url"], headers=member_headers)
    assert served.status_code == 200
    assert served.headers["content-type"] == "image/png"

    # Old enough for the sweep to consider it, and referenced by nothing.
    image = await session.get(AnnouncementImage, payload["sha256"])
    assert image is not None
    image.created_at = datetime.now(UTC) - timedelta(days=30)
    session.add(image)
    await session.commit()

    again = await client.post(
        images, headers=author_headers, files={"file": ("shot.png", data, "image/png")}
    )
    assert again.status_code == 201
    assert again.json()["sha256"] == payload["sha256"]
    served = await client.get(again.json()["url"], headers=member_headers)
    assert served.status_code == 200
