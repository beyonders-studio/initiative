"""Resolve a verified external identity to an Initiative user.

The step after :meth:`OidcProvider.complete`: given a provider row and the
verified ``(subject, email)``, find — or, where allowed, create — the user. Identity is keyed on **(provider, subject)** via
``federated_identities``; email is never a join key, only a hint that an
unlinked local account exists.

This module is mechanism, not policy: every path returns an
:class:`IdentityResolution` outcome and the caller (the login endpoint)
decides what each outcome means for the request. In particular
``EMAIL_MATCH`` — a proved email matching an existing, unlinked account —
performs **no write**; whether that becomes an automatic link or an explicit
confirmation flow is the caller's decision, made where the UX lives.
``link_identity`` is the one mechanism for creating the link.

Runs on the system engine (``federated_identities`` writes and cross-user
reads are app_admin surfaces); callers pass their system session. Never raises
for a policy refusal — refusals are outcomes (the pattern from the session
service: no raise-with-uncommitted-writes).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import Enum
from typing import Any

from sqlalchemy import and_, false, not_, or_
from sqlalchemy.exc import IntegrityError
from sqlmodel import func, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.audit_events import AuditEventType
from app.core.encryption import encrypt_token, normalize_email
from app.core.login_methods import LoginMethod
from app.core.security import ARGON2_HASH_PREFIX
from app.db.advisory_locks import LockNamespace, advisory_lock
from app.models.platform.auth_provider import AuthProvider
from app.models.platform.auth_provider_domain import AuthProviderDomain
from app.models.platform.federated_identity import FederatedIdentity
from app.models.platform.federated_identity_secret import FederatedIdentitySecret
from app.models.platform.user import User, UserRole, UserStatus
from app.models.platform.user_email import UserEmail
from app.models.platform.user_passkey import UserPasskey
from app.services import audit as audit_service
from app.services.auth import addresses
from app.services.auth.platform_provider import can_serve_login_clause
from app.services.platform import dm_settings as dm_settings_service
from app.services.platform import pools, rules
from app.services.platform import usernames as username_service

logger = logging.getLogger(__name__)


class ResolutionOutcome(str, Enum):
    """What identity resolution concluded; the caller maps these to behavior."""

    LINKED = "linked"  # (provider, subject) matched an existing link
    PROVISIONED = "provisioned"  # no user existed; JIT-created and linked
    EMAIL_MATCH = "email_match"  # proved email matches an UNLINKED account
    EMAIL_UNPROVED = "email_unproved"  # matching account, address not proved
    JIT_DISABLED = "jit_disabled"  # unknown user; no account may be made
    #: Unknown user; the deployment has all the accounts it may have.
    ACCOUNT_LIMIT_REACHED = "account_limit_reached"


@dataclass(frozen=True)
class IdentityResolution:
    outcome: ResolutionOutcome
    user: User | None = None
    identity: FederatedIdentity | None = None


async def resolve_oidc_identity(
    session: AsyncSession,
    *,
    provider: AuthProvider,
    subject: str,
    email: str | None,
    email_proved: bool,
    invited: bool = False,
    avatar_url: str | None = None,
) -> IdentityResolution:
    """Resolve ``(provider, subject)`` to a user.

    ``email`` is the IdP-asserted address (``None`` when the IdP returns no
    email claim — a synthetic ``{subject}@oidc.local`` address is used for
    provisioning, mirroring the existing flow). ``email_proved`` is whether
    this provider proves it: verified, on a domain it speaks for
    (:func:`speaks_for`). Account-status checks (active, deactivated)
    stay with the caller.

    An identity nobody holds gets an account only where the operator turned
    on the provider's ``allow_jit`` (off until they do), where the sign-in
    carries an invite that can still be redeemed (``invited``), or where no
    account exists yet. Otherwise it is refused (``JIT_DISABLED``).
    """
    identity = await find_identity(session, provider_id=provider.id, subject=subject)
    if identity is not None:
        user = (
            await session.exec(select(User).where(User.id == identity.user_id))
        ).one_or_none()
        if user is None:
            # FK is ON DELETE CASCADE, so this is unreachable outside a torn
            # backup; treat as unknown identity rather than 500ing a login.
            logger.error(
                "federated identity %s points at missing user %s",
                identity.id,
                identity.user_id,
            )
            return IdentityResolution(outcome=ResolutionOutcome.JIT_DISABLED)
        identity.last_login_at = datetime.now(UTC)
        identity.email_verified = email_proved
        session.add(identity)
        await session.commit()
        await session.refresh(identity)
        return IdentityResolution(
            outcome=ResolutionOutcome.LINKED, user=user, identity=identity
        )

    # No link. A real asserted email may match an existing local account —
    # surface it, but never write: linking an email-matched account is the
    # caller's policy decision, and only an address this provider proves may
    # match one.
    if email:
        existing = await addresses.account_holding(session, email)
        if existing is not None:
            return IdentityResolution(
                outcome=(
                    ResolutionOutcome.EMAIL_MATCH
                    if email_proved
                    else ResolutionOutcome.EMAIL_UNPROVED
                ),
                user=existing,
            )

    # Unknown user. There is one sign-in, so there is one answer: a community
    # does not decide whether somebody may hold an account here, only whether
    # an arrival is one of its own.
    if not (provider.allow_jit or invited) and await any_account_exists(session):
        return IdentityResolution(outcome=ResolutionOutcome.JIT_DISABLED)
    if not await pools.account_room(session):
        return IdentityResolution(outcome=ResolutionOutcome.ACCOUNT_LIMIT_REACHED)
    return await _provision(
        session,
        provider=provider,
        subject=subject,
        email=email,
        email_proved=email_proved,
        avatar_url=avatar_url,
    )


async def speaks_for(session: AsyncSession, *, provider_id: int, email: str) -> bool:
    """Whether the operator listed ``email``'s domain for this provider, so the
    provider's ``email_verified`` proves the address."""
    domain = normalize_email(email).rpartition("@")[2]
    listed = await session.exec(
        select(AuthProviderDomain.provider_id).where(
            AuthProviderDomain.domain == domain
        )
    )
    return listed.first() == provider_id


