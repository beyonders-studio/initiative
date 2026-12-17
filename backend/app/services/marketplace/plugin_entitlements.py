"""Entitlement statements: what a community holds of a plug-in whose listing a
package names terms for.

Neutral vocabulary throughout. The **issuer** (this deployment's billing
service, on its signed boundary) sends a **statement** per (community,
listing): a compact JWS it signed, whose claims carry ``version`` and
``values``, the values the plug-in's own. This deployment stores the latest
exactly as sent, hands it to the installed plug-in as the ``entitlement`` hook
(``{"statement": "<jws>"}``), and answers the plug-in's pull for it the same
way. It never re-signs or rewrites one: the plug-in verifies the issuer's
signature with the issuer's key, which reaches it from the deployment. The
version and values kept beside it are read from the claims for this
deployment's own use: the install gate and the delivery's dedup. What a
plug-in spends is recorded in the community's credits
(:mod:`app.services.tenant.credits`).

**The statement's subject.** A statement names the community twice: by the
issuer's reference (``community_ref``), which this deployment finds it by,
and by the plug-in's own (``sub``), the ``community_ref`` that plug-in's
tokens carry there (:func:`statement_plugin`). The issuer asks for the second
before it signs, and a statement whose ``sub`` is not it, or that has none, is
refused. A statement held from before statements named the plug-in's
community still counts for this deployment's own gate, but is never handed to
a plug-in (:func:`read_statement_for_plugin`): the issuer re-signs each one.

Only a listing with terms takes part (:func:`listing_terms`): its
``access`` comes from the package serving it, under the root shipped in the
image. Every other listing has no statement, no meter and no gate.

**Install gating.** An ``entitled`` listing installs only in a community
holding an *active* statement. A statement is active unless its values carry
``active`` as a boolean that is false: an issuer that states ``active`` decides
by it, and any statement from one that does not counts.

Everything here runs on the system engine: the table has no request-path
grant, and every caller has authenticated whoever it acts for first.
"""

from __future__ import annotations

import logging
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.db import cohorts, post_commit
from app.db import session as db_session
from app.db.query import ids_in
from app.db.request_context import SystemGuild
from app.db.session import set_rls_context
from app.models.platform.marketplace import ACCESS_ENTITLED, MarketplaceListing
from app.models.platform.plugin_entitlement import PluginEntitlement
from app.models.tenant.guild_plugin import GuildPlugin
from app.models.tenant.plugin_hook_delivery import PluginHookDelivery
from app.schemas.platform.billing import statement_subject
from app.services.marketplace import plugin_refs, registration_lookup
from app.services.marketplace.catalog import REGISTRY_SOURCE
from app.services.marketplace.package_terms import ListingTerms, rates

logger = logging.getLogger(__name__)

__all__ = [
    "ENTITLEMENT_HOOK",
    "REASON_TERM_FULL",
    "Statement",
    "StoredStatement",
    "action_url",
    "after_install",
    "deliver_entitlement",
    "entitlement_blocks",
    "entitlement_satisfied",
    "gated_listings",
    "listing_terms",
    "read_statement",
    "read_statement_for_plugin",
    "statement_active",
    "statement_plugin",
    "statement_reason",
    "statements_for",
    "store_statement",
    "subject_matches",
    "terms_for_listings",
]

#: The hook a statement is delivered to.
ENTITLEMENT_HOOK = "entitlement"
#: How long a queued statement's version is remembered for the install, so
#: the same one is not queued for it twice.
DELIVERY_TTL = timedelta(hours=24)


@dataclass(frozen=True)
class Statement:
    #: The signed statement, exactly as the issuer sent it.
    jws: str
    version: int
    values: dict[str, Any]
    #: The plug-in's name for the community (``sub``), or ``None`` when the
    #: statement names none.
    subject: str | None = None

    @classmethod
    def of(cls, row: PluginEntitlement) -> Statement:
        return cls(
            jws=row.statement,
            version=row.version,
            values=dict(row.values),
            subject=statement_subject(row.statement),
        )


@dataclass(frozen=True)
class StoredStatement:
    #: The version held after the write.
    version: int
    #: Whether the statement sent replaced the one held.
    applied: bool


