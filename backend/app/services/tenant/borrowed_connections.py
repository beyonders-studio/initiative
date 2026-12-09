"""A connection one plug-in borrows from another.

A container plug-in's static connection may name another plug-in's
(``borrow``), of the same publisher, whose connection lends itself (``lend``).
It holds no credential of its own. Connecting it sends its ``after_connect``
the lent connection's non-secret values and access token, both read from the
one stored state. What that answers is stored, together with that state's
identity (:func:`_identity`): its values and its grant, which every save or
connect of the lent connection renews and no token renewal does. The borrowed
connection's token is the lent connection's, read with the state it came
from, only while that state's identity is still the one checked: a lender
connected again, to the same account or another, is checked again first. So
the borrower never acts on a grant it did not check.

The lender is usable when it is installed, switched on and live in the same
community, its pinned connection still lends, it is the same publisher's, its
connection is made, and the community lets the borrower call it
(``plugins:<lender>``, granted and still requested).
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.messages import GuildPluginMessages, PluginChannelMessages
from app.core.plugin_scopes import plugin_scope
from app.db.session import routed_guild_id
from app.models.tenant.guild_plugin import GuildPlugin
from app.services.marketplace import plugin_installs, registration_lookup
from app.services.marketplace.manifest_values import publisher_of
from app.services.marketplace.registration_lookup import RegistrationSnapshot
from app.services.tenant import guild_plugins as guild_plugins_service
from app.services.tenant import plugin_config as plugin_config_service
from app.services.tenant import plugin_connection_flows as flows
from app.services.tenant.plugin_channels import owns_install
from app.services.tenant.plugin_config import PluginConfigError, without_tokens
from app.services.tenant.plugin_revocation import queue_install_revocations

logger = logging.getLogger(__name__)

__all__ = [
    "Lender",
    "LenderState",
    "borrowed",
    "connect",
    "lender",
    "token",
]


class LenderState(StrEnum):
    """Where a borrowed connection's lender stands, as the settings read it."""

    #: Not installed in the community, switched off, or not live here.
    not_installed = "not_installed"
    #: Installed, but its pinned version does not lend that connection, or
    #: it is another publisher's.
    not_lent = "not_lent"
    #: The community has not let the borrower call it.
    not_allowed = "not_allowed"
    #: Its connection is not made.
    not_connected = "not_connected"
    #: Ready to lend.
    ready = "ready"
    #: Ready, but its connection now holds other values than the borrowed
    #: one was connected with.
    changed = "changed"


@dataclass(frozen=True)
class Lender:
    """The plug-in a borrowed connection names, as it stands in the community."""

    public_id: str
    connection_id: str
    state: LenderState
    #: Its install in the community, when it has one.
    install: GuildPlugin | None = None
    registration: RegistrationSnapshot | None = None

    @property
    def usable(self) -> bool:
        return self.state in (LenderState.ready, LenderState.changed)


def borrowed(connection: Mapping[str, Any] | None) -> dict[str, str] | None:
    """The ``{plugin, connection}`` a connection borrows, or None."""
    borrow = (connection or {}).get("borrow")
    if not isinstance(borrow, dict):
        return None
    plugin, lent = borrow.get("plugin"), borrow.get("connection")
    if not isinstance(plugin, str) or not isinstance(lent, str):
        return None
    return {"plugin": plugin, "connection": lent}


