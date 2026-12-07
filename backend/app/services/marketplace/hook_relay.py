"""Telling the relay which vendor routes this deployment holds.

A vendor that lists one official app for every Initiative BeyondersStudio
runs, such as Shopify's, sends that app's webhooks to one address: the relay's
(``push_relay.PUSH_RELAY_URL``). The relay forwards each delivery only to the
deployments holding its route, the value the plug-in's ``webhooks.route``
names (a Shopify store's domain), so each deployment tells it which routes it
holds: those in the install index (``plugin_installs.routes_held``), for the
listings the relay says it relays.

Only a deployment at :data:`RELAY_DOMAIN` or one of its subdomains takes part:
those are the deployments BeyondersStudio runs. Any other, self-hosted ones
included, never starts the loop and sends the relay nothing. The relay checks
the address itself too, by reading this deployment's relay id from its public
push settings before it forwards anything here.

Each pass reads the routes from the index and sends the relay only what
changed since the last; the relay's own list is read again at start, after a
pass the relay failed or refused part of, and every :data:`REREAD_SECONDS`, so
a change lost on the way is made good.
"""

from __future__ import annotations

import logging
import time
from typing import Any
from urllib.parse import quote, urlsplit

import httpx2

from app.core.config import settings
from app.services.background_tasks import Loop
from app.services.marketplace import plugin_installs
from app.services.platform import push_relay

logger = logging.getLogger(__name__)

#: The domain of the deployments BeyondersStudio runs.
RELAY_DOMAIN = "initiativetasks.com"

#: How often the routes are compared with what the relay was last told.
SYNC_SECONDS = 60.0

#: How often the relay's own list is read again in place of what this process
#: last told it.
REREAD_SECONDS = 3600.0

#: The most routes one pass adds or removes; the next pass carries on.
CHANGES_PER_PASS = 500

#: What the relay holds for this deployment, by listing, as last read or told
#: under ``_server_id``; None until it has been read.
_held: dict[str, set[str]] | None = None
_server_id: str | None = None
_read_at = 0.0


def address() -> str | None:
    """This deployment's address when it is one BeyondersStudio runs: its
    origin, where the relay forwards to. None for any other."""
    parts = urlsplit(settings.APP_URL.strip())
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or parts.port is not None:
        return None
    if host != RELAY_DOMAIN and not host.endswith(f".{RELAY_DOMAIN}"):
        return None
    return f"https://{host}"


async def sync() -> None:
    """Bring the relay's list of this deployment's routes up to date."""
    global _held, _server_id, _read_at
    url = address()
    if url is None:
        return
    async with httpx2.AsyncClient(timeout=10.0) as client:
        held = await push_relay.credentials(client)
        if held is None:
            return
        relay = _Relay(client, *held)
        try:
            if (
                _held is None
                # Registered again, as push does after a refused key: a new
                # server at the relay, holding nothing yet.
                or _server_id != relay.server_id
                or time.monotonic() - _read_at > REREAD_SECONDS
            ):
                _held = await relay.read(url)
                if _held is None:
                    logger.warning("hook relay: the relay's routes could not be read")
                    return
                _server_id, _read_at = relay.server_id, time.monotonic()
            wanted = await plugin_installs.routes_held(list(_held))
            # Removals first, so a relay that is full has room for what follows.
            changes = [
                (listing_uid, route, False)
                for listing_uid, routes in _held.items()
                for route in sorted(routes - wanted[listing_uid])
            ] + [
                (listing_uid, route, True)
                for listing_uid, routes in _held.items()
                for route in sorted(wanted[listing_uid] - routes)
            ]
            refused = 0
            for listing_uid, route, holds in changes[:CHANGES_PER_PASS]:
                loop.beat()
                if not await relay.tell(listing_uid, route, holds):
                    refused += 1
                elif holds:
                    _held[listing_uid].add(route)
                else:
                    _held[listing_uid].discard(route)
        except _Unreachable as exc:
            logger.warning("hook relay: %s", exc)
            reset()
            return
        if refused:
            logger.warning("hook relay: the relay refused %s route changes", refused)
            reset()


def reset() -> None:
    """Forget what the relay holds, so the next pass reads it again."""
    global _held, _server_id, _read_at
    _held, _server_id, _read_at = None, None, 0.0


loop = Loop("hook-relay", interval=SYNC_SECONDS)


class _Unreachable(Exception):
    """The relay could not be reached, failed, or no longer knows this key."""


class _Relay:
    """The relay's routes calls, under this deployment's relay key."""

    def __init__(self, client: httpx2.AsyncClient, server_id: str, key: str) -> None:
        self.client = client
        self.server_id = server_id
        self.headers = {"Authorization": push_relay.authorization(server_id, key)}

    async def read(self, url: str) -> dict[str, set[str]] | None:
        """The routes the relay holds for this deployment, by the listings it
        relays, once it holds this deployment's address. None when it would
        not say or would not take the address."""
        hooks = await self._read("/v1/hooks")
        if not isinstance(hooks, dict) or not isinstance(hooks.get("listings"), list):
            return None
        if (
            hooks.get("url") != url
            and not (
                await self._call("PUT", "/v1/hooks/url", json={"url": url})
            ).is_success
        ):
            return None
        held: dict[str, set[str]] = {}
        for listing_uid in hooks["listings"]:
            if not isinstance(listing_uid, str):
                continue
            routes = await self._read(f"/v1/hooks/{quote(listing_uid, safe='')}/routes")
            if not isinstance(routes, dict) or not isinstance(
                routes.get("routes"), list
            ):
                return None
            held[listing_uid] = {
                route for route in routes["routes"] if isinstance(route, str)
            }
        return held

    async def tell(self, listing_uid: str, route: str, holds: bool) -> bool:
        """Tell the relay this deployment holds ``route``, or no longer does.
        False when the relay refused it."""
        path = f"/v1/hooks/{quote(listing_uid, safe='')}/routes/{quote(route, safe='')}"
        return (await self._call("PUT" if holds else "DELETE", path)).is_success

    async def _read(self, path: str) -> Any:
        """The relay's JSON answer to a GET, or None when it refused."""
        response = await self._call("GET", path)
        if not response.is_success:
            return None
        try:
            return response.json()
        except ValueError:
            return None

    async def _call(self, method: str, path: str, **kwargs: Any) -> httpx2.Response:
        try:
            response = await self.client.request(
                method,
                f"{push_relay.PUSH_RELAY_URL}{path}",
                headers=self.headers,
                **kwargs,
            )
        except httpx2.HTTPError as exc:
            raise _Unreachable(
                f"the relay could not be reached ({type(exc).__name__})"
            ) from exc
        if response.status_code == 401:
            # The relay no longer knows this key; the next pass registers again.
            await push_relay.forget(self.server_id)
            raise _Unreachable("the relay no longer knows this server")
        if response.status_code >= 500:
            raise _Unreachable(f"the relay answered {response.status_code}")
        return response