def statement_active(values: Mapping[str, Any]) -> bool:
    """Whether a statement entitles its community: unless it says ``active``
    is false, it does (see the module docstring)."""
    active = values.get("active")
    return active if isinstance(active, bool) else True


#: Why a statement isn't active, as billing says it: the deployment's term
#: for the listing has no seat left for this community. Not a price: the way
#: on is a request to the deployment's owners, never a purchase.
REASON_TERM_FULL = "term_full"


def statement_reason(values: Mapping[str, Any]) -> str | None:
    """Why an inactive statement isn't active, when it says: the ``reason``
    beside ``active: false``, passed through as billing sent it."""
    if statement_active(values):
        return None
    reason = values.get("reason")
    return reason if isinstance(reason, str) and reason else None


# --- terms --------------------------------------------------------------------------


def _terms_honoured() -> bool:
    # Imported here: the registry client imports this package's catalog.
    from app.services.marketplace.tuf_registry import configured_root_is_builtin

    return configured_root_is_builtin()


def _terms(listing: MarketplaceListing) -> ListingTerms | None:
    if listing.access is None or listing.source != REGISTRY_SOURCE:
        return None
    return ListingTerms(
        access=listing.access,
        mandatory=bool(listing.mandatory),
        meters=rates(listing.meters or {}),
    )


def terms_for_listings(
    listings: Collection[MarketplaceListing],
) -> dict[str, ListingTerms]:
    """The terms each of ``listings`` holds, by uid; a listing without any is
    left out. Every listing is without any under a root other than the one
    shipped in the image."""
    if not listings or not _terms_honoured():
        return {}
    return {
        listing.uid: terms
        for listing in listings
        if (terms := _terms(listing)) is not None
    }


async def listing_terms(
    listing_uid: str | None, session: AsyncSession | None = None
) -> ListingTerms | None:
    """The terms a package gives listing ``listing_uid``, or ``None``.

    Read on ``session`` when given (any role that reads the catalog), else on
    a system-engine session of its own.
    """
    if not listing_uid or not _terms_honoured():
        return None
    statement = select(MarketplaceListing).where(MarketplaceListing.uid == listing_uid)
    if session is not None:
        listing = (await session.exec(statement)).first()
    else:
        async with db_session.SystemSessionLocal() as system_session:
            listing = (await system_session.exec(statement)).first()
    return _terms(listing) if listing is not None else None


# --- statements ---------------------------------------------------------------------


async def statement_plugin(listing_uid: str) -> str | None:
    """The plug-in a statement for ``listing_uid`` is for, by its
    registration's ``public_id``: the sector whose name for a community the
    statement's ``sub`` carries. ``None`` when no registration speaks for the
    listing."""
    registration = await registration_lookup.listing_registration(listing_uid)
    return None if registration is None else registration.public_id


async def subject_matches(guild_id: int, listing_uid: str, sub: str) -> bool:
    """Whether ``sub`` is the name the listing's plug-in has for the community:
    the ``community_ref`` its tokens there carry. Mints nothing, since the
    issuer signs only with a name this deployment handed it."""
    public_id = await statement_plugin(listing_uid)
    if public_id is None:
        return False
    held = await plugin_refs.existing_plugin_guild_ref(
        guild_id=guild_id, public_id=public_id
    )
    return held is not None and held == sub


async def read_statement(guild_id: int, listing_uid: str) -> Statement | None:
    """The statement held for one (community, listing), or ``None``."""
    async with db_session.SystemSessionLocal() as session:
        row = await session.get(PluginEntitlement, (guild_id, listing_uid))
    return Statement.of(row) if row else None


async def read_statement_for_plugin(
    guild_id: int, listing_uid: str
) -> Statement | None:
    """The statement to hand the listing's plug-in for one community: the one
    held, when it names the plug-in's community; ``None`` otherwise."""
    statement = await read_statement(guild_id, listing_uid)
    return statement if statement is not None and statement.subject else None


