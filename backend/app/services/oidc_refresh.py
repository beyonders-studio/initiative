from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.encryption import decrypt_token, encrypt_token
from app.db import session as db_session
from app.models.platform.auth_provider import AuthProvider
from app.models.platform.federated_identity import FederatedIdentity
from app.models.platform.federated_identity_secret import FederatedIdentitySecret
from app.models.platform.user import User
from app.services.auth import provider_registry
from app.services.auth.oidc.provider import OidcFlowError, OidcProvider
from app.services.background_tasks import Loop
from app.services.oidc_sync import (
    extract_claim_values,
    placement_claims,
    sync_oidc_assignments,
)
from app.services.platform import provider_placement

logger = logging.getLogger(__name__)

OIDC_SYNC_POLL_SECONDS = 300  # 5 minutes
_SYNC_INTERVAL = timedelta(minutes=15)


async def _refresh_and_sync_identity(
    session: AsyncSession,
    *,
    oidc: OidcProvider,
    identity: FederatedIdentity,
    secret: FederatedIdentitySecret,
    user: User,
    claim_path: str | None,
    placement_claim_names: set[str],
) -> bool:
    """Refresh one identity link's token and sync claims. True on success.

    What comes back has to speak for the subject the link was made for: an
    id_token that does not verify, or an id_token or userinfo naming another
    ``sub``, leaves this pass unreconciled (OIDC Core §12.2, §5.3.2).

    ``placement_claim_names`` are the claims the provider's rules are decided
    by besides the groups (:func:`placement_claims`). A refresh that carries no
    id_token and whose userinfo lacks one of them is not reconciled this pass:
    those claims are read from the id_token at sign-in, and a reconciliation
    without them would read as an arrival none of the rules count.

    A provider that cannot be discovered raises :class:`OidcFlowError`: that is
    the provider's failure, not the link's.
    """
    try:
        refresh_token = decrypt_token(secret.refresh_token_encrypted)
    except Exception:
        logger.warning("Failed to decrypt refresh token for user %s; clearing", user.id)
        secret.refresh_token_encrypted = None
        session.add(secret)
        await session.commit()
        return False

    try:
        refreshed = await oidc.refresh(refresh_token)
    except OidcFlowError as exc:
        if exc.code == "discovery_failed":
            raise
        if exc.code == "refresh_token_refused":
            logger.warning(
                "Refresh token revoked/expired for user %s; clearing", user.id
            )
            secret.refresh_token_encrypted = None
            session.add(secret)
            await session.commit()
        else:
            logger.warning(
                "OIDC refresh failed for user %s (%s)", user.id, exc.code, exc_info=True
            )
        return False

    # Handle token rotation - commit immediately to prevent loss
    if refreshed.refresh_token:
        secret.refresh_token_encrypted = encrypt_token(refreshed.refresh_token)
        session.add(secret)
        await session.commit()

    try:
        userinfo = await oidc.fetch_userinfo(refreshed.access_token)
    except OidcFlowError:
        logger.warning(
            "OIDC userinfo failed during refresh for user %s", user.id, exc_info=True
        )
        return False

    id_token_claims = refreshed.claims
    if refreshed.rejected or any(
        said is not None and said.get("sub") != identity.subject
        for said in (id_token_claims, userinfo)
    ):
        logger.warning(
            "OIDC refresh for user %s left unreconciled (identity %s): %s",
            user.id,
            identity.id,
            refreshed.rejected or "subject_mismatch",
        )
        return False

    profile = userinfo or {}
    claim_values = (
        extract_claim_values(profile, id_token_claims, claim_path)
        if claim_path
        else set()
    )
    # The verified id_token first; userinfo fills in what it does not carry,
    # as it does at sign-in.
    claims = dict(id_token_claims or {})
    for key, value in profile.items():
        claims.setdefault(key, value)
    if id_token_claims is None:
        missing = sorted(
            name
            for name in placement_claim_names
            if not extract_claim_values(claims, None, name)
        )
        # A provider with no userinfo endpoint asserts nothing without one.
        if missing or userinfo is None:
            logger.info(
                "OIDC refresh sync for %s: no id_token and userinfo lacks %s; "
                "memberships left as they are until the next sign-in or refresh",
                user.id,
                ", ".join(missing) or "every claim",
            )
            identity.last_synced_at = datetime.now(UTC)
            session.add(identity)
            await session.commit()
            return True
    sync_result = await sync_oidc_assignments(
        session,
        user_id=user.id,
        # The link being refreshed says whose claims these are, so the
        # reconciliation reaches only what that provider granted.
        provider_id=identity.provider_id,
        claim_values=claim_values,
        claims=claims,
    )
    logger.info(
        "OIDC refresh sync for %s: +%d/~%d/-%d guilds, +%d/~%d/-%d initiatives",
        user.id,
        len(sync_result.guilds_added),
        len(sync_result.guilds_updated),
        len(sync_result.guilds_removed),
        len(sync_result.initiatives_added),
        len(sync_result.initiatives_updated),
        len(sync_result.initiatives_removed),
    )

    identity.last_synced_at = datetime.now(UTC)
    session.add(identity)
    await session.commit()
    return True