async def link_identity(
    session: AsyncSession,
    *,
    user: User,
    provider: AuthProvider,
    subject: str,
    email_verified: bool,
) -> FederatedIdentity:
    """Create the ``(provider, subject)`` link for an **existing** ``user`` —
    the mechanism behind any caller-approved linking flow (e.g. an
    ``EMAIL_MATCH`` the endpoint decides to link). JIT provisioning creates the
    user and link atomically in ``_provision`` instead, so a failure can't
    orphan a fresh user."""
    identity = FederatedIdentity(
        user_id=user.id,
        provider_id=provider.id,
        subject=subject,
        email_verified=email_verified,
        last_login_at=datetime.now(UTC),
    )
    session.add(identity)
    await session.commit()
    await session.refresh(identity)
    return identity


async def set_identity_refresh_token(
    session: AsyncSession, *, identity_id: int, refresh_token: str | None
) -> None:
    """Store (or clear, with ``None``) the IdP refresh token for one identity
    link in its companion secret row. Stages only — the caller commits."""
    encrypted = encrypt_token(refresh_token) if refresh_token else None
    secret = await session.get(FederatedIdentitySecret, identity_id)
    if secret is None:
        if encrypted is None:
            return
        secret = FederatedIdentitySecret(
            identity_id=identity_id, refresh_token_encrypted=encrypted
        )
    else:
        secret.refresh_token_encrypted = encrypted
    session.add(secret)


async def linked_provider_ids(session: AsyncSession, *, user_id: int) -> list[int]:
    """The providers this account holds an identity link to, by registry id.

    Read from the account's own links, which the request path may read; which
    of them can answer a login now is the sign-in page's provider list.
    """
    rows = await session.exec(
        select(FederatedIdentity.provider_id)
        .where(FederatedIdentity.user_id == user_id)
        .distinct()
        .order_by(FederatedIdentity.provider_id)
    )
    return list(rows.all())


