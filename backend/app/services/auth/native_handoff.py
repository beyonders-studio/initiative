"""A sign-in finished in the phone's browser, handed back to the app.

The app cannot hold an identity provider's redirect itself, so it opens the
phone's browser and the sign-in finishes there. What
comes back through ``initiative://oidc/callback`` is a one-time code, not a
credential: the app redeems it over HTTPS with the PKCE verifier it generated
when it began (RFC 8252 §7.1, RFC 7636), and the session opens then.

The code is the sign-in's outcome sealed under :data:`SALT_NATIVE_HANDOFF`, and
it is recorded as an ``auth_challenges`` row answered by the app's challenge, so
it is spent once, counts its attempts, expires in :data:`CODE_TTL` and goes
when the account's password or factors change.

Connect in My Settings ends the same way on every client, web included: a
ticket the signed-in account asked for opens one provider's sign-in, and the
callback hands back a link code bound to the client's challenge, which only
that account redeems.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import timedelta
from typing import Any

from cryptography.fernet import InvalidToken
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.encryption import SALT_NATIVE_HANDOFF, decrypt_field, encrypt_field
from app.services.auth import challenges as challenge_service
from app.services.auth.oidc.flow_state import s256

CODE_TTL = timedelta(minutes=2)

#: What an S256 challenge is made of: unpadded base64url of a SHA-256 digest.
_CHALLENGE_CHARS = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
)
_CHALLENGE_LENGTH = 43


#: RFC 7636 §4.1: a verifier is 43–128 unreserved characters.
_VERIFIER_CHARS = _CHALLENGE_CHARS | {".", "~"}


def is_challenge(value: str) -> bool:
    """Whether ``value`` has the shape of an S256 ``code_challenge``."""
    return len(value) == _CHALLENGE_LENGTH and set(value) <= _CHALLENGE_CHARS


def is_verifier(value: str) -> bool:
    """Whether ``value`` has the shape of a PKCE ``code_verifier``."""
    return 43 <= len(value) <= 128 and set(value) <= _VERIFIER_CHARS


@dataclass(frozen=True)
class Handoff:
    """What the sign-in proved, carried to the session the app opens."""

    user_id: int
    #: How the sign-in was made, for the record written when the session opens.
    method: str
    amr: list[str]
    device_name: str
    satisfied_providers: list[int] = field(default_factory=list)
    provider_auth: dict[str, Any] | None = None
    #: The provider authenticated the person afresh to prove it is them, so
    #: the code may be redeemed against the app's session as a proof.
    proves: bool = False


async def issue(
    system_session: AsyncSession, *, handoff: Handoff, app_challenge: str
) -> str:
    """Seal the sign-in into a code bound to ``app_challenge``. The caller commits."""
    code = encrypt_field(json.dumps(asdict(handoff)), SALT_NATIVE_HANDOFF)
    await challenge_service.create(
        system_session,
        user_id=handoff.user_id,
        purpose=challenge_service.ChallengePurpose.native_handoff,
        value=code,
        answer=app_challenge,
        ttl=CODE_TTL,
    )
    return code


async def redeem(
    system_session: AsyncSession, *, code: str, code_verifier: str
) -> Handoff | None:
    """The sign-in a code carries, when ``code_verifier`` answers it.

    Any answer spends the code, right or wrong. ``None`` for anything that does
    not redeem; the caller commits either way.
    """
    challenge = await challenge_service.claim_attempt(
        system_session,
        value=code,
        purposes=[challenge_service.ChallengePurpose.native_handoff],
    )
    if challenge is None:
        return None
    answered = challenge_service.answered_by(
        challenge, value=code, answer=s256(code_verifier)
    )
    spent = await challenge_service.consume(system_session, challenge)
    if not (answered and spent):
        return None
    try:
        data = json.loads(decrypt_field(code, SALT_NATIVE_HANDOFF))
    except InvalidToken, UnicodeDecodeError, ValueError:
        return None
    return Handoff(**data)


@dataclass(frozen=True)
class Link:
    """A provider identity on its way to the account that asked to connect it."""

    user_id: int
    provider_id: int
    subject: str
    #: Whether the provider proved the address it asserted (``speaks_for``).
    email_verified: bool


async def issue_ticket(
    system_session: AsyncSession, *, user_id: int, provider_id: int
) -> str:
    """A single-use ticket that opens ``provider_id``'s sign-in as a link for
    ``user_id``. The caller commits."""
    issued = await challenge_service.create(
        system_session,
        user_id=user_id,
        purpose=challenge_service.ChallengePurpose.provider_link,
        answer=str(provider_id),
        ttl=CODE_TTL,
    )
    return issued.value


async def spend_ticket(
    system_session: AsyncSession, *, ticket: str, provider_id: int
) -> int | None:
    """The account a ticket was issued to, spending it, when it is live and
    for ``provider_id``. The caller commits either way."""
    challenge = await challenge_service.claim_attempt(
        system_session,
        value=ticket,
        purposes=[challenge_service.ChallengePurpose.provider_link],
    )
    if challenge is None:
        return None
    answered = challenge_service.answered_by(
        challenge, value=ticket, answer=str(provider_id)
    )
    spent = await challenge_service.consume(system_session, challenge)
    return challenge.user_id if answered and spent else None


async def issue_link(
    system_session: AsyncSession, *, link: Link, app_challenge: str
) -> str:
    """Seal the identity into a code bound to ``app_challenge``. The caller commits."""
    code = encrypt_field(json.dumps(asdict(link)), SALT_NATIVE_HANDOFF)
    await challenge_service.create(
        system_session,
        user_id=link.user_id,
        purpose=challenge_service.ChallengePurpose.provider_link_code,
        value=code,
        answer=app_challenge,
        ttl=CODE_TTL,
    )
    return code


async def redeem_link(
    system_session: AsyncSession, *, code: str, code_verifier: str, user_id: int
) -> Link | None:
    """The identity a link code carries, spending it, when ``code_verifier``
    answers it and ``user_id`` is the account it was issued to. The caller
    commits."""
    if not await challenge_service.spend_answered(
        system_session,
        value=code,
        purpose=challenge_service.ChallengePurpose.provider_link_code,
        user_id=user_id,
        answer=s256(code_verifier),
    ):
        return None
    try:
        return Link(**json.loads(decrypt_field(code, SALT_NATIVE_HANDOFF)))
    except InvalidToken, UnicodeDecodeError, ValueError, TypeError:
        return None