async def process_oidc_refresh_sync() -> None:
    """Re-read claims for every provider whose arrivals are reconciled
    against its rules (:func:`provider_placement.syncs_placement`).

    Each provider is swept on its own: its identities, its claim path, its
    credentials. A membership one provider granted is reconciled by that
    provider's sweep and no other.
    """
    async with db_session.SystemSessionLocal() as session:
        provider_ids = (
            await session.exec(
                select(AuthProvider.id).where(
                    AuthProvider.enabled == True,
                    provider_placement.syncs_placement(),
                    AuthProvider.issuer.is_not(None),
                    AuthProvider.client_id.is_not(None),
                )
            )
        ).all()

    # A session each, rather than one shared across the loop. A sweep commits
    # as it goes, so a shared session would carry one provider's half-finished
    # transaction into the next, and a failure would leave every provider after
    # it querying a session that has nothing to give.
    for provider_id in provider_ids:
        loop.beat()
        try:
            async with db_session.SystemSessionLocal() as session:
                provider = await session.get(AuthProvider, provider_id)
                if provider is None:
                    continue
                await _sweep_provider(session, provider)
        except Exception:
            logger.exception(
                "oidc-refresh-sync: provider %s did not complete", provider_id
            )


async def _sweep_provider(session: AsyncSession, provider: AuthProvider) -> None:
    claim_path = provider.role_claim_path
    if not provider.issuer or not provider.client_id:
        return
    if not await provider_placement.provider_syncs_placement(
        session, provider_id=provider.id
    ):
        return
    # Only a confidential client is swept.
    if not await provider_registry.secret_is_set(session, provider.id):
        return

    cutoff = datetime.now(UTC) - _SYNC_INTERVAL
    stmt = (
        select(FederatedIdentity, FederatedIdentitySecret, User)
        .join(
            FederatedIdentitySecret,
            FederatedIdentitySecret.identity_id == FederatedIdentity.id,
        )
        .join(User, User.id == FederatedIdentity.user_id)
        .where(
            FederatedIdentity.provider_id == provider.id,
            FederatedIdentitySecret.refresh_token_encrypted.is_not(None),
            (FederatedIdentity.last_synced_at < cutoff)
            | FederatedIdentity.last_synced_at.is_(None),
        )
    )
    due = (await session.exec(stmt)).all()

    if not due:
        logger.debug(
            "oidc-refresh-sync: no identities due for provider %s", provider.slug
        )
        return

    oidc = await provider_registry.build_oidc_provider(session, provider)
    placement_claim_names = await placement_claims(session, provider_id=provider.id)
    succeeded = 0
    revoked = 0
    for identity, secret, user in due:
        # Each identity is two calls to the provider under their own timeouts,
        # so a provider with many people is a long pass.
        loop.beat()
        try:
            ok = await _refresh_and_sync_identity(
                session,
                oidc=oidc,
                identity=identity,
                secret=secret,
                user=user,
                claim_path=claim_path,
                placement_claim_names=placement_claim_names,
            )
        except OidcFlowError:
            logger.warning(
                "Failed to fetch OIDC metadata for background sync (provider %s)",
                provider.slug,
                exc_info=True,
            )
            return
        if ok:
            succeeded += 1
        elif secret.refresh_token_encrypted is None:
            revoked += 1

    logger.info(
        "OIDC refresh sync (%s): processed %d identities, %d succeeded, "
        "%d token(s) revoked",
        provider.slug,
        len(due),
        succeeded,
        revoked,
    )


#: The sync's loop.
loop = Loop("oidc-refresh-sync", interval=OIDC_SYNC_POLL_SECONDS)