async def sole_credential_user_count(
    session: AsyncSession, *, provider_id: int, permitted: frozenset[LoginMethod]
) -> int:
    """How many accounts hold this provider as their only credential.

    An account counts when every identity link it holds belongs to this
    provider — the provider's links cascade with it, so this account's last
    credential goes too — and nothing else ``permitted`` names opens a session
    for them.

    ``permitted`` is what the deployment offers today: a credential is a way in
    only while its method is in that set, so a password counts where passwords
    are offered and a registered passkey where passkeys are.

    "No usable password" is read from the stored hash rather than from NULL
    alone: an account can carry a value no scheme verifies (the ``'!'`` marker
    the 0152 downgrade writes), and that is not a password. What it cannot read
    is an account provisioned before 0152, whose throwaway hash is a real argon2
    value indistinguishable from a chosen one; that account is not counted here
    and reaches its account through password reset instead.

    An alternate link only counts when its provider could actually answer a
    login — a disabled or half-configured row is not a way in, and neither is
    the platform row without its client secret.
    """
    if LoginMethod.sso not in permitted:
        # An identity link opens no session where single sign-on is not
        # offered, so no account's way in rides on this provider.
        return 0
    holds_this = select(FederatedIdentity.id).where(
        FederatedIdentity.user_id == User.id,
        FederatedIdentity.provider_id == provider_id,
    )
    holds_another = (
        select(FederatedIdentity.id)
        .join(AuthProvider, AuthProvider.id == FederatedIdentity.provider_id)
        .where(
            FederatedIdentity.user_id == User.id,
            FederatedIdentity.provider_id != provider_id,
            can_serve_login_clause(),
        )
    )
    conditions = [holds_this.exists(), ~holds_another.exists()]
    if LoginMethod.password in permitted:
        conditions.append(_no_usable_password_clause())
    if LoginMethod.passkey in permitted:
        conditions.append(~_holds_a_passkey_clause())
    return (
        await session.exec(select(func.count()).select_from(User).where(*conditions))
    ).one()


def _no_usable_password_clause():
    """Accounts whose stored hash is not one any scheme verifies.

    Reads the hash rather than NULL alone: an account can carry a value no
    scheme verifies (the ``'!'`` marker a 0152 downgrade writes), and that is
    not a password. What it cannot read is an account provisioned before 0152,
    whose throwaway hash is a real argon2 value indistinguishable from a chosen
    one — that account reads as having a password, which is the conservative
    direction for the account, and it reaches itself through password reset.
    """
    return or_(
        User.hashed_password.is_(None),
        not_(User.hashed_password.startswith(ARGON2_HASH_PREFIX)),
    )


def _holds_a_passkey_clause():
    """Accounts holding at least one registered WebAuthn credential.

    A passkey opens a session by itself, so an account holding one has a way in
    that neither a password nor an identity provider accounts for.
    """
    return select(UserPasskey.id).where(UserPasskey.user_id == User.id).exists()


def _holds_login_ready_identity_clause():
    """Accounts holding an identity link some provider could answer a login for.

    A disabled or half-configured row is not a way in, and neither is the
    platform row without its client secret.
    """
    return (
        select(FederatedIdentity.id)
        .join(AuthProvider, AuthProvider.id == FederatedIdentity.provider_id)
        .where(
            FederatedIdentity.user_id == User.id,
            can_serve_login_clause(),
        )
        .exists()
    )


def _holds_an_address_clause():
    """Accounts holding an address a one-time code is sent to: the rows
    ``addresses.account_holding`` finds, a proven address or the primary one an
    account signed up with and has still to confirm, which the code proves on
    arrival. An address a provider brought and nobody proved opens nothing, and
    a synthetic placeholder is not a mailbox.
    """
    return (
        select(UserEmail.id)
        .where(
            UserEmail.user_id == User.id,
            UserEmail.source != addresses.SOURCE_SYNTHETIC,
            or_(
                UserEmail.verified_at.is_not(None),
                and_(UserEmail.is_primary, UserEmail.source != addresses.SOURCE_OIDC),
            ),
        )
        .exists()
    )


#: What each way in is answered with, as a predicate on ``User``. The one
#: place a method is paired with the credential that presents it: the counts
#: below ask whether an account has any of them, :func:`ways_in` asks which.
#: ``totp`` is absent — a second factor accompanies a sign-in rather than
#: beginning one.
_HELD_CLAUSES: dict[LoginMethod, Callable[[], Any]] = {
    LoginMethod.password: lambda: ~_no_usable_password_clause(),
    LoginMethod.sso: _holds_login_ready_identity_clause,
    LoginMethod.passkey: _holds_a_passkey_clause,
    LoginMethod.email_otp: _holds_an_address_clause,
}