def _identity(stored: Mapping[str, Any]) -> str:
    """Which grant a lent connection's stored plain map holds, without keeping
    its values twice: a digest of its values and its grant."""
    encoded = json.dumps(
        [without_tokens(stored), stored.get(plugin_config_service.GRANT)],
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _issuable(plugin: GuildPlugin, scope: str) -> bool:
    """Whether the install may use ``scope``: granted by the seat and still
    asked for by its pinned version, as token issuance reads it."""
    return scope in (plugin.granted_scopes or []) and scope in (
        guild_plugins_service.requested_scopes(plugin.definition)
    )


async def lender(
    session: AsyncSession, plugin: GuildPlugin, connection: Mapping[str, Any]
) -> Lender:
    """Where the plug-in ``connection`` borrows from stands in the install's
    community. ``session`` is routed to that community."""
    borrow = borrowed(connection)
    assert borrow is not None, "lender() is asked about a borrowed connection"
    public_id, lent_id = borrow["plugin"], borrow["connection"]
    own = await registration_lookup.registration_for_definition(
        plugin.definition, listing_uid=plugin.listing_uid
    )
    registration = (await registration_lookup.load_registrations()).get(public_id)
    install = None
    if registration is not None and registration.listing_uid:
        install = (
            await session.exec(
                select(GuildPlugin).where(
                    GuildPlugin.listing_uid == registration.listing_uid
                )
            )
        ).first()
    if (
        registration is None
        or install is None
        or install.id == plugin.id
        or not install.enabled
        or not owns_install(install, registration)
        or not registration.live_in(routed_guild_id(session))
    ):
        return Lender(public_id, lent_id, LenderState.not_installed)
    lent = plugin_config_service.connection_by_id(install.definition, lent_id)
    if (
        lent is None
        or lent.get("scope") != "static"
        or lent.get("lend") is not True
        or own is None
        or publisher_of(own.public_id) != publisher_of(public_id)
    ):
        return Lender(public_id, lent_id, LenderState.not_lent, install, registration)
    if not _issuable(plugin, plugin_scope(public_id)):
        return Lender(
            public_id, lent_id, LenderState.not_allowed, install, registration
        )
    platform = await plugin_config_service.platform_held(install)
    config, secrets = plugin_config_service.static_maps(install, lent_id, platform)
    if not plugin_config_service.is_satisfied(lent, config, secrets):
        return Lender(
            public_id, lent_id, LenderState.not_connected, install, registration
        )
    held = ((plugin.config or {}).get(str(connection.get("id"))) or {}).get(
        plugin_config_service.LENT
    )
    state = (
        LenderState.changed
        if held is not None and held != _identity(config)
        else LenderState.ready
    )
    return Lender(public_id, lent_id, state, install, registration)


async def _lent(
    session: AsyncSession, found: Lender
) -> tuple[flows.TokenSet, dict[str, Any]]:
    """The lent connection's token, and its stored plain map as it stood when
    the token was read. Ends the session's transaction."""
    assert found.install is not None and found.registration is not None
    return await flows.community_token_held(
        session,
        plugin=found.install,
        public_id=found.registration.public_id,
        connection_id=found.connection_id,
        guild_id=routed_guild_id(session),
    )


async def token(
    session: AsyncSession, plugin: GuildPlugin, connection_id: str
) -> flows.TokenSet:
    """The lent connection's token, for the borrowed connection
    ``connection_id`` of ``plugin``, while the lender still holds what the
    borrowed connection was connected with. Raises
    :class:`~app.services.tenant.plugin_connection_flows.ConnectionFlowError`."""
    connection = plugin_config_service.connection_by_id(
        plugin.definition, connection_id
    )
    if connection is None or borrowed(connection) is None:
        raise flows.ConnectionFlowError(PluginChannelMessages.CONNECTION_NOT_FOUND, 404)
    held = ((plugin.config or {}).get(connection_id) or {}).get(
        plugin_config_service.LENT
    )
    found = await lender(session, plugin, connection)
    if held is None or found.state != LenderState.ready:
        raise flows.ConnectionFlowError(PluginChannelMessages.CONNECTION_NOT_LENT, 409)
    tokens, stored = await _lent(session, found)
    # The lender may have been connected again since it was read above, or
    # while its token was renewed: the token answers only for what was checked.
    if _identity(stored) != held:
        raise flows.ConnectionFlowError(PluginChannelMessages.CONNECTION_NOT_LENT, 409)
    return tokens


async def connect(
    session: AsyncSession,
    plugin: GuildPlugin,
    connection_id: str,
    *,
    actor_user_id: int,
) -> None:
    """Connect the borrowed connection ``connection_id``, on the seat's
    ``session``: the plug-in's ``after_connect`` is sent the lent connection's
    non-secret values and its access token, with no transaction open, and
    what it answers is stored with the digest of those values. Whatever the
    connection held before is revoked. Raises
    :class:`~app.services.tenant.plugin_config.PluginConfigError` for anything
    not stored."""
    declared = plugin_config_service.connection_by_id(plugin.definition, connection_id)
    assert declared is not None and borrowed(declared) is not None
    # Read before the lent token is asked for, which ends the transaction.
    connection = dict(declared)
    install_id = int(plugin.id or 0)
    guild_id = routed_guild_id(session)
    registration = await registration_lookup.registration_for_definition(
        plugin.definition, listing_uid=plugin.listing_uid
    )
    if registration is None or not registration.live_in(guild_id):
        raise PluginConfigError(
            GuildPluginMessages.CONNECTION_NOT_CHECKED, status_code=502
        )
    found = await lender(session, plugin, connection)
    if not found.usable:
        raise PluginConfigError(
            GuildPluginMessages.CONNECTION_NOT_LENT, status_code=409
        )
    try:
        # The values and the token the plug-in checks are one stored state's.
        tokens, stored = await _lent(session, found)
    except flows.ConnectionFlowError as exc:
        raise PluginConfigError(
            GuildPluginMessages.CONNECTION_NOT_LENT, status_code=409
        ) from exc
    # Nothing is held while the plug-in checks.
    await session.commit()
    try:
        answer = await flows.after_connect(
            public_id=registration.public_id,
            base_url=registration.base_url,
            guild_id=guild_id,
            install_id=install_id,
            connection_id=connection_id,
            actor="installation",
            access_token=tokens.access_token,
            params={},
            values=without_tokens(stored),
        )
        if answer.choices is not None:
            raise flows.HookError(
                "a borrowed connection's after_connect answered choices"
            )
    except flows.HookError as exc:
        logger.warning("borrowed connection: after_connect failed (%s)", exc)
        raise PluginConfigError(
            GuildPluginMessages.CONNECTION_NOT_CHECKED, status_code=502
        ) from exc
    if answer.refused:
        raise PluginConfigError(
            GuildPluginMessages.CONNECTION_REFUSED,
            status_code=422,
            params=(
                {"message": json.dumps(answer.message, ensure_ascii=False)}
                if answer.message
                else None
            ),
        )
    try:
        config, secrets = plugin_config_service.apply_connection_values(
            connection,
            flows._managed_only(connection, answer.values),
            current={},
            current_secrets={},
            allow_managed=True,
        )
    except PluginConfigError as exc:
        logger.warning(
            "borrowed connection: after_connect values refused (%s)", exc.code
        )
        raise PluginConfigError(
            GuildPluginMessages.CONNECTION_NOT_CHECKED, status_code=502
        ) from exc
    if answer.account_label:
        config[plugin_config_service.ACCOUNT_LABEL] = answer.account_label
    config[plugin_config_service.LENT] = _identity(stored)

    locked = await guild_plugins_service.lock_install(session, install_id)
    if (
        locked is None
        or plugin_config_service.connection_by_id(locked.definition, connection_id)
        != connection
    ):
        # Uninstalled, or moved to another version, while the plug-in checked.
        await session.rollback()
        raise PluginConfigError(
            GuildPluginMessages.CONNECTION_NOT_CHECKED, status_code=409
        )
    plugin = locked
    all_secrets = await guild_plugins_service.load_secrets(session, plugin)
    before = (dict(plugin.config or {}), dict(all_secrets))
    try:
        if (plugin.config or {}).get(connection_id) or all_secrets.get(connection_id):
            await queue_install_revocations(
                session,
                plugin,
                [connection_id],
                secrets=all_secrets,
                reason="replaced",
            )
        entries = flows._replace_entry(plugin.config, connection_id, config)
        stored_secrets = flows._replace_entry(all_secrets, connection_id, secrets)
        plugin.config = entries
        plugin_config_service.guild_connection_ref(plugin, connection_id)
        plugin.config_state = "ok"
        plugin.config_state_detail = None
        guild_plugins_service.touch(plugin)
        session.add(plugin)
        await guild_plugins_service.store_secrets(session, plugin, stored_secrets)
        await guild_plugins_service.record_config_change(
            session,
            plugin,
            before=before,
            after=(entries, stored_secrets),
            connection_ids=[connection_id],
            actor_user_id=actor_user_id,
        )
        await plugin_installs.record(guild_id, plugin)
        await session.commit()
    except Exception:
        await session.rollback()
        raise
