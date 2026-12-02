"""The app's window onto the hosted deployment's legal documents.

Unauthenticated, because the signup form links to them. The invariants are
about what each deployment shape answers, not about access control: a
self-hoster must find nothing here at all.
"""

from __future__ import annotations

import pytest
from httpx2 import AsyncClient

from app.core.config import settings
from app.core.messages import LegalMessages
from app.services.platform import legal as legal_service

PORTAL = "https://billing.example.com"


@pytest.fixture(autouse=True)
def _clear_cache():
    legal_service.reset_index_cache()
    yield
    legal_service.reset_index_cache()


@pytest.fixture
def hosted(monkeypatch):
    monkeypatch.setattr(settings, "BILLING_URL", PORTAL)


async def test_the_index_names_what_the_portal_publishes(
    client: AsyncClient, monkeypatch
):
    """A self-hosted deployment publishes no terms at all. A hosted index
    names the documents and which are required, as the portal says, adding
    none of its own; a deployment may publish none; and an unreachable portal
    says so rather than inventing terms."""
    monkeypatch.setattr(settings, "BILLING_URL", None)
    index = await client.get("/api/v1/legal")
    document = await client.get("/api/v1/legal/terms")
    assert index.status_code == 404
    assert index.json()["detail"] == LegalMessages.NOT_CONFIGURED
    assert document.status_code == 404

    monkeypatch.setattr(settings, "BILLING_URL", PORTAL)
    monkeypatch.setattr(
        legal_service,
        "get_index",
        _index(
            [
                legal_service.LegalDocument(
                    slug="terms",
                    title="Terms of Service",
                    version="2.1",
                    effective_date="2026-09-01",
                    sha256="a" * 64,
                    required=True,
                ),
                legal_service.LegalDocument(
                    slug="sla",
                    title="Service Level Agreement",
                    version="1.0",
                    effective_date=None,
                    sha256=None,
                    url="https://legal.customer.example/sla.pdf",
                ),
            ]
        ),
    )
    response = await client.get("/api/v1/legal")
    assert response.status_code == 200
    body = response.json()
    assert [d["slug"] for d in body["documents"]] == ["terms", "sla"]
    assert body["documents"][0]["version"] == "2.1"
    assert body["documents"][1]["url"] == "https://legal.customer.example/sla.pdf"
    assert body["required"] == ["terms"]

    monkeypatch.setattr(legal_service, "get_index", _index([]))
    response = await client.get("/api/v1/legal")
    assert response.status_code == 200
    assert response.json() == {"documents": [], "required": []}

    async def _down(**kwargs):
        raise legal_service.LegalPortalUnavailable("down")

    monkeypatch.setattr(legal_service, "get_index", _down)
    response = await client.get("/api/v1/legal")
    assert response.status_code == 503
    assert response.json()["detail"] == LegalMessages.PORTAL_UNAVAILABLE


async def test_a_document_is_served_as_markdown_with_the_portal_etag(
    client: AsyncClient, hosted, monkeypatch
):
    """Revalidated rather than held: a corrected policy has to reach a reader
    who already has a copy, on their next look. A document the portal does
    not have is 404."""

    async def _document(slug, *, if_none_match=None):
        if slug != "terms":
            raise KeyError(slug)
        return legal_service.FetchedDocument(
            content=b"# Terms of Service\n",
            media_type="text/markdown; charset=utf-8",
            etag='"abc"',
        )

    monkeypatch.setattr(legal_service, "get_document", _document)

    response = await client.get("/api/v1/legal/terms")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/markdown")
    assert response.headers["etag"] == '"abc"'
    assert "no-cache" in response.headers["cache-control"]
    assert "max-age" not in response.headers["cache-control"]
    assert response.text == "# Terms of Service\n"

    response = await client.get("/api/v1/legal/teleportation")
    assert response.status_code == 404
    assert response.json()["detail"] == LegalMessages.DOCUMENT_NOT_FOUND


def _index(documents):
    async def _get(**kwargs):
        return tuple(documents)

    return _get
