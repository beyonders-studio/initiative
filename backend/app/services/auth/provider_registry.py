"""The login-provider registry's CRUD core.

``auth_providers`` is the **operator's**, all of it. A community does not own a
provider; it owns a connection to one (see
``app.services.auth.guild_provider_connections``), so there is one namespace
here and one set of slugs.

The client secret is write-only: encrypted into the ``auth_provider_secrets``
companion and never returned; reads carry ``secret_set`` and its
``secret_hint`` instead. Every caller
runs on the system engine — neither table carries request-path grants.
"""

import logging

from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlmodel import delete, select, update
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.audit_events import AuditEventType
from app.core.config import API_V1_STR
from app.core.config import settings as app_config
from app.core.encryption import SALT_OIDC_CLIENT_SECRET, decrypt_field, encrypt_field
from app.core.messages import AuthProviderMessages
from app.core.secret_hint import sealed_hint
from app.db.errors import (
    STILL_REFERENCED_SQLSTATES,
    UNIQUE_VIOLATION_SQLSTATE,
    dbapi_sqlstate,
)
from app.db.query import ids_in
from app.models.platform.auth_provider import AuthProvider
from app.models.platform.auth_provider_domain import AuthProviderDomain
from app.models.platform.auth_provider_secret import AuthProviderSecret
from app.models.platform.oidc_claim_mapping import (
    OIDCClaimMapping,
    OIDCMappingTargetType,
)
from app.schemas.platform.settings import (
    AuthProviderCreate,
    AuthProviderOwnerRead,
    AuthProviderUpdate,
)
from app.services import audit as audit_service
from app.services.auth import identity as identity_service
from app.services.auth.oidc.discovery import OidcDiscovery
from app.services.auth.oidc.jwks import JwksResolver
from app.services.auth.oidc.provider import OidcClientConfig, OidcProvider
from app.services.platform import auth_posture

logger = logging.getLogger(__name__)

#: The provider columns a record names when one of them moves. The secret is
#: not among them — it lives in the companion row and is reported as a
#: boolean beside the diff.
AUDITED_FIELDS: tuple[str, ...] = (
    "display_name",
    "kind",
    "enabled",
    "issuer",
    "client_id",
    "scopes",
    "role_claim_path",
    "allow_jit",
    "listed",
    "asserts_second_factor",
    "icon",
    "button_style",
)


def provider_callback_url(slug: str) -> str:
    """Where a provider sends the browser back, which is what an operator
    registers with their IdP.

    One provider, one address. Built here so the address shown in settings and
    the address sent to the IdP come from one place.
    """
    base = app_config.APP_URL.rstrip("/")
    return f"{base}{API_V1_STR}/auth/{slug}/callback"


def frontend_callback_url() -> str:
    """The web app's page a provider sign-in finishes on, after the callback
    above has done its work."""
    return f"{app_config.APP_URL.rstrip('/')}/oidc/callback"


def owner_read(
    row: AuthProvider, *, sealed_secret: str | None, email_domains: list[str]
) -> AuthProviderOwnerRead:
    """``sealed_secret`` is the stored client secret, still encrypted."""
    return AuthProviderOwnerRead(
        id=row.id,
        slug=row.slug,
        display_name=row.display_name,
        kind=row.kind,
        enabled=row.enabled,
        issuer=row.issuer,
        client_id=row.client_id,
        scopes=row.scopes,
        role_claim_path=row.role_claim_path,
        allow_jit=row.allow_jit,
        listed=row.listed,
        email_domains=email_domains,
        asserts_second_factor=row.asserts_second_factor,
        icon=row.icon,
        button_style=row.button_style,
        secret_set=bool(sealed_secret),
        secret_hint=sealed_hint(sealed_secret, SALT_OIDC_CLIENT_SECRET),
        callback_url=provider_callback_url(row.slug),
    )


async def sealed_secret(session: AsyncSession, provider_id: int) -> str | None:
    """The provider's stored client secret, still encrypted."""
    secret = await session.get(AuthProviderSecret, provider_id)
    return secret.client_secret_encrypted if secret else None


