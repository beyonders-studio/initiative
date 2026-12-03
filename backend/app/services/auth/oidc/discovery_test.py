"""Tests for OIDC provider discovery.

Outbound fetches are stubbed with ``httpx2.MockTransport`` (injected via
``client_factory`` — no network), so metadata parsing, the issuer-match check,
the https guards, and caching are exercised in isolation.
"""

from __future__ import annotations

import asyncio

import httpx2
import pytest

from app.services.auth.oidc.discovery import (
    DiscoveryError,
    OidcDiscovery,
)

ISSUER = "https://idp.example.com"


def _doc(**overrides) -> dict:
    doc = {
        "issuer": ISSUER,
        "authorization_endpoint": f"{ISSUER}/authorize",
        "token_endpoint": f"{ISSUER}/token",
        "jwks_uri": f"{ISSUER}/jwks",
        "id_token_signing_alg_values_supported": ["RS256", "ES256"],
    }
    for key, value in overrides.items():
        if value is None:
            doc.pop(key, None)
        else:
            doc[key] = value
    return doc


class _Endpoint:
    """A MockTransport handler that counts calls and can change its response."""

    def __init__(self, response):
        self.calls = 0
        self._response = response

    def set_response(self, response) -> None:
        self._response = response

    def factory(self):
        def handler(request: httpx2.Request) -> httpx2.Response:
            self.calls += 1
            resp = self._response
            return resp(request) if callable(resp) else resp

        return lambda: httpx2.AsyncClient(transport=httpx2.MockTransport(handler))


def _json(payload) -> httpx2.Response:
    return httpx2.Response(200, json=payload)


async def test_fetches_and_parses_the_well_known_metadata():
    endpoint = _Endpoint(_json(_doc()))
    meta = await OidcDiscovery(client_factory=endpoint.factory()).fetch(ISSUER)
    assert meta.issuer == ISSUER
    assert meta.authorization_endpoint == f"{ISSUER}/authorize"
    assert meta.token_endpoint == f"{ISSUER}/token"
    assert meta.jwks_uri == f"{ISSUER}/jwks"
    assert meta.id_token_signing_alg_values_supported == ("RS256", "ES256")

    # The well-known path is appended once.
    seen = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(str(request.url))
        return _json(_doc())

    # A fresh discovery each time: one would serve the second from its cache.
    for issuer in (f"{ISSUER}/", f"{ISSUER}/.well-known/openid-configuration"):
        await OidcDiscovery(
            client_factory=lambda: httpx2.AsyncClient(
                transport=httpx2.MockTransport(handler)
            )
        ).fetch(issuer)
    assert seen == [f"{ISSUER}/.well-known/openid-configuration"] * 2

    endpoint = _Endpoint(_json(_doc(id_token_signing_alg_values_supported=None)))
    meta = await OidcDiscovery(client_factory=endpoint.factory()).fetch(ISSUER)
    assert meta.id_token_signing_alg_values_supported is None

    # The issuer is matched without its trailing slash and stored as sent.
    endpoint = _Endpoint(_json(_doc(issuer=f"{ISSUER}/")))
    meta = await OidcDiscovery(client_factory=endpoint.factory()).fetch(ISSUER)
    assert meta.issuer == f"{ISSUER}/"


async def test_metadata_that_does_not_hold_is_refused():
    cases = [
        ("another issuer", _json(_doc(issuer="https://evil.example.com")), None),
        *(
            (f"no {field}", _json(_doc(**{field: None})), None)
            for field in ("authorization_endpoint", "token_endpoint", "jwks_uri")
        ),
        *(
            (
                f"http {field}",
                _json(_doc(**{field: "http://idp.example.com/x"})),
                None,
            )
            for field in ("authorization_endpoint", "token_endpoint", "jwks_uri")
        ),
        ("not an object", _json(["not", "an", "object"]), None),
        ("server error", httpx2.Response(500, text="down"), None),
        # max_response_bytes applies to the fetch and raises its own message.
        ("over the byte cap", _json(_doc(padding="x" * 5000)), "byte cap"),
    ]
    for case, response, match in cases:
        endpoint = _Endpoint(response)
        discovery = OidcDiscovery(
            client_factory=endpoint.factory(),
            **({"max_response_bytes": 256} if match else {}),
        )
        with pytest.raises(DiscoveryError, match=match):
            await discovery.fetch(ISSUER)
        assert endpoint.calls == 1, case

    # An http issuer raises DiscoveryError with no request made.
    endpoint = _Endpoint(_json(_doc()))
    with pytest.raises(DiscoveryError):
        await OidcDiscovery(client_factory=endpoint.factory()).fetch(
            "http://idp.example.com"
        )
    assert endpoint.calls == 0


async def test_metadata_is_cached_within_its_ttl():
    endpoint = _Endpoint(_json(_doc()))
    discovery = OidcDiscovery(client_factory=endpoint.factory())

    results = await asyncio.gather(*(discovery.fetch(ISSUER) for _ in range(8)))
    assert all(m.token_endpoint == f"{ISSUER}/token" for m in results)
    await discovery.fetch(ISSUER)
    assert endpoint.calls == 1
