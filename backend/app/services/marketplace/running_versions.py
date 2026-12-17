"""The release each container plug-in's service runs.

A listing may publish a release before the plug-in's service runs it: a
rollout holds it back, or the operator has not updated the container yet. The
service says which release it is, as ``version`` in the document it serves at
:data:`MANIFEST_PATH` on its ``base_url``. Every
:data:`RUNNING_VERSION_SECONDS`, and as each process starts, the document is
read from every placed container, and the registration keeps what it said
(``running_version``) and that release among its listing's versions
(``running_version_id``), while this deployment holds it and can run it.

That version is all the service is held to: the registration is live only
while it is set (``registration_live_sql``), a community is shown, asked about
and pinned to it (:func:`~app.services.marketplace.catalog.served_versions`), and
the manifest read for the registration is its (``served_version_id``), never a
newer one its listing has published. A service that cannot be read keeps what
it said last, since a restart is not a release. One that answers for another
plug-in, or names no release, runs nothing this deployment holds.

A service may move ahead of this deployment's last read of the registry. One
that names a release it did not name before has the registry read there and
then, before anything is kept, so it stays live on the release it had until
the new one is here. What it said is kept either way, so a release the
registry does not have is looked for once.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.clock import utcnow
from app.db import session as db_session
from app.models.platform.marketplace import (
    MarketplaceListing,
    MarketplaceListingVersion,
)
from app.models.platform.plugin_service_registration import (
    PluginServiceRegistration,
    RegistrationKind,
)
from app.services.marketplace import catalog
from app.services.marketplace import vendor_values as vendor_values_service
from app.services.marketplace.plugin_keys import KeySetUnreadableError, read_key_set
from app.services.marketplace.registration_lookup import invalidate_registrations
from app.services.marketplace.tuf_registry import process_registry_refresh

__all__ = [
    "MANIFEST_PATH",
    "RUNNING_VERSION_SECONDS",
    "read_running_versions",
]

logger = logging.getLogger(__name__)

#: Where a plug-in serves its document, on its ``base_url``.
MANIFEST_PATH = "/.well-known/initiative-plugin.json"
#: How often every placed container is asked which release it is.
RUNNING_VERSION_SECONDS = 60
#: The most a document may carry: a manifest, which the catalog caps at 1 MiB,
#: and the few fields around it.
DOCUMENT_MAX_BYTES = 2 * 1024 * 1024
#: The longest release a listing version can be (``marketplace_listing_versions``).
_VERSION_MAX_LENGTH = 32


@dataclass(frozen=True)
class _Placed:
    public_id: str
    base_url: str
    listing_uid: str | None
    running_version: str | None


class _Unread:
    """The service could not be read: it keeps the release it said last."""


_UNREAD = _Unread()


async def _said(placed: _Placed) -> str | None | _Unread:
    """The release ``placed``'s service says it is."""
    url = placed.base_url.rstrip("/") + MANIFEST_PATH
    try:
        document = await read_key_set(url, max_bytes=DOCUMENT_MAX_BYTES)
    except KeySetUnreadableError as exc:
        logger.warning(
            "plug-in %s: its document is unreadable: %s", placed.public_id, exc
        )
        return _UNREAD
    if not isinstance(document, dict) or document.get("public_id") != placed.public_id:
        logger.warning(
            "plug-in %s: %s answers for another plug-in", placed.public_id, url
        )
        return None
    version = document.get("version")
    if (
        not isinstance(version, str)
        or not version.strip()
        or len(version) > _VERSION_MAX_LENGTH
    ):
        logger.warning("plug-in %s: its document names no release", placed.public_id)
        return None
    return version


async def _held(
    session: AsyncSession, listing_uid: str | None, version: str | None
) -> int | None:
    """``version`` among listing ``listing_uid``'s versions, while this
    deployment holds it whole, reviewed, and can run it."""
    if not listing_uid or version is None:
        return None
    row = (
        await session.exec(
            select(MarketplaceListingVersion)
            .join(
                MarketplaceListing,
                MarketplaceListing.id == MarketplaceListingVersion.listing_id,
            )
            .where(
                MarketplaceListing.uid == listing_uid,
                MarketplaceListingVersion.version == version,
            )
        )
    ).first()
    if (
        row is None
        or row.awaiting_review
        or not row.read_whole
        or not catalog.version_runs_here(row)
    ):
        return None
    return row.id


async def read_running_versions() -> None:
    """Ask every placed container which release it is, and keep what moved.

    Each row is written under its lock, and only while it is still at the
    address that was read, so an operator moving it meanwhile wins.
    """
    async with db_session.SystemSessionLocal() as session:
        placed = [
            _Placed(*row)
            for row in (
                await session.exec(
                    select(
                        PluginServiceRegistration.public_id,
                        PluginServiceRegistration.base_url,
                        PluginServiceRegistration.listing_uid,
                        PluginServiceRegistration.running_version,
                    ).where(
                        PluginServiceRegistration.kind == RegistrationKind.CONTAINER,
                        PluginServiceRegistration.base_url.is_not(None),  # type: ignore[union-attr]
                    )
                )
            ).all()
        ]
    if not placed:
        return
    said = await asyncio.gather(*(_said(each) for each in placed))
    if any(
        isinstance(version, str) and version != each.running_version
        for each, version in zip(placed, said, strict=True)
    ):
        try:
            await process_registry_refresh()
        except Exception:
            # What the services said is kept whether or not the registry reads.
            logger.exception("plug-in releases: the registry could not be read")

    moved = False
    async with db_session.SystemSessionLocal() as session:
        for each, version in zip(placed, said, strict=True):
            if isinstance(version, _Unread):
                continue
            held = await _held(session, each.listing_uid, version)
            row = (
                await session.exec(
                    select(PluginServiceRegistration)
                    .where(PluginServiceRegistration.public_id == each.public_id)
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            ).first()
            if (
                row is None
                or row.base_url != each.base_url
                or (row.running_version, row.running_version_id) == (version, held)
            ):
                continue
            logger.info(
                "plug-in %s runs %s%s",
                each.public_id,
                version or "no release",
                "" if held is not None else ", which this deployment does not run",
            )
            row.running_version, row.running_version_id = version, held
            # The catalog watch arms the updates of its installs from this.
            row.updated_at = utcnow()
            # What the operator must supply is the running release's to say.
            await vendor_values_service.sync_required(session, row)
            moved = True
        await session.commit()
    if moved:
        invalidate_registrations()