async def secret_is_set(session: AsyncSession, provider_id: int) -> bool:
    return bool(await sealed_secret(session, provider_id))


async def email_domains(
    session: AsyncSession, provider_ids: list[int]
) -> dict[int, list[str]]:
    """The email domains each provider speaks for, by provider id."""
    by_provider: dict[int, list[str]] = {pid: [] for pid in provider_ids}
    rows = await session.exec(
        select(AuthProviderDomain)
        .where(ids_in(AuthProviderDomain.provider_id, provider_ids))
        .order_by(AuthProviderDomain.domain)
    )
    for row in rows:
        by_provider[row.provider_id].append(row.domain)
    return by_provider


async def _read(session: AsyncSession, row: AuthProvider) -> AuthProviderOwnerRead:
    return owner_read(
        row,
        sealed_secret=await sealed_secret(session, row.id),
        email_domains=(await email_domains(session, [row.id]))[row.id],
    )


async def _set_email_domains(
    session: AsyncSession, provider_id: int, domains: list[str]
) -> None:
    """Replace the domains a provider speaks for. A domain another provider
    lists already is refused: one provider speaks for a mailbox. Stages only."""
    await session.exec(
        delete(AuthProviderDomain).where(AuthProviderDomain.provider_id == provider_id)
    )
    session.add_all(
        AuthProviderDomain(domain=domain, provider_id=provider_id) for domain in domains
    )
    try:
        # The primary key is the check, so two saves at once cannot both list
        # a domain; the savepoint leaves the caller's transaction usable.
        async with session.begin_nested():
            await session.flush()
    except IntegrityError as exc:
        if dbapi_sqlstate(exc) != UNIQUE_VIOLATION_SQLSTATE:
            raise
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=AuthProviderMessages.DOMAIN_TAKEN,
        ) from exc


# Shared by every client built below, so discovery and JWKS caching work
# across sign-ins and the refresh sweep; each OidcProvider is configuration
# composed around them.
_oidc_discovery = OidcDiscovery()
_oidc_jwks = JwksResolver()


async def build_oidc_provider(session: AsyncSession, row: AuthProvider) -> OidcProvider:
    """The relying-party client for one provider row: the one builder, for
    sign-in and the refresh sweep alike. The registry row is the client's
    source of truth; ``None`` for the secret (a public, PKCE-only client) is
    valid. Tests monkeypatch this builder to point flows at a fake IdP."""
    sealed = await sealed_secret(session, row.id)
    return OidcProvider(
        OidcClientConfig(
            issuer=row.issuer,
            client_id=row.client_id,
            redirect_uri=provider_callback_url(row.slug),
            client_secret=(
                decrypt_field(sealed, SALT_OIDC_CLIENT_SECRET) if sealed else None
            ),
            scopes=row.scopes or "openid",
            # One sign-in, so a login-flow state binds to the provider's slug:
            # a community is not a party to the flow, it applies what it said
            # about the provider afterwards.
            provider_slug=row.slug,
        ),
        discovery=_oidc_discovery,
        jwks=_oidc_jwks,
    )


async def set_provider_secret(
    session: AsyncSession, provider_id: int, client_secret: str | None
) -> None:
    """Store (or clear, with ``None``/empty) the encrypted client secret in
    the companion row; clearing deletes the row rather than leaving an empty
    one. Stages only — the caller commits."""
    secret = await session.get(AuthProviderSecret, provider_id)
    if not client_secret:
        if secret is not None:
            await session.delete(secret)
        return
    encrypted = encrypt_field(client_secret, SALT_OIDC_CLIENT_SECRET)
    if secret is None:
        secret = AuthProviderSecret(
            provider_id=provider_id, client_secret_encrypted=encrypted
        )
    else:
        secret.client_secret_encrypted = encrypted
    session.add(secret)


async def editable_provider(session: AsyncSession, provider_id: int) -> AuthProvider:
    """The row for one id, or the 404 the CRUD contract promises."""
    row = (
        await session.exec(select(AuthProvider).where(AuthProvider.id == provider_id))
    ).one_or_none()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=AuthProviderMessages.NOT_FOUND,
        )
    return row


