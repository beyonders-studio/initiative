"""Tests for the OIDC id_token verifier.

For every way a token can be invalid or malformed, assert it is rejected.
Tokens are minted with locally-generated RSA/EC keys (no
network), so the verification logic is exercised in complete isolation.
"""

from __future__ import annotations

import base64
import hashlib
import hmac as stdlib_hmac
import json
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa

from app.services.auth.oidc.id_token import (
    IdTokenVerificationError,
    verify_id_token,
)

ISSUER = "https://idp.example.com"
AUDIENCE = "client-123"
NONCE = "nonce-abc"

# Sentinel: pass as an override value to DROP that claim entirely.
_DROP = object()


def _pem_private(key) -> str:
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()


def _pem_public(key) -> str:
    return key.public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode()


def _rsa_keypair() -> tuple[str, str]:
    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return _pem_private(priv), _pem_public(priv.public_key())


def _ec_keypair() -> tuple[str, str]:
    priv = ec.generate_private_key(ec.SECP256R1())
    return _pem_private(priv), _pem_public(priv.public_key())


# One keypair per family, generated once for the module.
RSA_PRIV, RSA_PUB = _rsa_keypair()
EC_PRIV, EC_PUB = _ec_keypair()


def _rsa_pyjwk() -> jwt.PyJWK:
    """A ``PyJWK`` for ``RSA_PUB`` — the key type the production ``PyJWKClient``
    path hands to the verifier, and the type CVE-2026-48523 (alg-allowlist bypass
    with a PyJWK key, fixed in PyJWT 2.13.0) concerned."""
    from jwt.algorithms import RSAAlgorithm

    pub_obj = serialization.load_pem_public_key(RSA_PUB.encode())
    data = json.loads(RSAAlgorithm.to_jwk(pub_obj))
    data["alg"] = "RS256"
    data.setdefault("use", "sig")
    return jwt.PyJWK.from_dict(data)


def _claims(**overrides) -> dict:
    now = datetime.now(UTC)
    base = {
        "iss": ISSUER,
        "sub": "user-1",
        "aud": AUDIENCE,
        "exp": now + timedelta(minutes=5),
        "iat": now,
        "nonce": NONCE,
    }
    for key, value in overrides.items():
        if value is _DROP:
            base.pop(key, None)
        else:
            base[key] = value
    return base


def _encode(claims: dict, *, priv: str = RSA_PRIV, alg: str = "RS256") -> str:
    return jwt.encode(claims, priv, algorithm=alg)


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _forge_hs256(claims: dict, secret: str) -> str:
    """Hand-roll an HS256 token with ``secret`` as the HMAC key.

    Done manually because PyJWT's ``encode`` refuses to HMAC-sign with a PEM
    public key — we need the token to exist so the *verifier's*
    asymmetric-only allowlist is what rejects it. Claims use
    integer timestamps so they're plain-JSON serializable.
    """
    header = _b64url(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    body = _b64url(json.dumps(claims).encode())
    signing_input = f"{header}.{body}"
    sig = stdlib_hmac.new(
        secret.encode(), signing_input.encode(), hashlib.sha256
    ).digest()
    return f"{signing_input}.{_b64url(sig)}"


def _verify(token: str, **overrides):
    kwargs = {
        "signing_key": RSA_PUB,
        "issuer": ISSUER,
        "audience": AUDIENCE,
        "nonce": NONCE,
    }
    kwargs.update(overrides)
    return verify_id_token(token, **kwargs)


def test_a_valid_token_is_accepted():
    claims = _verify(_encode(_claims()))
    assert claims["sub"] == "user-1"
    assert claims["nonce"] == NONCE

    token = _encode(_claims(), priv=EC_PRIV, alg="ES256")
    claims = _verify(token, signing_key=EC_PUB, algorithms=["ES256"])
    assert claims["sub"] == "user-1"

    token = _encode(_claims(aud=[AUDIENCE, "other-plugin"], azp=AUDIENCE))
    assert _verify(token)["azp"] == AUDIENCE

    # signing_key may be a PyJWK.
    claims = _verify(_encode(_claims()), signing_key=_rsa_pyjwk())
    assert claims["sub"] == "user-1"


def test_an_invalid_token_is_rejected():
    now = int(datetime.now(UTC).timestamp())
    hs256 = _forge_hs256(
        {
            "iss": ISSUER,
            "sub": "user-1",
            "aud": AUDIENCE,
            "exp": now + 300,
            "iat": now,
            "nonce": NONCE,
        },
        RSA_PUB,
    )
    header, payload, sig = _encode(_claims()).split(".")
    i = len(sig) // 2
    altered = (
        f"{header}.{payload}.{sig[:i]}{'A' if sig[i] != 'A' else 'B'}{sig[i + 1 :]}"
    )
    other_priv, _ = _rsa_keypair()

    cases = [
        ("alg none", jwt.encode(_claims(), key="", algorithm="none"), {}),
        ("HS256", hs256, {}),
        ("HS256 with a PyJWK key", hs256, {"signing_key": _rsa_pyjwk()}),
        ("altered signature", altered, {}),
        ("another key", jwt.encode(_claims(), other_priv, algorithm="RS256"), {}),
        (
            "RS256 outside an ES256 allowlist",
            _encode(_claims()),
            {"algorithms": ["ES256"]},
        ),
        (
            "expired",
            _encode(_claims(exp=datetime.now(UTC) - timedelta(minutes=5))),
            {},
        ),
        ("another audience", _encode(_claims(aud="a-different-client")), {}),
        ("another issuer", _encode(_claims(iss="https://evil.example.com")), {}),
        ("no sub", _encode(_claims(sub=_DROP)), {}),
        ("no exp", _encode(_claims(exp=_DROP)), {}),
        ("another nonce", _encode(_claims(nonce="a-different-nonce")), {}),
        ("no nonce", _encode(_claims(nonce=_DROP)), {}),
        (
            "two audiences, no azp",
            _encode(_claims(aud=[AUDIENCE, "other-plugin"])),
            {},
        ),
        ("another azp", _encode(_claims(azp="an-evil-client")), {}),
    ]
    accepted = []
    for case, token, kwargs in cases:
        try:
            _verify(token, **kwargs)
        except IdTokenVerificationError:
            continue
        accepted.append(case)
    assert not accepted, accepted


def test_verifying_with_an_unusable_setting_is_a_caller_error():
    """Each of these settings raises ValueError."""
    token = _encode(_claims())
    for kwargs in (
        {"algorithms": []},
        {"algorithms": ["HS256"]},
        {"algorithms": ["none"]},
        {"issuer": ""},
        {"audience": ""},
        {"nonce": ""},
    ):
        with pytest.raises(ValueError):
            _verify(token, **kwargs)