async def statements_for(
    guild_id: int, listing_uids: Collection[str]
) -> dict[str, Statement]:
    """The statements held for ``guild_id`` among ``listing_uids``, by uid."""
    if not listing_uids:
        return {}
    async with db_session.SystemSessionLocal() as session:
        rows = (
            await session.exec(
                select(PluginEntitlement).where(
                    PluginEntitlement.guild_id == guild_id,
                    ids_in(col(PluginEntitlement.listing_uid), listing_uids),
                )
            )
        ).all()
    return {row.listing_uid: Statement.of(row) for row in rows}


def entitlement_satisfied(
    terms: ListingTerms | None, statement: Statement | None
) -> bool:
    """Whether a community may install a listing with ``terms`` while holding
    ``statement``: anything but an ``entitled`` listing may, and that one only
    on an active statement."""
    if terms is None or terms.access != ACCESS_ENTITLED:
        return True
    return statement is not None and statement_active(statement.values)


async def entitlement_blocks(
    guild_id: int, listing_uid: str, session: AsyncSession | None = None
) -> bool:
    """Whether ``guild_id`` may not install ``listing_uid`` for want of an
    active entitlement statement."""
    terms = await listing_terms(listing_uid, session)
    if terms is None or terms.access != ACCESS_ENTITLED:
        return False
    return not entitlement_satisfied(terms, await read_statement(guild_id, listing_uid))


async def gated_listings(
    guild_id: int, listings: Collection[MarketplaceListing]
) -> dict[str, str | None]:
    """The uids among ``listings`` that ``guild_id`` may not install for want
    of an active entitlement statement, each with the statement's reason when
    it gives one (:func:`statement_reason`). Two queries for any number."""
    entitled = {
        uid: terms
        for uid, terms in terms_for_listings(listings).items()
        if terms.access == ACCESS_ENTITLED
    }
    if not entitled:
        return {}
    held = await statements_for(guild_id, entitled)
    return {
        uid: (statement_reason(held[uid].values) if uid in held else None)
        for uid, terms in entitled.items()
        if not entitlement_satisfied(terms, held.get(uid))
    }


def action_url(listing_uid: str) -> str | None:
    """Where a community acts on its entitlement for a listing: the
    deployment's billing portal, on the manage page with the listing's
    purchase open, or ``None`` with no portal. The client opens it with a
    portal handoff, which is what names the community: no id of ours is in
    the address."""
    base = (settings.BILLING_URL or "").strip().rstrip("/")
    if not base:
        return None
    return f"{base}/manage?app={quote(listing_uid, safe='')}"


async def store_statement(
    guild_id: int,
    listing_uid: str,
    *,
    statement: str,
    version: int,
    values: Mapping[str, Any],
) -> StoredStatement:
    """Keep a statement when it is newer than the one held.

    ``statement`` is the signed statement exactly as the issuer sent it, and
    ``version`` and ``values`` its claims, which the caller has read from it.
    One statement: insert, or replace a row holding a lower version. A version
    no higher than the one held changes nothing and reports what is held.
    """
    now = datetime.now(UTC)
    insert = pg_insert(PluginEntitlement).values(
        guild_id=guild_id,
        listing_uid=listing_uid,
        statement=statement,
        version=version,
        values=dict(values),
        received_at=now,
    )
    upsert = insert.on_conflict_do_update(
        index_elements=[PluginEntitlement.guild_id, PluginEntitlement.listing_uid],
        set_={
            "statement": insert.excluded.statement,
            "version": insert.excluded.version,
            "values": insert.excluded["values"],
            "received_at": insert.excluded.received_at,
        },
        where=col(PluginEntitlement.version) < insert.excluded.version,
    ).returning(PluginEntitlement.version)
    async with db_session.SystemSessionLocal() as session:
        written = (await session.exec(upsert)).first()
        if written is not None:
            await session.commit()
            return StoredStatement(version=int(written[0]), applied=True)
        held = await session.get(PluginEntitlement, (guild_id, listing_uid))
        held_version = held.version if held is not None else version
        await session.rollback()
    return StoredStatement(version=held_version, applied=False)


# --- delivery ---------------------------------------------------------------------------