async def list_providers(session: AsyncSession) -> list[AuthProviderOwnerRead]:
    rows = (
        await session.exec(select(AuthProvider).order_by(AuthProvider.display_name))
    ).all()
    row_ids = [row.id for row in rows]
    sealed: dict[int, str] = {}
    if row_ids:
        sealed = dict(
            (
                await session.exec(
                    select(
                        AuthProviderSecret.provider_id,
                        AuthProviderSecret.client_secret_encrypted,
                    ).where(
                        ids_in(AuthProviderSecret.provider_id, row_ids),
                        AuthProviderSecret.client_secret_encrypted.is_not(None),
                    )
                )
            ).all()
        )
    domains = await email_domains(session, row_ids)
    return [
        owner_read(row, sealed_secret=sealed.get(row.id), email_domains=domains[row.id])
        for row in rows
    ]


async def create_provider(
    session: AsyncSession,
    provider_in: AuthProviderCreate,
    *,
    actor_user_id: int | None = None,
) -> AuthProviderOwnerRead:
    """Create a provider. Slugs are unique across the registry (409).

    ``actor_user_id`` is who made it, for the record staged beside the insert.
    """
    existing = (
        await session.exec(
            select(AuthProvider.id).where(AuthProvider.slug == provider_in.slug)
        )
    ).first()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=AuthProviderMessages.SLUG_TAKEN,
        )

    row = AuthProvider(
        **provider_in.model_dump(exclude={"client_secret", "email_domains"})
    )
    session.add(row)
    # The unique constraint backs the check above; a concurrent create that
    # slips between them still gets the promised 409.
    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        if dbapi_sqlstate(exc) != UNIQUE_VIOLATION_SQLSTATE:
            raise
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=AuthProviderMessages.SLUG_TAKEN,
        ) from exc
    await set_provider_secret(session, row.id, provider_in.client_secret)
    await _set_email_domains(session, row.id, provider_in.email_domains)
    await audit_service.record(
        session,
        event_type=AuditEventType.AUTH_PROVIDER_CREATED,
        actor_user_id=actor_user_id,
        target_type="auth_provider",
        target_id=row.id,
        detail={
            **audit_service.changed_fields(
                {}, audit_service.snapshot(row, AUDITED_FIELDS)
            ),
            "secret_set": bool(provider_in.client_secret),
            "email_domains": provider_in.email_domains,
        },
    )
    await session.commit()
    await session.refresh(row)
    logger.info("auth provider %s (%s) created", row.slug, row.id)
    return await _read(session, row)


async def update_provider(
    session: AsyncSession,
    provider_id: int,
    provider_in: AuthProviderUpdate,
    *,
    actor_user_id: int | None = None,
) -> AuthProviderOwnerRead:
    row = await editable_provider(session, provider_id)
    update_data = provider_in.model_dump(exclude_unset=True)
    before = audit_service.snapshot(row, AUDITED_FIELDS)
    # Absent leaves the stored secret alone; present replaces or clears it.
    secret_changed = "client_secret" in update_data

    # Write-only secret: absent = keep, empty = clear, value = replace.
    if "client_secret" in update_data:
        await set_provider_secret(session, row.id, update_data.pop("client_secret"))
    domains_detail: dict[str, list[str]] = {}
    if "email_domains" in update_data:
        listed_before = (await email_domains(session, [row.id]))[row.id]
        listed_after = update_data.pop("email_domains")
        if sorted(listed_after) != listed_before:
            await _set_email_domains(session, row.id, listed_after)
            domains_detail = {"email_domains": listed_after}

    for field_name, value in update_data.items():
        setattr(row, field_name, value)
    session.add(row)
    changed = audit_service.changed_fields(
        before, audit_service.snapshot(row, AUDITED_FIELDS)
    )
    if changed["changed"] or secret_changed or domains_detail:
        await audit_service.record(
            session,
            event_type=AuditEventType.AUTH_PROVIDER_UPDATED,
            actor_user_id=actor_user_id,
            target_type="auth_provider",
            target_id=row.id,
            detail={**changed, "secret_changed": secret_changed, **domains_detail},
        )
    await session.commit()
    await session.refresh(row)
    return await _read(session, row)


