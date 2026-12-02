"""Managing the addresses on your own account.

The rules §6.2 of the design states, as endpoints: any proven address signs
you in, exactly one is primary and always proven, adding one never says who
holds it, and an account always keeps a proven address and a primary.
"""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock

from httpx2 import AsyncClient
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.email_i18n import email_t
from app.core.encryption import SALT_EMAIL, decrypt_field, hash_email, normalize_email
from app.models.platform.email_outbox import EmailOutboxItem
from app.models.platform.user_email import UserEmail
from app.models.platform.user_token import UserToken, UserTokenPurpose
from app.services import email as email_service
from app.services.auth import addresses, held_changes
from app.testing.factories import create_user, get_auth_headers, signed_in_headers

#: What ``create_user`` hashes, and so what every change here is confirmed with.
PASSWORD = "testpassword123"
#: A sign-in proved with a passkey, whose changes are made at once.
PASSKEY = ["hwk"]
CONFIRM = {"current_password": PASSWORD}


async def _enable_smtp(session: AsyncSession) -> None:
    """A deployment that can send. Adding an address writes to it, so the
    endpoint refuses before looking at the address when it cannot."""
    from app.services.platform import app_settings as app_settings_service

    row = await app_settings_service.get_app_settings(session)
    row.smtp_host = "smtp.example.com"
    row.smtp_from_address = "noreply@example.com"
    session.add(row)
    await session.commit()


async def _listing(client: AsyncClient, user) -> list[dict]:
    response = await client.get("/api/v1/me/emails", headers=get_auth_headers(user))
    assert response.status_code == 200, response.text
    return response.json()["items"]


async def _letters(session: AsyncSession) -> list[tuple[str, set[str], str | None]]:
    """The account letters written down, oldest first: each one's subject, the
    addresses its copies go to, and what it could undo. A letter is one row per
    address, all written at the same moment."""
    rows = (
        await session.exec(
            select(EmailOutboxItem)
            .where(EmailOutboxItem.security.is_(True))
            .order_by(EmailOutboxItem.id)
        )
    ).all()
    letters: dict[datetime, tuple[str, set[str], str | None]] = {}
    for row in rows:
        undo = ((row.change or {}).get("undo") or {}).get("kind")
        _subject, to, _undo = letters.setdefault(
            row.created_at, (row.subject, set(), undo)
        )
        to.add(decrypt_field(str(row.recipient_encrypted), SALT_EMAIL))
    return list(letters.values())


def _subject(change: str) -> str:
    return email_t(f"address.{change}.subject", "en", escape=False)


