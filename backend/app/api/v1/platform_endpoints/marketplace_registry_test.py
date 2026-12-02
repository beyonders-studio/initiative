"""The operator's registry routes: the switch, the status, refresh, and the
offline bundle.

Deployment configuration, so every route is ``config.manage``. The repository
is built in memory with keys made for the test and served through a stand-in
fetcher; the bundle route reads the same repository as a tar.
"""

from __future__ import annotations

import pytest

from app.core.config import settings
from app.core.messages import MarketplaceRegistryMessages as Codes
from app.services.marketplace import tuf_registry
from app.testing.tuf_repository import BASE_URL, TufRepository

STATUS_URL = "/api/v1/marketplace/registry/status"
SETTINGS_URL = "/api/v1/marketplace/registry/settings"
REFRESH_URL = "/api/v1/marketplace/registry/refresh"
BUNDLE_URL = "/api/v1/marketplace/registry/bundle"

UID = "ACME0000000009"


@pytest.fixture
def repo(monkeypatch, tmp_path) -> TufRepository:
    repository = TufRepository()
    repository.add_publisher("acme", name="Acme")
    repository.add_listing("acme", UID, slug="board", kind="dashboard")
    repository.publish()
    root = tmp_path / "root.json"
    root.write_bytes(repository.root_bytes())
    monkeypatch.setattr(tuf_registry, "BUILTIN_ROOT_PATH", root)
    monkeypatch.setattr(settings, "MARKETPLACE_REGISTRY_ROOT", None)
    monkeypatch.setattr(settings, "MARKETPLACE_REGISTRY_URL", BASE_URL)
    monkeypatch.setattr(
        tuf_registry, "SafeHttpFetcher", lambda _loop: repository.fetcher()
    )
    return repository


async def test_refresh_applies_the_status_follows_and_the_switch_stops_it(
    client, acting_user, repo
):
    """Deployment configuration, so a tier below ``config.manage`` reaches none
    of it. A refresh applies the repository and the status reads it back;
    switched off, a refresh is refused."""
    lower = await acting_user("operator")
    for method, url in (
        ("get", STATUS_URL),
        ("post", REFRESH_URL),
        ("put", SETTINGS_URL),
    ):
        kwargs = {"json": {"enabled": False}} if method == "put" else {}
        refused = await getattr(client, method)(url, headers=lower.headers, **kwargs)
        assert refused.status_code == 403, url
    actor = await acting_user("owner")

    before = await client.get(STATUS_URL, headers=actor.headers)
    response = await client.post(REFRESH_URL, headers=actor.headers)

    assert before.status_code == 200, before.text
    body = before.json()
    assert body["enabled"] is True
    assert body["configured"] is True
    assert body["custom_root"] is False
    assert body["registry_url"] == BASE_URL
    assert body["last_success_at"] is None
    assert response.status_code == 200, response.text
    assert response.json()["upserted"] == 1
    status = (await client.get(STATUS_URL, headers=actor.headers)).json()
    assert status["root_version"] == 1
    assert status["listing_count"] == 1
    assert status["last_error"] is None
    assert status["skipped"] == []
    assert status["last_success_at"] is not None

    switched = await client.put(
        SETTINGS_URL, json={"enabled": False}, headers=actor.headers
    )
    refreshed = await client.post(REFRESH_URL, headers=actor.headers)

    assert switched.status_code == 200, switched.text
    assert switched.json() == {"enabled": False}
    assert refreshed.status_code == 409
    assert refreshed.json()["detail"] == Codes.DISABLED
    status = (await client.get(STATUS_URL, headers=actor.headers)).json()
    assert status["enabled"] is False


async def test_a_bundle_upload_applies_only_a_bundle_that_verifies(
    client, acting_user, repo
):
    """A file that is not an archive is a 400, a bundle whose metadata does
    not verify is refused, and the repository's own bundle applies."""
    actor = await acting_user("owner")

    async def upload(content: bytes):
        return await client.post(
            BUNDLE_URL,
            files={"file": ("registry.tgz", content, "application/gzip")},
            headers=actor.headers,
        )

    not_a_bundle = await upload(b"not an archive")
    assert not_a_bundle.status_code == 400
    assert not_a_bundle.json()["detail"] == Codes.BUNDLE_INVALID

    path = "metadata/1.targets.json"
    signed = repo.files[path]
    repo.files[path] = signed.replace(b'"acme"', b'"acmf"', 1)
    tampered = await upload(repo.bundle())
    assert tampered.status_code == 422
    assert tampered.json()["detail"] == Codes.METADATA_REJECTED

    repo.files[path] = signed
    applied = await upload(repo.bundle())
    assert applied.status_code == 200, applied.text
    assert applied.json()["upserted"] == 1