async def _install_owed(
    guild_id: int, listing_uid: str, version: int
) -> tuple[GuildPlugin, registration_lookup.RegistrationSnapshot] | None:
    """The live install of ``listing_uid`` in ``guild_id`` that has not been
    handed statement ``version``, with its registration, or ``None``."""
    from app.services.tenant.plugin_channels import owns_install

    async with cohorts.system_session(guild_id) as session:
        await set_rls_context(session, SystemGuild(guild_id, read_only=True))
        plugin = (
            await session.exec(
                select(GuildPlugin).where(GuildPlugin.listing_uid == listing_uid)
            )
        ).first()
        if plugin is None or not plugin.enabled:
            return None
        registration = await registration_lookup.registration_for_definition(
            plugin.definition, listing_uid=plugin.listing_uid
        )
        if (
            registration is None
            or registration.declarative
            or not registration.live_in(guild_id)
            or not owns_install(plugin, registration)
        ):
            return None
        seen = (
            await session.exec(
                select(PluginHookDelivery.delivery_id).where(
                    PluginHookDelivery.install_id == plugin.id,
                    PluginHookDelivery.delivery_id == _delivery_id(version),
                    PluginHookDelivery.expires_at > datetime.now(UTC),
                )
            )
        ).first()
    return None if seen is not None else (plugin, registration)


def _delivery_id(version: int) -> str:
    return f"{ENTITLEMENT_HOOK}:{version}"


async def _remember(guild_id: int, install_id: int, version: int) -> None:
    expires_at = datetime.now(UTC) + DELIVERY_TTL
    statement = pg_insert(PluginHookDelivery).values(
        install_id=install_id, delivery_id=_delivery_id(version), expires_at=expires_at
    )
    async with cohorts.system_session(guild_id) as session:
        await set_rls_context(session, SystemGuild(guild_id))
        await session.exec(
            statement.on_conflict_do_update(
                index_elements=[
                    PluginHookDelivery.install_id,
                    PluginHookDelivery.delivery_id,
                ],
                set_={"expires_at": expires_at},
            )
        )
        await session.commit()


async def deliver_entitlement(guild_id: int, listing_uid: str) -> bool:
    """Hand the installed plug-in the statement held for ``listing_uid`` in
    ``guild_id``, as its ``entitlement`` hook with ``{"statement": "<jws>"}``,
    the signed statement exactly as the issuer sent it.

    Written to the community-hook queue
    (:func:`app.services.marketplace.community_hooks.deliver_community_hook`),
    which delivers it with retries and backoff, replaces a statement still
    waiting with a newer one, and records a 404 as a plug-in that does not take
    the hook. Nothing is queued when there is no statement, no live install,
    or the install was already handed this version. The plug-in can also pull
    the statement whenever it likes. Returns whether it was queued. Never
    raises.
    """
    from app.services.marketplace import community_hooks

    try:
        statement = await read_statement_for_plugin(guild_id, listing_uid)
        if statement is None:
            return False
        owed = await _install_owed(guild_id, listing_uid, statement.version)
        if owed is None:
            return False
        plugin, registration = owed
        queued = await community_hooks.deliver_community_hook(
            guild_id=guild_id,
            public_id=registration.public_id,
            hook=ENTITLEMENT_HOOK,
            body={"statement": statement.jws},
            install_id=plugin.id,
        )
        if queued:
            await _remember(guild_id, int(plugin.id), statement.version)
        return queued
    except Exception:
        logger.exception("plug-in entitlements: delivery for guild %s failed", guild_id)
        return False


# --- the install's lifecycle ------------------------------------------------------------


async def _installed(guild_id: int, listing_uid: str) -> None:
    if await listing_terms(listing_uid) is None:
        return
    await deliver_entitlement(guild_id, listing_uid)


def after_install(session: AsyncSession, guild_id: int, listing_uid: str) -> None:
    """Once ``session`` commits an install of ``listing_uid``: hand the
    plug-in the statement already held for the community. The issuer learns
    of the install from the change log (``app.services.platform.billing_changes``)."""
    post_commit.after_commit(session, lambda: _installed(guild_id, listing_uid))
