"""Tests for the version/changelog endpoints."""

from __future__ import annotations

from pathlib import Path

import httpx2
import pytest
from httpx2 import AsyncClient

from app.api.v1.platform_endpoints import version as version_endpoint
from app.schemas.base import MAX_PLAIN_TEXT_LENGTH


async def test_changelog_returns_typed_entries_verbatim(client: AsyncClient):
    """The changelog is served as ``{items: [{version, date, changes}]}`` —
    the typed shape Orval generates from ChangelogResponse. A single version's
    ``changes`` routinely exceeds the plain-text sanitizer's length cap; it is
    ``RawTextStr``, so the section is returned intact rather than rejected.

    Read a page at a time, the pages follow on from each other and together
    hold every release."""
    page_size = version_endpoint.MAX_CHANGELOG_PAGE_SIZE
    entries: list[dict] = []
    page = 1
    while True:
        resp = await client.get(
            "/api/v1/changelog", params={"page": page, "page_size": page_size}
        )
        assert resp.status_code == 200, resp.text
        entries += resp.json()["items"]
        if not resp.json()["has_next"]:
            break
        page += 1

    assert entries, "the repo CHANGELOG.md should yield released entries"
    for entry in entries:
        assert set(entry.keys()) == {"version", "date", "changes"}
    assert [entry["version"] for entry in entries] == [
        release.version for release in version_endpoint._releases()
    ]
    assert any(len(entry["changes"]) > MAX_PLAIN_TEXT_LENGTH for entry in entries)


async def test_changelog_answers_a_page_of_at_most_the_maximum(client: AsyncClient):
    most = version_endpoint.MAX_CHANGELOG_PAGE_SIZE

    within = await client.get("/api/v1/changelog", params={"page_size": most})
    over = await client.get("/api/v1/changelog", params={"page_size": most + 1})

    assert within.status_code == 200
    assert len(within.json()["items"]) <= most
    assert over.status_code == 422


async def test_changelog_is_read_once_for_every_caller(
    client: AsyncClient, monkeypatch
):
    version_endpoint._releases.cache_clear()
    reads = {"count": 0}
    read_text = Path.read_text

    def counted(self, *args, **kwargs):
        if self.name == "CHANGELOG.md":
            reads["count"] += 1
        return read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", counted)
    for params in (
        {"page_size": 5},
        {"page_size": 5, "page": 2},
        {"version": "0.6.0"},
    ):
        response = await client.get("/api/v1/changelog", params=params)
        assert response.json()["items"]

    assert reads["count"] == 1


@pytest.fixture
def latest(monkeypatch):
    """A fresh cache and a stand-in for GitHub that counts its calls."""
    monkeypatch.setattr(version_endpoint, "_latest", version_endpoint._LatestVersion())
    hub = {"calls": 0, "answer": "1.2.3"}

    async def fetch():
        hub["calls"] += 1
        if isinstance(hub["answer"], Exception):
            raise hub["answer"]
        return hub["answer"]

    monkeypatch.setattr(version_endpoint, "_fetch_latest_version", fetch)
    return hub


def _expire():
    version_endpoint._latest.expires_at = 0.0


async def test_latest_version_is_fetched_once_for_every_caller(
    client: AsyncClient, latest
):
    for _ in range(3):
        response = await client.get("/api/v1/version/latest")
        assert response.json() == {"version": "1.2.3"}
    assert latest["calls"] == 1


async def test_latest_version_keeps_the_last_answer_while_offline(
    client: AsyncClient, latest, caplog
):
    await client.get("/api/v1/version/latest")
    latest["answer"] = httpx2.ConnectError("no route to host")

    for _ in range(2):
        _expire()
        response = await client.get("/api/v1/version/latest")
        assert response.json() == {"version": "1.2.3"}

    assert latest["calls"] == 3
    offline = [r for r in caplog.records if "GitHub" in r.getMessage()]
    assert len(offline) == 1


async def test_latest_version_is_none_when_never_reached(client: AsyncClient, latest):
    latest["answer"] = httpx2.ConnectError("no route to host")
    response = await client.get("/api/v1/version/latest")
    assert response.json() == {"version": None}


async def test_latest_version_is_the_highest_published_release(monkeypatch):
    """Drafts, pre-releases and tags that are not a version are passed over,
    and a fix on an older line released last does not win."""
    releases = [
        {"tag_name": "v0.73.3", "draft": False, "prerelease": False},
        {"tag_name": "v0.75.0", "draft": True, "prerelease": False},
        {"tag_name": "v0.74.1-rc.1", "draft": False, "prerelease": True},
        {"tag_name": "v0.74.0", "draft": False, "prerelease": False},
        {"tag_name": "nightly", "draft": False, "prerelease": False},
        {"tag_name": "v0.9.0", "draft": False, "prerelease": False},
    ]

    def handler(request: httpx2.Request) -> httpx2.Response:
        assert str(request.url).startswith(version_endpoint._RELEASES_URL)
        return httpx2.Response(200, json=releases)

    real_client = httpx2.AsyncClient

    def client_with(**kwargs):
        return real_client(transport=httpx2.MockTransport(handler), **kwargs)

    monkeypatch.setattr(version_endpoint.httpx2, "AsyncClient", client_with)
    assert await version_endpoint._fetch_latest_version() == "0.74.0"