def _can_sign_in_clause(permitted: frozenset[LoginMethod]):
    """Accounts that can begin a session while ``permitted`` is what is offered.

    A credential is a way in only while its method is in the set: a password
    where passwords are offered, an identity link where single sign-on is, a
    registered passkey where passkeys are.
    """
    ways_in = [
        build() for method, build in _HELD_CLAUSES.items() if method in permitted
    ]
    if not ways_in:
        return false()
    return or_(*ways_in)


def stranded_clause(
    *, current: frozenset[LoginMethod], requested: frozenset[LoginMethod]
):
    """Accounts that can begin a session under ``current`` and not under
    ``requested``.

    Both sets in one predicate rather than one per method, so an account
    holding two credentials whose methods go together is counted for the pair —
    which asking about each method on its own cannot do, since each of the two
    is a way in while the other is still offered.
    """
    return _can_sign_in_clause(current) & ~_can_sign_in_clause(requested)


async def stranded_between(
    session: AsyncSession,
    *,
    current: frozenset[LoginMethod],
    requested: frozenset[LoginMethod],
    user_id: int | None = None,
) -> int:
    """How many accounts :func:`stranded_clause` matches — of every account,
    or of the one ``user_id`` names."""
    query = (
        select(func.count())
        .select_from(User)
        .where(stranded_clause(current=current, requested=requested))
    )
    if user_id is not None:
        query = query.where(User.id == user_id)
    return (await session.exec(query)).one()


async def permitted_methods(session: AsyncSession) -> frozenset[LoginMethod]:
    """Which ways in this deployment permits as it stands: the rule
    ``login_methods``, less the emailed code while no mail can be sent.

    Read from the rules here rather than through ``auth_posture``, which
    answers it everywhere else by asking this.
    """
    return await usable_methods(
        session, (await rules.platform_values(session))["login_methods"]
    )


async def usable_methods(
    session: AsyncSession, methods: frozenset[LoginMethod]
) -> frozenset[LoginMethod]:
    """``methods`` less the emailed code while no mail can be sent: a way in
    counts only where it can be used."""
    if LoginMethod.email_otp in methods:
        from app.services import email as email_service

        if not await email_service.email_configured(session):
            return methods - {LoginMethod.email_otp}
    return methods


async def ways_in(session: AsyncSession, *, user_id: int) -> frozenset[LoginMethod]:
    """Which methods could start a session for this account today.

    Every question asked together, because the answer to each depends on both
    halves — what the account holds, and what the deployment permits. A
    credential the deployment no longer accepts is not a way in, and a method
    the deployment offers is not a way in for an account that holds nothing to
    present.

    ``totp`` is never a member: it accompanies a sign-in rather than beginning
    one (see :data:`PRIMARY_LOGIN_METHODS`). Nor are API keys, which are
    derived from a sign-in that already happened.

    The same predicates the counts are built from, asked of one account: the
    settings row is read once and the credentials in one query, so a caller
    weighing a change reads one consistent posture rather than three.
    """
    permitted = await permitted_methods(session)
    candidates = [method for method in _HELD_CLAUSES if method in permitted]
    if not candidates:
        return frozenset()

    held = [_HELD_CLAUSES[method]() for method in candidates]
    row = (await session.exec(select(User.id, *held).where(User.id == user_id))).first()
    if row is None:
        return frozenset()
    return frozenset(
        method for method, answered in zip(candidates, row[1:]) if answered
    )


async def _hold_account(session: AsyncSession, user_id: int) -> None:
    """Hold the account's row for the rest of the transaction, so two removals
    of a way in take turns and the second reads what the first left."""
    await session.exec(select(User.id).where(User.id == user_id).with_for_update())


