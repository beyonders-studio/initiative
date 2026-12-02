"""Tests for the JWKS signing-key resolver.

Outbound fetches are stubbed with ``httpx2.MockTransport`` (injected via
``client_factory`` — no global patching, no real network), so key selection,
caching, the rate-limited refetch, and the https/size guards are all exercised
in isolation. The happy path composes with the id_token verifier to prove the
two halves fit.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta

import httpx2
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

from app.services.auth.oidc.id_token import verify_id_token
from app.services.auth.oidc.jwks import (
    DEFAULT_MAX_RESPONSE_BYTES,
    JwksResolutionError,
    JwksResolver,
)

JWKS_URI = "https://idp.example.com/jwks"
ISSUER = "https://idp.example.com"
AUDIENCE = "client-123"
NONCE = "nonce-abc"

# Two RSA keys, generated once; tests assign them kids as needed.
RSA1 = rsa.generate_private_key(public_exponent=65537, key_size=2048)
RSA2 = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _pem_private(priv) -> str:
    return priv.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()


def _jwk(priv, *, kid: str, extra: dict | None = None) -> dict:
    data = json.loads(RSAAlgorithm.to_jwk(priv.public_key()))
    data.update({"kid": kid, "alg": "RS256", "use": "sig"})
    if extra:
        data.update(extra)
    return data


def _jwks(*entries: dict) -> dict:
    return {"keys": list(entries)}


def _sign(priv, *, kid: str | None = None, **claim_overrides) -> str:
    now = datetime.now(UTC)
    claims = {
        "iss": ISSUER,
        "sub": "user-1",
        "aud": AUDIENCE,
        "exp": now + timedelta(minutes=5),
        "iat": now,
        "nonce": NONCE,
    }
    claims.update(claim_overrides)
    headers = {"kid": kid} if kid is not None else None
    return jwt.encode(claims, _pem_private(priv), algorithm="RS256", headers=headers)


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


def _json_response(payload: dict) -> httpx2.Response:
    return httpx2.Response(200, json=payload)


async def test_the_signing_key_is_resolved_by_kid_or_as_the_sole_key():
    """The resolved key is passed to verify_id_token."""
    endpoint = _Endpoint(
        _json_response(_jwks(_jwk(RSA1, kid="k1"), _jwk(RSA2, kid="k2")))
    )
    resolver = JwksResolver(client_factory=endpoint.factory())
    for priv, kid in ((RSA1, "k1"), (RSA2, "k2")):
        token = _sign(priv, kid=kid)
        key = await resolver.resolve_signing_key(token, jwks_uri=JWKS_URI)
        assert key.key_id == kid
        claims = verify_id_token(
            token, signing_key=key, issuer=ISSUER, audience=AUDIENCE, nonce=NONCE
        )
        assert claims["sub"] == "user-1"

    endpoint = _Endpoint(_json_response(_jwks(_jwk(RSA1, kid="k1"))))
    resolver = JwksResolver(client_factory=endpoint.factory())
    key = await resolver.resolve_signing_key(_sign(RSA1, kid=None), jwks_uri=JWKS_URI)
    assert key.key_id == "k1"


async def test_a_key_that_cannot_be_resolved_is_refused():
    one_key = _json_response(_jwks(_jwk(RSA1, kid="k1")))
    two_keys = _json_response(_jwks(_jwk(RSA1, kid="k1"), _jwk(RSA2, kid="k2")))
    padded = _json_response(_jwks(_jwk(RSA1, kid="k1", extra={"junk": "x" * 5000})))
    signed = _sign(RSA1, kid="k1")
    cases = [
        # A token with no kid and two keys in the set raises after one fetch.
        ("no kid, two keys", two_keys, _sign(RSA1, kid=None), JWKS_URI, 1, None),
        (
            "unknown kid",
            one_key,
            _sign(RSA1, kid="does-not-exist"),
            JWKS_URI,
            None,
            None,
        ),
        # jwks_uri must be https with a host; no request is made otherwise.
        *(
            (uri, one_key, signed, uri, 0, None)
            for uri in (
                "http://idp.example.com/jwks",
                "file:///etc/passwd",
                "data:application/json,{}",
                "ftp://idp.example.com/jwks",
                "https://",
            )
        ),
        # max_response_bytes raises its own message.
        ("over the byte cap", padded, signed, JWKS_URI, None, "byte cap"),
        (
            "server error",
            httpx2.Response(500, text="down"),
            signed,
            JWKS_URI,
            None,
            None,
        ),
        (
            "not json",
            httpx2.Response(200, text="not json"),
            signed,
            JWKS_URI,
            None,
            None,
        ),
        ("malformed token", one_key, "not-a-jwt", JWKS_URI, 0, None),
    ]
    for case, response, token, uri, calls, match in cases:
        endpoint = _Endpoint(response)
        resolver = JwksResolver(
            client_factory=endpoint.factory(),
            min_refetch_interval_seconds=0,
            max_response_bytes=256 if match else DEFAULT_MAX_RESPONSE_BYTES,
        )
        with pytest.raises(JwksResolutionError, match=match):
            await resolver.resolve_signing_key(token, jwks_uri=uri)
        if calls is not None:
            assert endpoint.calls == calls, case


async def test_the_key_set_is_cached_and_refetched_at_most_once_per_interval():
    endpoint = _Endpoint(_json_response(_jwks(_jwk(RSA1, kid="k1"))))
    resolver = JwksResolver(client_factory=endpoint.factory())
    token = _sign(RSA1, kid="k1")
    # Concurrent and repeated resolves within the TTL share one fetch.
    keys = await asyncio.gather(
        *(resolver.resolve_signing_key(token, jwks_uri=JWKS_URI) for _ in range(8))
    )
    assert all(k.key_id == "k1" for k in keys)
    await resolver.resolve_signing_key(token, jwks_uri=JWKS_URI)
    assert endpoint.calls == 1

    # A kid missing from the cached set refetches once.
    endpoint = _Endpoint(_json_response(_jwks(_jwk(RSA1, kid="k1"))))
    resolver = JwksResolver(
        client_factory=endpoint.factory(), min_refetch_interval_seconds=0
    )
    await resolver.resolve_signing_key(_sign(RSA1, kid="k1"), jwks_uri=JWKS_URI)
    assert endpoint.calls == 1
    endpoint.set_response(
        _json_response(_jwks(_jwk(RSA1, kid="k1"), _jwk(RSA2, kid="k2")))
    )
    key = await resolver.resolve_signing_key(_sign(RSA2, kid="k2"), jwks_uri=JWKS_URI)
    assert key.key_id == "k2"
    assert endpoint.calls == 2

    # min_refetch_interval_seconds limits refetches.
    endpoint = _Endpoint(_json_response(_jwks(_jwk(RSA1, kid="k1"))))
    resolver = JwksResolver(
        client_factory=endpoint.factory(), min_refetch_interval_seconds=3600
    )
    await resolver.resolve_signing_key(_sign(RSA1, kid="k1"), jwks_uri=JWKS_URI)
    with pytest.raises(JwksResolutionError):
        await resolver.resolve_signing_key(
            _sign(RSA2, kid="new-kid"), jwks_uri=JWKS_URI
        )
    assert endpoint.calls == 1
