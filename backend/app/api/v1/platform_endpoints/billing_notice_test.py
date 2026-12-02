"""``POST /api/v1/billing/notices``: billing asks for fixed notices to reach
communities' owners.

Pinned: the v2 envelope (one-shot ``jti``); exactly-once per ``key`` via
``billing_event_log``; only the fixed kinds; the owner billing names while
they are still a member, else the community's superadmins; nothing for a
deleted community; each notice in a batch answered on its own; and the letter
in each recipient's own language.
"""

from __future__ import annotations

import secrets
from unittest.mock import AsyncMock

import pytest
from httpx2 import AsyncClient
from sqlalchemy import text
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.notification_categories import NotificationCategory
from app.models.platform.billing import BillingEventLog
from app.models.platform.email_outbox import EmailOutboxItem
from app.models.platform.guild import CommunityRole, CommunityStatus
from app.models.platform.identity_ref import IdentityEntity
from app.models.platform.notification import Notification, NotificationType
from app.services import email as email_service
from app.services.platform import identity_refs, notice_outbox
from app.testing import (
    billing_boundary,
    billing_guild_ref,
    create_guild,
    create_guild_membership,
    create_user,
    drain_notices,
)


@pytest.fixture(autouse=True)
def _configure_billing(monkeypatch):
    billing_boundary.configure(monkeypatch)


class _Answer:
    """One notice's answer in a batch, shaped like the response it was."""

    def __init__(self, response):
        self.status_code = response.status_code
        self.text = response.text
        self._body = response.json()

    def json(self) -> dict:
        if "results" not in self._body:
            return self._body
        (result,) = self._body["results"]
        return {k: v for k, v in result.items() if k != "key"}


async def _post(client, _verb: str, payload: dict, **claims) -> _Answer:
    return _Answer(
        await billing_boundary.post(client, "notices", {"notices": [payload]}, **claims)
    )


@pytest.fixture
def mail_on(monkeypatch) -> None:
    """A deployment that can send mail, so the notice worker writes its letters
    down."""
    monkeypatch.setattr(email_service, "email_configured", AsyncMock(return_value=True))


async def _letters(session: AsyncSession) -> list[EmailOutboxItem]:
    """The letters the notice worker wrote down, oldest first."""
    return list(
        (await session.exec(select(EmailOutboxItem).order_by(EmailOutboxItem.id))).all()
    )


async def _community(session: AsyncSession):
    """A community with an owner (superadmin), a second superadmin and an
    admin, and somebody who used to be in it."""
    guild = await create_guild(session, name="Acme")
    owner = await create_user(session, email="owner@example.com")
    other_seat = await create_user(session, email="seat@example.com", locale="de")
    admin = await create_user(session, email="admin@example.com")
    gone = await create_user(session, email="gone@example.com")
    await create_guild_membership(
        session, user=owner, guild=guild, role=CommunityRole.superadmin
    )
    await create_guild_membership(
        session, user=other_seat, guild=guild, role=CommunityRole.superadmin
    )
    await create_guild_membership(
        session, user=admin, guild=guild, role=CommunityRole.admin
    )
    return guild.id, owner.id, other_seat.id, admin.id, gone.id


async def _notice(guild_id: int, **fields) -> dict:
    return {
        "community_ref": await billing_guild_ref(guild_id),
        "key": fields.pop("key", f"notice-{secrets.token_hex(6)}"),
        "kind": fields.pop("kind", "trial_ending"),
        "recipient_user_ref": fields.pop("recipient_user_ref", None),
        "day": fields.pop("day", "2026-10-08"),
        **fields,
    }


async def _told(session: AsyncSession, user_id: int) -> list[Notification]:
    """The trial lines in this person's bell, once the outbox has run."""
    session.expire_all()
    await drain_notices()
    return list(
        (
            await session.exec(
                select(Notification).where(
                    Notification.user_id == user_id,
                    Notification.type.in_(  # type: ignore[union-attr]
                        [
                            NotificationType.community_trial_ending,
                            NotificationType.community_trial_ended,
                            NotificationType.community_pause_reminder,
                        ]
                    ),
                )
            )
        ).all()
    )


