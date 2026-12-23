"""The release each container plug-in's service runs, and what it is held to."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

import pytest
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.platform.plugin_service_registration import PluginServiceRegistration
from app.services.marketplace import (
    catalog,
    registration_lookup,
    registrations,
    running_versions,
)
from app.services.marketplace.plugin_keys import KeySetUnreadableError
from app.testing import create_marketplace_listing, create_plugin_service_registration
from app.testing.tuf_repository import service_plugin_definition

UID = "TEST0000000779"
PUBLIC_ID = "tests.tracker"
DOCUMENT_URL = "https://app.example.test/.well-known/initiative-plugin.json"


@pytest.fixture(autouse=True)
def registry(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    """The registry's refresh, which finds nothing new unless a test says so."""
    refresh = AsyncMock()
    monkeypatch.setattr(running_versions, "process_registry_refresh", refresh)
    return refresh


async def _listing(session: AsyncSession, *versions: str) -> Any:
    """The tracker's listing, publishing each of ``versions`` in turn."""
    listing = None
    for version in versions:
        listing = await create_marketplace_listing(
            session,
            uid=UID,
            public_id=PUBLIC_ID,
            kind="plugin",
            version=version,
            definition=service_plugin_definition(PUBLIC_ID),
        )
    return listing


def _serving(monkeypatch: pytest.MonkeyPatch, answer: Any) -> None:
    """The tracker's service answers its document with ``answer``, or fails
    with it when it is an exception."""

    async def read(url: str, **_: Any) -> Any:
        assert url == DOCUMENT_URL
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(running_versions, "read_key_set", read)


async def _row(session: AsyncSession) -> PluginServiceRegistration:
    session.expire_all()
    return (
        await session.exec(
            select(PluginServiceRegistration).where(
                PluginServiceRegistration.public_id == PUBLIC_ID
            )
        )
    ).one()


async def _running(session: AsyncSession) -> tuple[str | None, int | None]:
    row = await _row(session)
    return row.running_version, row.running_version_id


async def _live() -> bool:
    return (await registration_lookup.load_registrations(force=True))[PUBLIC_ID].live


async def test_a_service_is_held_to_the_release_it_runs(session, monkeypatch):
    await _listing(session, "1.0.0")
    # 1.1.0 asks the operator for a vendor value 1.0.0 does not.
    await create_marketplace_listing(
        session,
        uid=UID,
        public_id=PUBLIC_ID,
        kind="plugin",
        version="1.1.0",
        definition={
            **service_plugin_definition(PUBLIC_ID),
            "vendor": {
                "label": {"en": "Tracker client"},
                "fields": [
                    {
                        "key": "client_id",
                        "type": "string",
                        "required": True,
                        "label": {"en": "Client id"},
                    }
                ],
            },
        },
    )
    await create_plugin_service_registration(
        session, public_id=PUBLIC_ID, listing_uid=UID, running_version_id=None
    )
    # Until it says which release it is, nothing flows through it.
    assert not await _live()

    _serving(monkeypatch, {"public_id": PUBLIC_ID, "version": "1.0.0"})
    await running_versions.read_running_versions()

    version, version_id = await _running(session)
    assert version == "1.0.0" and version_id is not None
    assert await _live()
    # Its listing has published 1.1.0, which the service does not run yet: an
    # install takes the release that runs.
    listing = await catalog.get_listing_by_uid(session, UID)
    installable = await catalog.resolve_installable_version(session, listing)
    assert installable is not None and installable.version == "1.0.0"

    stamped = (await _row(session)).updated_at
    _serving(monkeypatch, {"public_id": PUBLIC_ID, "version": "1.1.0"})
    await running_versions.read_running_versions()

    row = await _row(session)
    # Rolled out, it is held to what 1.1.0 asks of the operator...
    assert row.vendor_required == ["client_id"]
    assert not await _live()
    # ...and the catalog watch arms its installs' updates from the change.
    assert row.updated_at > stamped


async def test_a_release_the_registry_does_not_have_runs_nothing(
    session, monkeypatch, registry
):
    await _listing(session, "1.0.0")
    await create_plugin_service_registration(
        session, public_id=PUBLIC_ID, listing_uid=UID
    )
    assert await _live()

    registry.side_effect = RuntimeError("the registry is broken")
    _serving(monkeypatch, {"public_id": PUBLIC_ID, "version": "2.0.0"})
    await running_versions.read_running_versions()
    await running_versions.read_running_versions()

    assert await _running(session) == ("2.0.0", None)
    assert not await _live()
    # It is looked for once, not on every pass.
    registry.assert_awaited_once()


async def test_a_service_ahead_of_the_registry_stays_live(
    session, monkeypatch, registry
):
    await _listing(session, "1.0.0")
    await create_plugin_service_registration(
        session, public_id=PUBLIC_ID, listing_uid=UID
    )

    async def publishes() -> None:
        # Still on the release it had while the registry is read.
        assert await _live()
        await _listing(session, "2.0.0")

    registry.side_effect = publishes
    _serving(monkeypatch, {"public_id": PUBLIC_ID, "version": "2.0.0"})
    await running_versions.read_running_versions()

    version, version_id = await _running(session)
    assert version == "2.0.0" and version_id is not None
    assert await _live()


@pytest.mark.parametrize(
    "document",
    [
        {"public_id": "tests.other", "version": "1.0.0"},
        {"public_id": PUBLIC_ID},
        {"public_id": PUBLIC_ID, "version": " "},
        ["not", "a", "document"],
    ],
    ids=["another plug-in", "no release", "a blank release", "not a document"],
)
async def test_a_service_naming_no_release_of_its_own_runs_nothing(
    session, monkeypatch, document
):
    await _listing(session, "1.0.0")
    await create_plugin_service_registration(
        session, public_id=PUBLIC_ID, listing_uid=UID
    )

    _serving(monkeypatch, document)
    await running_versions.read_running_versions()

    assert await _running(session) == (None, None)
    assert not await _live()


async def test_a_service_that_cannot_be_read_keeps_its_release(session, monkeypatch):
    # A restart is not a release.
    await _listing(session, "1.0.0")
    await create_plugin_service_registration(
        session, public_id=PUBLIC_ID, listing_uid=UID
    )

    _serving(monkeypatch, KeySetUnreadableError("answered 503"))
    await running_versions.read_running_versions()

    version, version_id = await _running(session)
    assert version == "1.0.0" and version_id is not None
    assert await _live()


def test_a_service_moved_to_another_address_says_its_release_again():
    row = PluginServiceRegistration(
        public_id=PUBLIC_ID,
        publisher_id=1,
        base_url="https://app.example.test",
        running_version="1.0.0",
        running_version_id=7,
    )
    registrations._write_placement(
        row,
        base_url="https://elsewhere.example.test",
        page_origin=None,
        allowed_origins=None,
        jwks=None,
        jwks_uri=None,
    )
    assert (row.running_version, row.running_version_id) == (None, None)