async def test_a_minted_address_is_not_shown_and_the_primary_moves_off_it(
    client: AsyncClient, session: AsyncSession
):
    """``{subject}@oidc.local`` is not a mailbox and nothing can be done with
    it, so it is not offered as one. An account a provider made with no
    address has the one minted for it as primary; making a proved address
    primary stands it down."""
    user = await create_user(session, email="sso@example.com")
    minted = addresses.record_address(
        session,
        user_id=user.id,
        email=f"idp-{user.id}@oidc.local",
        source=addresses.SOURCE_SYNTHETIC,
        verified=False,
        is_primary=False,
    )
    await session.commit()

    # The address it was created with, primary and proven.
    (proved,) = await _listing(client, user)
    assert (proved["email"], proved["is_primary"], proved["verified"]) == (
        "sso@example.com",
        True,
        True,
    )

    row = await session.get(UserEmail, proved["id"])
    assert row is not None
    row.is_primary = False
    session.add(row)
    await session.flush()
    minted.is_primary = True
    session.add(minted)
    await session.commit()

    moved = await client.put(
        f"/api/v1/me/emails/{proved['id']}/primary",
        json=CONFIRM,
        headers=await signed_in_headers(session, user, amr=PASSKEY),
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["is_primary"] is True


async def test_adding_an_address_says_nothing_of_who_holds_it_and_proving_it_settles_it(
    client: AsyncClient, session: AsyncSession, monkeypatch
):
    """Rule 5: the answer to adding an address does not say whether it was
    free, and a full account's limit settles before the address is looked at,
    so it answers the same too. What changes is whether anything is written
    down for this account. An address is taken by proving it, not by typing
    it: an unproven claim signs nobody in (rule 2), asking again resends
    rather than refusing, and another account can make the same claim.
    Proving it settles every other claim and tells the account."""
    await _enable_smtp(session)
    holder = await create_user(session, email="taken@example.com")
    asker = await create_user(session, email="asker@example.com")
    full = await create_user(session, email="full@example.com")
    for n in range(addresses.MAX_ADDRESSES_PER_ACCOUNT - 1):
        addresses.record_address(
            session,
            user_id=full.id,
            email=f"held-{n}@example.com",
            source=addresses.SOURCE_ADDED,
            verified=False,
            is_primary=False,
        )
    await session.commit()
    holder_id, asker_id = holder.id, asker.id
    tokens: dict[tuple[int, str], str] = {}

    async def capture(session, user, *, address, token) -> None:
        tokens[(user.id, address)] = token

    monkeypatch.setattr(email_service, "send_address_verification_email", capture)

    taken = await client.post(
        "/api/v1/me/emails",
        json={"email": "taken@example.com", "current_password": PASSWORD},
        headers=get_auth_headers(full),
    )
    free = await client.post(
        "/api/v1/me/emails",
        json={"email": "nobody-has-this@example.com", "current_password": PASSWORD},
        headers=get_auth_headers(full),
    )
    assert taken.status_code == free.status_code == 400
    assert taken.json() == free.json()
    assert free.json()["detail"] == "TOO_MANY_ADDRESSES"

    taken = await client.post(
        "/api/v1/me/emails",
        json={"email": "taken@example.com", "current_password": PASSWORD},
        headers=get_auth_headers(asker),
    )
    free = await client.post(
        "/api/v1/me/emails",
        json={"email": "untaken@example.com", "current_password": PASSWORD},
        headers=get_auth_headers(asker),
    )
    assert taken.status_code == free.status_code
    assert taken.json() == free.json()
    assert taken.status_code == 202, taken.text

    # The asker gained the free address, held unproven, and not the taken one.
    listing = await _listing(client, asker)
    asker_holds = {normalize_email(i["email"]) for i in listing}
    assert asker_holds == {"asker@example.com", "untaken@example.com"}
    [added] = [i for i in listing if i["email"] == "untaken@example.com"]
    assert added["verified"] is False
    assert added["is_primary"] is False
    assert added["source"] == addresses.SOURCE_ADDED

    # The verification token names the address it proves, not just the account.
    session.expire_all()
    record = (
        await session.exec(
            select(UserToken).where(
                UserToken.user_id == asker_id,
                UserToken.purpose == UserTokenPurpose.email_verification,
            )
        )
    ).one()
    assert record.user_email_id is not None

    # The taken address is still where it was, and the claim signs nobody in.
    session.expire_all()
    still_theirs = await addresses.find_user_by_address(session, "taken@example.com")
    assert still_theirs is not None and still_theirs.id == holder_id
    assert await addresses.find_user_by_address(session, "untaken@example.com") is None
    await session.refresh(asker)
    await session.refresh(holder)

    again = await client.post(
        "/api/v1/me/emails",
        json={"email": "untaken@example.com", "current_password": PASSWORD},
        headers=get_auth_headers(asker),
    )
    assert again.status_code == 202
    held = [
        i for i in await _listing(client, asker) if i["email"] == "untaken@example.com"
    ]
    assert len(held) == 1

    theirs = await client.post(
        "/api/v1/me/emails",
        json={"email": "untaken@example.com", "current_password": PASSWORD},
        headers=get_auth_headers(holder),
    )
    assert theirs.status_code == 202
    assert "untaken@example.com" in {i["email"] for i in await _listing(client, holder)}
    assert await _letters(session) == []

    confirmed = await client.post(
        "/api/v1/auth/verification/confirm",
        json={"token": tokens[(asker_id, "untaken@example.com")]},
    )
    assert confirmed.status_code == 200, confirmed.text
    [(subject, _to, _undo)] = await _letters(session)
    assert subject == _subject("proved")

    digest = hash_email("untaken@example.com")
    session.expire_all()
    assert (
        await addresses._pending_for_user(session, user_id=holder_id, digest=digest)
    ) is None
    proven = await addresses.find_user_by_address(session, "untaken@example.com")
    assert proven is not None and proven.id == asker_id
    rows = (
        await session.exec(select(UserEmail).where(UserEmail.email_hash == digest))
    ).all()
    assert [(r.user_id, r.verified_at is not None) for r in rows] == [(asker_id, True)]


async def test_the_addresses_change_as_their_rules_allow_and_the_account_is_told(
    client: AsyncClient, session: AsyncSession
):
    """Changing the addresses asks for the password, and an address on
    another account is not found. The primary moves only to a proven address,
    exactly one at a time, and the account is told; asking for the primary it
    already has tells nobody anything. A removed proved address is told as
    well as the account, as a recipient of its own; an address nobody proved
    hears nothing. The last proven address is not removed, even once it is no
    longer the primary, so an account keeps a way back in."""
    await _enable_smtp(session)
    user = await create_user(session, email="first@example.com")
    stranger = await create_user(session, email="stranger@example.com")
    unproven = addresses.record_address(
        session,
        user_id=user.id,
        email="unproven@example.com",
        source=addresses.SOURCE_ADDED,
        verified=False,
        is_primary=False,
    )
    spare = addresses.record_address(
        session,
        user_id=user.id,
        email="spare@example.com",
        source=addresses.SOURCE_ADDED,
        verified=True,
        is_primary=False,
    )
    await session.commit()
    unproven_id, spare_id = unproven.id, spare.id
    first_id = next(
        i["id"]
        for i in await _listing(client, user)
        if i["email"] == "first@example.com"
    )
    headers = get_auth_headers(user)

    listed = await client.get("/api/v1/me/emails", headers=headers)
    assert listed.json()["password_required"] is True
    for response in (
        await client.post(
            "/api/v1/me/emails",
            json={"email": "confirm-new@example.com"},
            headers=headers,
        ),
        await client.put(
            f"/api/v1/me/emails/{spare_id}/primary", json={}, headers=headers
        ),
        await client.post(
            f"/api/v1/me/emails/{spare_id}/remove", json={}, headers=headers
        ),
    ):
        assert response.status_code == 400, response.text
        assert response.json()["detail"] == "USER_CURRENT_PASSWORD_REQUIRED"

    for response in (
        await client.post(
            f"/api/v1/me/emails/{first_id}/remove",
            json=CONFIRM,
            headers=get_auth_headers(stranger),
        ),
        await client.put(
            f"/api/v1/me/emails/{first_id}/primary",
            json=CONFIRM,
            headers=get_auth_headers(stranger),
        ),
    ):
        assert response.status_code == 404
        assert response.json()["detail"] == "ADDRESS_NOT_FOUND"

    # Nothing changed.
    held = {i["email"]: i["is_primary"] for i in await _listing(client, user)}
    assert held == {
        "first@example.com": True,
        "unproven@example.com": False,
        "spare@example.com": False,
    }

    refused = await client.put(
        f"/api/v1/me/emails/{unproven_id}/primary",
        json=CONFIRM,
        headers=await signed_in_headers(session, user, amr=PASSKEY),
    )
    assert refused.status_code == 400
    assert refused.json()["detail"] == "ADDRESS_NOT_VERIFIED"

    for _ in range(2):
        moved = await client.put(
            f"/api/v1/me/emails/{spare_id}/primary",
            json=CONFIRM,
            headers=await signed_in_headers(session, user, amr=PASSKEY),
        )
        assert moved.status_code == 200, moved.text
        assert moved.json()["is_primary"] is True
    primaries = [i["email"] for i in await _listing(client, user) if i["is_primary"]]
    assert primaries == ["spare@example.com"]
    told = {"first@example.com", "spare@example.com"}
    assert await _letters(session) == [(_subject("primary"), told, "primary")]

    for address_id in (unproven_id, first_id):
        gone = await client.post(
            f"/api/v1/me/emails/{address_id}/remove",
            json=CONFIRM,
            headers=await signed_in_headers(session, user, amr=PASSKEY),
        )
        assert gone.status_code == 200, gone.text
    # The removal goes to the address it took as well as to the one the
    # account still holds.
    assert await _letters(session) == [
        (_subject("primary"), told, "primary"),
        (_subject("removed"), {"spare@example.com", "first@example.com"}, "removed"),
    ]

    # The spare is now the only proven address, so it stays.
    refused = await client.post(
        f"/api/v1/me/emails/{spare_id}/remove",
        json=CONFIRM,
        headers=await signed_in_headers(session, user, amr=PASSKEY),
    )
    assert refused.status_code == 400
    assert refused.json()["detail"] == "PRIMARY_ADDRESS"


async def test_a_primary_move_from_a_new_sign_in_waits_until_it_is_due(
    client: AsyncClient, session: AsyncSession, monkeypatch
):
    """The account is told when it happens and nothing changes until then; a
    second change waits for the first. Once due, the sweep makes it and tells
    the account as the move itself would."""
    user = await create_user(session, email="waits@example.com")
    spare = addresses.record_address(
        session,
        user_id=user.id,
        email="later-primary@example.com",
        source=addresses.SOURCE_ADDED,
        verified=True,
        is_primary=False,
    )
    await session.commit()
    spare_id = spare.id
    headers = await signed_in_headers(session, user)
    monkeypatch.setattr(email_service, "email_configured", AsyncMock(return_value=True))

    held = await client.put(
        f"/api/v1/me/emails/{spare_id}/primary", json=CONFIRM, headers=headers
    )
    assert held.status_code == 202, held.text
    assert held.json()["kind"] == "primary"
    assert held.json()["subject"] == "later-primary@example.com"
    [(subject, _to, undo)] = await _letters(session)
    assert subject == email_t("address.primaryHeld.subject", "en", escape=False)
    assert undo == "hold"

    second = await client.post(
        f"/api/v1/me/emails/{spare_id}/remove", json=CONFIRM, headers=headers
    )
    assert second.status_code == 409, second.text
    assert second.json()["detail"] == "ACCOUNT_CHANGE_PENDING"

    now = datetime.now(UTC)
    assert await held_changes.apply_due(session, now=now) == 0
    primaries = [i["email"] for i in await _listing(client, user) if i["is_primary"]]
    assert primaries == ["waits@example.com"]

    assert await held_changes.apply_due(session, now=now + held_changes.HOLD_FOR) == 1
    primaries = [i["email"] for i in await _listing(client, user) if i["is_primary"]]
    assert primaries == ["later-primary@example.com"]
    *_, (subject, _to, undo) = await _letters(session)
    assert (subject, undo) == (_subject("primary"), "primary")