async def passkey_is_last_way_in(session: AsyncSession, *, user_id: int) -> bool:
    """Whether the account's one passkey is all that signs it in: nothing else
    in :func:`ways_in`, and no second passkey. Holds the account until the
    transaction ends (:func:`_hold_account`)."""
    await _hold_account(session, user_id)
    if await ways_in(session, user_id=user_id) - {LoginMethod.passkey}:
        return False
    held = (
        await session.exec(
            select(func.count())
            .select_from(UserPasskey)
            .where(UserPasskey.user_id == user_id)
        )
    ).one()
    return held == 1


async def identity_is_last_way_in(
    session: AsyncSession, *, user_id: int, identity_id: int
) -> bool:
    """Whether this identity link is all that signs the account in: nothing
    else in :func:`ways_in`, and no other link a provider could answer for.
    Holds the account until the transaction ends (:func:`_hold_account`)."""
    await _hold_account(session, user_id)
    if await ways_in(session, user_id=user_id) - {LoginMethod.sso}:
        return False
    others = (
        await session.exec(
            select(func.count())
            .select_from(FederatedIdentity)
            .join(AuthProvider, AuthProvider.id == FederatedIdentity.provider_id)
            .where(
                FederatedIdentity.user_id == user_id,
                FederatedIdentity.id != identity_id,
                can_serve_login_clause(),
            )
        )
    ).one()
    return others == 0


async def unlink_identity(session: AsyncSession, identity: FederatedIdentity) -> None:
    """Remove one identity link and its stored refresh token. Stages only."""
    secret = await session.get(FederatedIdentitySecret, identity.id)
    if secret is not None:
        await session.delete(secret)
    await session.delete(identity)


async def delete_user_identities(session: AsyncSession, *, user_id: int) -> None:
    """Remove every identity link (and its stored refresh token) for a user —
    the anonymize/delete-account cleanup. Stages only."""
    identities = (
        await session.exec(
            select(FederatedIdentity).where(FederatedIdentity.user_id == user_id)
        )
    ).all()
    for identity in identities:
        await unlink_identity(session, identity)


async def find_identity(
    session: AsyncSession, *, provider_id: int, subject: str
) -> FederatedIdentity | None:
    return (
        await session.exec(
            select(FederatedIdentity).where(
                FederatedIdentity.provider_id == provider_id,
                FederatedIdentity.subject == subject,
            )
        )
    ).one_or_none()


async def any_account_exists(session: AsyncSession) -> bool:
    """Whether the deployment holds any account yet — the first one to arrive
    bootstraps it. One indexed probe rather than a count of every row.

    While there is none, registrations take turns on a transaction lock and
    each asks again once it holds it, so one of them is the first.
    """
    probe = select(User.id).limit(1)
    if (await session.exec(probe)).first() is not None:
        return True
    await advisory_lock(session, LockNamespace.FIRST_ACCOUNT)
    return (await session.exec(probe)).first() is not None


class _AddressTaken(Exception):
    """Another account already holds the asserted address, proven.

    Raised inside the provisioning savepoint so the recovery below handles a
    lost race the same way whether a constraint or a re-read found it.
    """