async def test_the_owner_billing_names_is_told_or_else_the_seats(
    client: AsyncClient, session: AsyncSession, mail_on
):
    """The owner billing names is told while they hold the seat. Moved off it,
    gone from the community, or nobody named, and the plan is not theirs to act
    on: its superadmins are told instead. Each letter is in its reader's own
    language, an account letter filed under no community, leading to the plan."""
    guild_id, owner_id, other_seat_id, admin_id, gone_id = await _community(session)
    owner_ref = await identity_refs.billing_ref(IdentityEntity.user, owner_id)

    response = await _post(
        client,
        "community-notice",
        await _notice(guild_id, recipient_user_ref=owner_ref),
    )

    assert response.status_code == 200, response.text
    assert response.json() == {"delivered": True}
    (line,) = await _told(session, owner_id)
    line_id = line.id
    assert line.type == NotificationType.community_trial_ending
    assert line.data == {
        "community": "Acme",
        "trial_ends_on": "2026-10-08",
        "community_id": guild_id,
        "target_path": "/settings/usage",
    }
    assert await _told(session, other_seat_id) == []
    assert await _told(session, admin_id) == []
    (letter,) = await _letters(session)
    assert (letter.user_id, letter.notification_id) == (owner_id, line_id)
    # An account letter, filed under no community.
    assert letter.category == NotificationCategory.account.value
    assert letter.guild_id is None
    assert letter.subject == "Acme's trial ends on 8 October 2026"
    # Already subscribed through Paddle's trial: the letter leads to the plan
    # they have, and says it carries on.
    assert letter.link is not None and letter.link.endswith(
        f"/c/{guild_id}/billing?page=manage"
    )
    assert "billed to the payment method on file" in letter.body

    # A pause reminder names the day the community goes on hold, and its
    # button leads to the plan, where it is resumed.
    response = await _post(
        client,
        "community-notice",
        await _notice(
            guild_id,
            kind="pause_reminder",
            day="2027-04-17",
            recipient_user_ref=owner_ref,
        ),
    )
    assert response.status_code == 200, response.text
    (line,) = [
        line
        for line in await _told(session, owner_id)
        if line.type == NotificationType.community_pause_reminder
    ]
    assert line.data["holds_on"] == "2027-04-17"
    _, letter = await _letters(session)
    assert (letter.user_id, letter.notification_id) == (owner_id, line.id)
    assert letter.subject == "Acme's plan is paused until you resume it"
    assert "17 April 2027" in letter.body
    assert letter.link is not None
    assert letter.link.endswith(f"/c/{guild_id}/billing?page=manage")

    told = {owner_id: 2, other_seat_id: 0}
    admin_ref = await identity_refs.billing_ref(IdentityEntity.user, admin_id)
    gone_ref = await identity_refs.billing_ref(IdentityEntity.user, gone_id)
    for kind, recipient_user_ref in (
        # Still a member, no longer the seat.
        ("trial_ending", admin_ref),
        # Somebody who left.
        ("trial_ended", gone_ref),
        # Nobody named, or a reference billing holds for the guild rather
        # than a person.
        ("trial_ending", None),
        ("trial_ending", "not-a-reference"),
        ("trial_ending", await billing_guild_ref(guild_id)),
    ):
        response = await _post(
            client,
            "community-notice",
            await _notice(guild_id, kind=kind, recipient_user_ref=recipient_user_ref),
        )
        assert response.json() == {"delivered": True}, recipient_user_ref
        told = {user_id: count + 1 for user_id, count in told.items()}
        for user_id, count in told.items():
            assert len(await _told(session, user_id)) == count, recipient_user_ref
        assert await _told(session, admin_id) == []
        assert await _told(session, gone_id) == []
        if kind == "trial_ended":
            by_recipient = {
                letter.user_id: letter for letter in (await _letters(session))[-2:]
            }
            assert set(by_recipient) == {owner_id, other_seat_id}
            assert by_recipient[owner_id].subject == "Acme's trial has ended"
            assert str(by_recipient[owner_id].link).endswith(
                f"/c/{guild_id}/billing?page=upgrade"
            )
            german = by_recipient[other_seat_id]
            assert german.subject == "Die Testphase von Acme ist beendet"
            assert "schreibgeschützt" in german.body