async def _release_in_each_guild(
    provider_id: int, rule_ids: dict[int, list[int]]
) -> None:
    """Clear a deleted provider from every guild's ``initiative_members``, and
    drop the initiatives its rules placed people in: ``rule_ids``, by guild.

    Guild by guild, because the tables exist once per schema. Provider
    deletion is rare, so the walk is not on any hot path.
    """
    from app.models.tenant.claim_rule_initiative import ClaimRuleInitiative
    from app.models.tenant.initiative import InitiativeMember
    from app.services.guild_sweeps import Scope, each_guild

    async def release(guild_session: AsyncSession, guild_id: int) -> None:
        await guild_session.exec(
            update(InitiativeMember)
            .where(InitiativeMember.oidc_provider_id == provider_id)
            .values(oidc_provider_id=None)
        )
        if guild_id in rule_ids:
            await guild_session.exec(
                delete(ClaimRuleInitiative).where(
                    ids_in(ClaimRuleInitiative.rule_id, rule_ids[guild_id])
                )
            )

    await each_guild(
        [(Scope.PROVISIONED, release)], name="auth-provider-initiative-release"
    )


async def delete_provider(
    session: AsyncSession, provider_id: int, *, actor_user_id: int | None = None
) -> None:
    """Delete a provider. Its linked identities (and their stored refresh
    tokens) go with it via cascade — users who signed in through it keep their
    accounts and any other sign-in methods.

    Three refusals, all 409. A provider some community's sign-in requirement
    names, or one some community connects through: both are foreign keys with
    ``RESTRICT``, and both mean somebody's way in. And a provider that is some
    account's only credential: those people set a password or link another
    provider first, and then it deletes.
    """
    row = await editable_provider(session, provider_id)
    # Lock the row before counting. Inserting a ``federated_identities`` row
    # takes FOR KEY SHARE on the provider it references, which FOR UPDATE
    # conflicts with — so a login provisioning an account either lands before
    # the count and is seen by it, or waits and then fails the foreign key.
    await session.exec(
        select(AuthProvider.id).where(AuthProvider.id == row.id).with_for_update()
    )
    stranded = await identity_service.sole_credential_user_count(
        session,
        provider_id=row.id,
        permitted=await auth_posture.resolve_login_methods(session),
    )
    if stranded:
        logger.info(
            "auth provider %s (%s) delete refused: sole credential for %d account(s)",
            row.slug,
            provider_id,
            stranded,
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=AuthProviderMessages.SOLE_CREDENTIAL,
        )
    kind = row.kind
    # Its rules go with it (``ON DELETE CASCADE``); the initiatives they place
    # people in are kept in each community's schema, under their ids.
    rule_ids: dict[int, list[int]] = {}
    for guild_id, rule_id in (
        await session.exec(
            select(OIDCClaimMapping.guild_id, OIDCClaimMapping.id).where(
                OIDCClaimMapping.provider_id == row.id,
                OIDCClaimMapping.target_type == OIDCMappingTargetType.initiative,
            )
        )
    ).all():
        if rule_id is not None:
            rule_ids.setdefault(guild_id, []).append(rule_id)
    secret = await session.get(AuthProviderSecret, row.id)
    if secret is not None:
        await session.delete(secret)
    await session.delete(row)
    await audit_service.record(
        session,
        event_type=AuditEventType.AUTH_PROVIDER_DELETED,
        actor_user_id=actor_user_id,
        target_type="auth_provider",
        target_id=provider_id,
        detail={"kind": kind},
    )
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        if dbapi_sqlstate(exc) not in STILL_REFERENCED_SQLSTATES:
            raise
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=AuthProviderMessages.IN_USE,
        ) from exc
    # Guild-side memberships release their manager once the provider is gone.
    # The shared table's foreign key does it on its own (``ON DELETE SET
    # NULL``); ``initiative_members`` lives in a guild schema and carries no
    # key across that line, so the same clearing is written by hand. The row is
    # then unmanaged, which is what it is: no provider answers for it.
    await _release_in_each_guild(provider_id, rule_ids)
    logger.info("auth provider %s (%s) deleted", row.slug, provider_id)