async def _provision(
    session: AsyncSession,
    *,
    provider: AuthProvider,
    subject: str,
    email: str | None,
    email_proved: bool,
    avatar_url: str | None,
) -> IdentityResolution:
    # No email claim: a synthetic address keyed off the IdP-controlled subject,
    # as in the existing flow. It is not a mailbox, so it is never proved. An
    # address the provider does not speak for is a claim that opens nothing:
    # the account is the provider's subject, and whoever proves the address
    # holds it.
    normalized = normalize_email(email) if email else f"{subject}@oidc.local"
    proved_by = addresses.ProvedBy.HOLDER if email and email_proved else None

    if email:
        # One provisioning at a time per address, for as long as this
        # transaction runs. Uniqueness covers proven rows, so two sign-ins
        # asserting the same *unproven* address conflict over nothing and
        # neither sees the other's uncommitted row; whichever waits here reads
        # the other's account in the check below and is answered the way a
        # sign-in that did not race is.
        await advisory_lock(session, LockNamespace.ACCOUNT_ADDRESS, normalized)

    # A random handle, not one built from the claims, so an account abandoned
    # partway through is left holding nothing that identifies its owner.
    handle, discriminator = await username_service.allocate_from_seed(session)

    user = User(
        username=handle,
        discriminator=discriminator,
        # Assigned, not picked: its owner chooses one on their next sign-in.
        username_chosen=False,
        # SSO-only account: no password. Verification treats a NULL hash as
        # never-a-match, so this account signs in only through its provider.
        hashed_password=None,
        role=UserRole.member,
        status=UserStatus.active,
        avatar_url=avatar_url,
    )
    try:
        # User + identity are inserted inside ONE savepoint: flush assigns the
        # user id, then both are staged together. A conflict rolls the savepoint
        # back (discarding our user — no orphan) while leaving the outer
        # transaction usable for the recovery reads below. (A plain flush +
        # session.rollback() would instead poison the connection and expire every
        # object, so the recovery SELECT couldn't run — hence the savepoint, the
        # same pattern the billing idempotency insert uses.)
        async with session.begin_nested():
            session.add(user)
            await session.flush()
            if user.id is None:  # populated by flush; guard also narrows the type
                raise RuntimeError("user id not assigned after flush")
            address = addresses.record_address(
                session,
                user_id=user.id,
                email=normalized,
                source=(addresses.SOURCE_OIDC if email else addresses.SOURCE_SYNTHETIC),
                proved_by=proved_by,
            )
            identity = FederatedIdentity(
                user_id=user.id,
                provider_id=provider.id,
                subject=subject,
                email_verified=proved_by is addresses.ProvedBy.HOLDER,
                last_login_at=datetime.now(UTC),
            )
            session.add(identity)
            await session.flush()
            # Asked again now the row is in: a login that committed between the
            # caller's check and this insert is visible here, and an unproven
            # claim collides with nothing, so there is no constraint to raise
            # for it. A proven holder means this account is not the one the
            # address belongs to, and the block below decides what to do about
            # that — the same decision a login that did not race makes.
            if email:
                holder = await addresses.account_holding(session, email)
                if holder is not None and holder.id != user.id:
                    raise _AddressTaken
            await addresses.settle_claims(session, address)
        # Outside the savepoint, and before the commit: a lost race raises out
        # of the block above and never reaches this, so there is no row for an
        # account that was discarded.
        await dm_settings_service.seed_for_new_account(session, user_id=user.id)
        await audit_service.record(
            session,
            event_type=AuditEventType.USER_CREATED,
            actor_user_id=user.id,
            target_user_id=user.id,
            detail={"via": "sso", "provider_id": provider.id},
        )
        await session.commit()
        await session.refresh(user)
        await session.refresh(identity)
        return IdentityResolution(
            outcome=ResolutionOutcome.PROVISIONED, user=user, identity=identity
        )
    except IntegrityError, _AddressTaken:
        # Lost a JIT race with a concurrent login. A conflicting unique insert
        # blocks until the other transaction commits, so by the time we're here
        # the winner is committed and visible; the savepoint has already discarded
        # our user (no orphan) and the outer transaction is intact. Resolve to
        # whatever the winner left — the two unique constraints give two races:
        # (a) (provider, subject) — a double-submit of the *same* login. The
        #     winner's link is ours to use.
        winner = await find_identity(session, provider_id=provider.id, subject=subject)
        if winner is not None:
            user = (
                await session.exec(select(User).where(User.id == winner.user_id))
            ).one_or_none()
            if user is not None:
                return IdentityResolution(
                    outcome=ResolutionOutcome.LINKED, user=user, identity=winner
                )
        # (b) the address — a *different* subject with the same email (a
        #     second provider, or the IdP issuing a new subject) got there first.
        #     That is now an existing, unlinked account matched by email: the same
        #     EMAIL_MATCH / EMAIL_UNPROVED decision a non-raced login makes,
        #     never a silent link. Only a real asserted email can collide here —
        #     the synthetic {subject}@oidc.local address is subject-unique, so its
        #     only race is (a).
        if email:
            matched = await addresses.account_holding(session, email)
            if matched is not None:
                outcome = (
                    ResolutionOutcome.EMAIL_MATCH
                    if email_proved
                    else ResolutionOutcome.EMAIL_UNPROVED
                )
                return IdentityResolution(outcome=outcome, user=matched)
        raise