async def test_a_notice_is_recorded_once_written_and_told_once(
    client: AsyncClient, session: AsyncSession, mail_on, monkeypatch
):
    """The envelope is every verb's. Only the fixed notices are taken, and an
    unknown field carries nothing anywhere: the words are ours. Nothing is
    claimed until the notice is written down, so billing's retry of the same
    event delivers it, and a replay tells nobody twice. Each notice in a batch
    is answered on its own, and a deleted or suspended community is recorded
    and told nothing."""
    guild_id, owner_id, *_ = await _community(session)
    payload = await _notice(guild_id)

    async def logged(event_id: str) -> list[str]:
        return list(
            (
                await session.exec(
                    select(BillingEventLog.event_id).where(
                        BillingEventLog.event_id == event_id
                    )
                )
            ).all()
        )

    unsigned = await client.post("/api/v1/billing/notices", json={"notices": [payload]})
    assert unsigned.status_code == 403
    assert unsigned.json()["detail"] == "BILLING_MISSING_SIGNATURE"
    wrong_audience = await _post(client, "notices", payload, aud="initiative:other")
    assert wrong_audience.status_code == 403
    first = await _post(client, "notices", payload, jti="notice-once")
    assert first.status_code == 200, first.text
    replayed = await _post(
        client, "notices", await _notice(guild_id), jti="notice-once"
    )
    assert replayed.status_code == 403
    assert replayed.json()["detail"] == "BILLING_REPLAYED_TOKEN"
    assert len(await _told(session, owner_id)) == 1

    for fields in ({"kind": "trial_extended"}, {"day": "soon"}, {"key": "x" * 129}):
        response = await _post(
            client,
            "community-notice",
            await _notice(guild_id, **{"key": "evt-x", **fields}),
        )
        assert response.status_code == 200, response.text
        assert response.json() == {"error": "BILLING_INVALID_PAYLOAD"}, fields
    assert len(await _told(session, owner_id)) == 1
    assert await logged("evt-x") == []
    response = await _post(
        client,
        "community-notice",
        await _notice(guild_id, key="evt-x", kind="trial_ending", message="free text"),
    )
    assert response.status_code == 200, response.text
    lines = await _told(session, owner_id)
    assert len(lines) == 2
    assert all("message" not in line.data for line in lines)

    retry = await _notice(guild_id, key="evt-retry")
    real_enqueue = notice_outbox.enqueue

    async def _broken(*_args, **_kwargs):
        raise RuntimeError("outbox unavailable")

    monkeypatch.setattr(notice_outbox, "enqueue", _broken)
    failed = await _post(client, "community-notice", retry)
    assert failed.status_code == 200, failed.text
    assert failed.json() == {"error": "BILLING_NOTICE_NOT_DELIVERED"}
    assert await logged("evt-retry") == []
    assert len(await _told(session, owner_id)) == 2

    monkeypatch.setattr(notice_outbox, "enqueue", real_enqueue)
    sent = len(await _letters(session))
    retried = await _post(client, "community-notice", retry)
    assert retried.json() == {"delivered": True}
    assert len(await _told(session, owner_id)) == 3
    again = await _post(client, "community-notice", retry)
    assert again.status_code == 200, again.text
    assert again.json() == {"delivered": False}
    assert len(await _told(session, owner_id)) == 3
    assert len(await _letters(session)) == sent + 2  # one letter for each seat, once
    rows = (
        await session.exec(
            select(BillingEventLog).where(BillingEventLog.event_id == "evt-retry")
        )
    ).all()
    assert [(row.op, row.source) for row in rows] == [("community_notice", "billing")]

    good = await _notice(guild_id, key="good")
    unknown = {
        **(await _notice(guild_id)),
        "community_ref": "gbil_nobody",
        "key": "nobody",
    }
    malformed = {**(await _notice(guild_id)), "kind": "made_up", "key": "bad"}
    response = await billing_boundary.post(
        client, "notices", {"notices": [unknown, good, malformed]}
    )
    assert response.status_code == 200, response.text
    assert response.json()["results"] == [
        {"key": "nobody", "error": "BILLING_COMMUNITY_NOT_FOUND"},
        {"key": "good", "delivered": True},
        {"key": "bad", "error": "BILLING_INVALID_PAYLOAD"},
    ]
    assert len(await _told(session, owner_id)) == 4

    sent = len(await _letters(session))
    for status in (CommunityStatus.suspended, CommunityStatus.deleted):
        await session.exec(
            text("UPDATE public.guilds SET status = :s WHERE id = :g").bindparams(
                s=status.value, g=guild_id
            )
        )
        await session.commit()
        key = f"evt-gone-{status.value}"

        response = await _post(
            client, "community-notice", await _notice(guild_id, key=key)
        )

        assert response.status_code == 200, response.text
        assert response.json() == {"delivered": False}, status
        assert len(await _told(session, owner_id)) == 4
        assert len(await _letters(session)) == sent
        assert await logged(key) == [key]
