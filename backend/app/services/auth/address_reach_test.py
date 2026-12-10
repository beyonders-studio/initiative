"""What reaches an account with more than one address.

Two things stopped being true when an account gained a second address: an
invite bound to one of them, and a letter about the account itself. Both are
about the whole set now, and both fall back to what ``users`` carries.
"""

from __future__ import annotations

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.encryption import hash_email
from app.models.platform.user_email import UserEmail
from app.services.auth import addresses
from app.testing.factories import create_user


async def _second_address(
    session: AsyncSession, user_id: int, email: str, *, verified: bool = True
) -> UserEmail:
    row = addresses.record_address(
        session,
        user_id=user_id,
        email=email,
        source=addresses.SOURCE_ADDED,
        is_primary=False,
        proved_by=addresses.ProvedBy.HOLDER if verified else None,
    )
    await session.commit()
    return row


async def test_account_mail_reaches_every_proven_address(session: AsyncSession):
    user = await create_user(session, email="primary@example.com")
    user_id = user.id
    await _second_address(session, user_id, "work@example.com")

    reach = await addresses.proven_addresses(session, user_id=user_id)
    # The primary leads, so a single-recipient reading still gets the right one.
    assert reach == ["primary@example.com", "work@example.com"]


async def test_account_mail_skips_an_unproven_address(session: AsyncSession):
    user = await create_user(session, email="primary2@example.com")
    user_id = user.id
    await _second_address(session, user_id, "pending@example.com", verified=False)

    assert await addresses.proven_addresses(session, user_id=user_id) == [
        "primary2@example.com"
    ]


async def test_account_mail_reaches_an_address_nobody_confirmed(
    session: AsyncSession,
):
    """An account that signed up before an address had to be confirmed, and
    never confirmed one, is still written to — at its primary. Reset mail is
    how somebody in that position gets back in."""
    user = await create_user(
        session, email="unconfirmed@example.com", email_verified=False
    )
    user_id = user.id

    assert await addresses.proven_addresses(session, user_id=user_id) == [
        "unconfirmed@example.com"
    ]


async def test_account_mail_reaches_nobody_without_an_address(
    session: AsyncSession,
):
    """And an account holding no address at all is written to nowhere, rather
    than somewhere guessed."""
    user = await create_user(session, email="stranded@example.com")
    user_id = user.id
    for row in (
        await session.exec(select(UserEmail).where(UserEmail.user_id == user_id))
    ).all():
        await session.delete(row)
    await session.commit()

    assert await addresses.proven_addresses(session, user_id=user_id) == []


async def test_an_account_holds_the_address_an_invite_names(session: AsyncSession):
    user = await create_user(session, email="me@example.com")
    stranger = await create_user(session, email="stranger@example.com")
    user_id, stranger_id = user.id, stranger.id
    await _second_address(session, user_id, "me-at-work@example.com")

    for address in ("me@example.com", "me-at-work@example.com"):
        assert await addresses.holds_address(session, user_id=user_id, email=address)
        assert not await addresses.holds_address(
            session, user_id=stranger_id, email=address
        )


async def test_an_unproven_claim_is_not_holding_the_address(session: AsyncSession):
    """An invite is for the person who holds the address, and a claim in
    progress is not holding it."""
    user = await create_user(session, email="claimer@example.com")
    user_id = user.id
    await _second_address(session, user_id, "claimed@example.com", verified=False)

    assert not await addresses.holds_address(
        session, user_id=user_id, email="claimed@example.com"
    )


async def test_erasure_knows_every_address_to_scrub(session: AsyncSession):
    """Including the unproven ones: a claim is still a recorded address, and an
    invite bound to one keeps the same trace."""
    user = await create_user(session, email="erase@example.com")
    user_id = user.id
    await _second_address(session, user_id, "erase-work@example.com")
    await _second_address(session, user_id, "erase-pending@example.com", verified=False)

    assert await addresses.held_hashes(session, user_id=user_id) == {
        hash_email("erase@example.com"),
        hash_email("erase-work@example.com"),
        hash_email("erase-pending@example.com"),
    }


async def test_a_reset_is_written_to_the_primary_address_alone(
    client, session: AsyncSession, monkeypatch
):
    """End to end, through the endpoint that asks for a reset: asked from a
    secondary address, the letter goes to the primary one and no other. The
    path that finds the account runs on its own system-engine session, because
    the request path holds nothing on the address set."""
    from app.services import email as email_service
    from app.services.platform import app_settings as app_settings_service

    row = await app_settings_service.get_app_settings(session)
    row.smtp_host = "smtp.example.com"
    row.smtp_from_address = "noreply@example.com"
    session.add(row)

    user = await create_user(session, email="reset-primary@example.com")
    user_id = user.id
    await _second_address(session, user_id, "reset-work@example.com")

    sent: list[list[str]] = []

    async def _capture(session_, *, recipients, **kwargs):
        sent.append(list(recipients))

    monkeypatch.setattr(email_service, "send_email", _capture)

    response = await client.post(
        "/api/v1/auth/password/forgot", json={"email": "reset-work@example.com"}
    )
    assert response.status_code == 200, response.text
    assert sent == [["reset-primary@example.com"]]
