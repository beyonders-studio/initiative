"""Unit tests for token signing and claims.

These exercise the minting functions directly without hitting the API, so
they're cheap to run and don't need a database. The HTTP-level gating is
covered separately in the endpoint tests.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519, rsa

from app.core import security
from app.core.config import settings
from app.core.security import (
    AUTH_ACCESS_AUDIENCE,
    BILLING_PORTAL_HANDOFF_LIFETIME,
    JWT_ALGORITHM,
    TOKEN_ISSUER,
    UPLOAD_TOKEN_AUDIENCE,
    UPLOAD_TOKEN_LIFETIME,
    UPLOAD_TOKEN_SCOPE,
    HandoffSigningNotConfiguredError,
    UploadTokenError,
    create_upload_token,
    decode_session_token,
    mint_access_token,
    verify_upload_token,
)


def _decode_unverified(token: str) -> dict:
    """Return the JWT payload without checking signature/audience.

    The tests assert specific claims; signature verification is exercised
    separately in the EdDSA round-trip test.
    """
    return jwt.decode(token, options={"verify_signature": False})


def test_sign_in_password_check_runs_one_argon2_check_whatever_the_account(
    monkeypatch,
) -> None:
    """Dummy work can never turn an absent or unusable credential into a login,
    and account state selects a result, not how much KDF work is scheduled.
    "No usable password" is a value outside the scheme ``verify_password``
    checks, whatever it is."""
    password = "independent-password-fixture"
    argon_hash = security.get_password_hash(password)
    assert security.verify_sign_in_password(password, argon_hash) is True
    assert security.verify_sign_in_password("wrong", argon_hash) is False
    assert security.verify_sign_in_password(password, None) is False
    assert security.verify_sign_in_password(password, "!") is False

    assert security.has_usable_password(argon_hash) is True
    # NULL, and the marker a 0152 downgrade writes, read the same; a bcrypt
    # hash from before 0.75 is not one any more.
    for unusable in (None, "!", "", "not-a-hash", "$2b$12$" + "x" * 53):
        assert security.has_usable_password(unusable) is False, unusable

    observed: list[str] = []
    stored_hash: str | None = None

    class FakeArgon2:
        def verify(self, hashed: str, plain: str) -> bool:
            assert plain == "candidate"
            observed.append(hashed)
            return hashed == stored_hash

    monkeypatch.setattr(security, "_argon2_hasher", FakeArgon2())
    for stored_hash, expected_match in (
        (None, False),
        ("!", False),
        ("$2b$12$retired-scheme-fixture", False),
        ("$argon2id$independent-fixture", True),
    ):
        observed.clear()
        assert (
            security.verify_sign_in_password("candidate", stored_hash) is expected_match
        ), stored_hash
        assert len(observed) == 1, stored_hash
        assert (stored_hash in observed) is expected_match, stored_hash


def test_billing_portal_handoff_carries_admin_claims_and_distinct_audience(
    handoff_signing_key, monkeypatch
):
    """Claims present, and the audience is the portal's own. Ed25519 is the
    only handoff key: with none configured, or an RSA one, minting fails
    closed."""
    token, seconds = security.create_billing_portal_handoff_token(
        guild_role="admin",
        user_ref="ubil_test42",
        guild_ref="gbil_test7",
    )
    assert seconds == int(BILLING_PORTAL_HANDOFF_LIFETIME.total_seconds())
    assert jwt.get_unverified_header(token)["alg"] == "EdDSA"

    payload = _decode_unverified(token)
    assert payload["aud"] == security.BILLING_PORTAL_AUDIENCE
    assert payload["iss"] == "initiative"
    assert payload["community_role"] == "admin"
    assert payload["jti"] and isinstance(payload["jti"], str)
    # The two are named by reference and by nothing else — `sub` carries the
    # user's, and no row id of ours appears anywhere in the claims.
    assert payload["sub"] == "ubil_test42"
    assert payload["user_ref"] == "ubil_test42"
    assert payload["community_ref"] == "gbil_test7"
    assert "guild_id" not in payload
    assert "guild_name" not in payload

    rsa_pem = (
        rsa.generate_private_key(public_exponent=65537, key_size=2048)
        .private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        .decode()
    )
    monkeypatch.setattr(security.settings, "HANDOFF_SIGNING_PRIVATE_KEY_PEM", rsa_pem)
    with pytest.raises(HandoffSigningNotConfiguredError, match="Ed25519"):
        security.create_billing_handoff_token(user_ref="ubil_test1", capabilities=[])

    monkeypatch.setattr(security.settings, "HANDOFF_SIGNING_PRIVATE_KEY_PEM", None)
    with pytest.raises(HandoffSigningNotConfiguredError):
        security.create_billing_portal_handoff_token(
            guild_role="admin",
            user_ref="ubil_test1",
            guild_ref="gbil_test2",
        )


# ──────────────────────────────────────────────────────────────────────────
# Scoped upload tokens
# ──────────────────────────────────────────────────────────────────────────


def test_upload_token_round_trips_to_user_id(handoff_signing_key):
    """A freshly minted upload token verifies back to the user it names,
    carrying its minting session's auth standing (empty by default). It
    carries the uploads aud/scope and deliberately omits ``ver`` — the general
    session-JWT path keys on ``ver`` and so rejects it as an API credential.

    A community can ask for a second factor or for a passkey, and the token
    carries the markers that answer each — a code presented after a password
    is not a key, so a rule asking for one is not answered by the other.

    A session JWT, an expired token, a token carrying a foreign audience (a
    handoff into another service), or one with the uploads audience whose
    scope or claims are not the shape an upload token has, is refused."""
    token, seconds = create_upload_token(user_id=123)
    assert isinstance(token, str) and token.count(".") == 2
    assert seconds == int(UPLOAD_TOKEN_LIFETIME.total_seconds())
    upload = verify_upload_token(token)
    assert upload.user_id == 123
    assert (upload.satisfied, upload.claims, upload.markers) == (
        frozenset(),
        {},
        frozenset(),
    )
    payload = _decode_unverified(token)
    assert payload["aud"] == UPLOAD_TOKEN_AUDIENCE
    assert payload["scope"] == UPLOAD_TOKEN_SCOPE
    assert payload["sub"] == "123"
    assert "ver" not in payload

    satisfied_token, _ = create_upload_token(
        user_id=123,
        satisfied_providers=[5, 2],
        satisfied_claims={"5": {"hd": ["acme.com"]}},
    )
    satisfied = verify_upload_token(satisfied_token)
    assert satisfied.user_id == 123
    assert satisfied.satisfied == frozenset({2, 5})
    assert satisfied.claims == {"5": {"hd": ["acme.com"]}}
    assert satisfied.markers == frozenset()

    factor, _ = create_upload_token(user_id=7, session_amr={"mfa"})
    assert verify_upload_token(factor).markers == frozenset({"mfa"})
    key, _ = create_upload_token(user_id=7, session_amr={"mfa", "hwk"})
    assert verify_upload_token(key).markers == frozenset({"mfa", "hwk"})

    session_jwt, _ = mint_access_token(
        subject="ucli_seven",
        token_version=1,
        session_id=uuid.uuid4(),
        amr=["pwd"],
        satisfied_providers=[],
    )
    expired, _ = create_upload_token(user_id=7, expires_in=timedelta(seconds=-1))
    handoff, _ = security.create_billing_portal_handoff_token(
        guild_role="admin",
        user_ref="ubil_test1",
        guild_ref="gbil_test2",
    )
    for refused in (session_jwt, expired, handoff):
        with pytest.raises(UploadTokenError):
            verify_upload_token(refused)

    now = datetime.now(UTC)
    claims = {
        "sub": "7",
        "aud": UPLOAD_TOKEN_AUDIENCE,
        "scope": UPLOAD_TOKEN_SCOPE,
        "iat": int(now.timestamp()),
        "exp": now + timedelta(minutes=1),
    }
    assert verify_upload_token(security.sign_hs256(claims)).user_id == 7
    for change in (
        {"scope": "files"},
        {"scope": None},
        {"sub": "ucli_seven"},
        {"sat": ["one"]},
        {"satc": ["not", "an", "object"]},
    ):
        with pytest.raises(UploadTokenError):
            verify_upload_token(security.sign_hs256({**claims, **change}))
    # A null collection reads as empty.
    nulls = verify_upload_token(
        security.sign_hs256({**claims, "sat": None, "satc": None, "amr": None})
    )
    assert (nulls.satisfied, nulls.claims, nulls.markers) == (
        frozenset(),
        {},
        frozenset(),
    )


def test_session_jwt_signed_with_dedicated_jwt_signing_key(monkeypatch):
    """When JWT_SIGNING_KEY is set, session JWTs are signed/verified with it — so it
    can be rotated independently of the encryption-rooting SECRET_KEY. Setting
    it must not change encryption or the email HMAC — those are rooted in
    SECRET_KEY alone, so a JWT rotation can't orphan data."""
    from app.core.encryption import (
        SALT_EMAIL,
        decrypt_field,
        encrypt_field,
        hash_email,
    )

    before_ct = encrypt_field("alice@example.com", SALT_EMAIL)
    before_hash = hash_email("alice@example.com")

    jwt_key = "j" * 48
    monkeypatch.setattr(security.settings, "JWT_SIGNING_KEY", jwt_key)

    token, _ = mint_access_token(
        subject="ucli_seven",
        token_version=1,
        session_id=uuid.uuid4(),
        amr=["pwd"],
        satisfied_providers=[],
    )
    # Verifies under the dedicated key...
    payload = jwt.decode(
        token,
        jwt_key,
        algorithms=[security.JWT_ALGORITHM],
        audience=AUTH_ACCESS_AUDIENCE,
        issuer=TOKEN_ISSUER,
    )
    assert payload["sub"] == "ucli_seven"
    # ...and NOT under SECRET_KEY (proving the keys are actually decoupled).
    with pytest.raises(jwt.InvalidSignatureError):
        jwt.decode(
            token,
            security.settings.SECRET_KEY,
            algorithms=[security.JWT_ALGORITHM],
        )

    # Same email hash, and the pre-rotation ciphertext still decrypts.
    assert hash_email("alice@example.com") == before_hash
    assert decrypt_field(before_ct, SALT_EMAIL) == "alice@example.com"


def test_an_access_token_carries_its_session_and_only_it_decodes_as_one(
    handoff_signing_key,
):
    """The access token names the user, the backing session, and the auth
    context (amr/sat) that the guild-policy gate reads locally, and decodes as
    a session token.

    The JWT builds before 0.69.0 issued — signed by us, carrying ``sub`` and
    ``ver``, and no ``aud``/``iss`` — is no longer a session credential; built
    here because nothing mints one any more, and its holder renews through the
    refresh cookie. Every access token names its session, so one that does not
    was not minted here. A scoped upload token or a handoff carries a foreign
    aud and is not a session credential either. An expired access token
    surfaces its true ``ExpiredSignatureError``."""
    sid = uuid.uuid4()
    token, seconds = mint_access_token(
        subject="ucli_forty_two",
        token_version=3,
        session_id=sid,
        amr=["pwd", "otp"],
        satisfied_providers=[7, 9],
    )

    assert isinstance(token, str) and token.count(".") == 2
    assert seconds == settings.AUTH_ACCESS_TTL_MINUTES * 60

    payload = _decode_unverified(token)
    assert payload["sub"] == "ucli_forty_two"
    assert payload["sid"] == str(sid)
    assert payload["ver"] == 3
    assert payload["amr"] == ["pwd", "otp"]
    assert payload["sat"] == [7, 9]
    assert payload["iss"] == TOKEN_ISSUER
    assert payload["aud"] == AUTH_ACCESS_AUDIENCE
    # ``exp`` equals ``iat`` + the returned seconds — the SPA schedules its
    # refresh off that number, so drift would refresh late (or never).
    assert payload["exp"] - payload["iat"] == seconds

    # A round-trip decode with the audience the verification path will require
    # succeeds — signature + aud + iss all line up.
    verified = jwt.decode(
        token,
        settings.jwt_signing_key,
        algorithms=[JWT_ALGORITHM],
        audience=AUTH_ACCESS_AUDIENCE,
        issuer=TOKEN_ISSUER,
        options={"require": ["exp", "iat", "sub", "sid", "aud", "iss"]},
    )
    assert verified["sub"] == "ucli_forty_two"

    decoded = decode_session_token(token)
    assert decoded["sub"] == "ucli_forty_two"
    assert decoded["ver"] == 3
    assert decoded["aud"] == AUTH_ACCESS_AUDIENCE
    assert decoded["sat"] == [7, 9]

    expires = datetime.now(UTC) + timedelta(minutes=10)
    legacy = jwt.encode(
        {"sub": "7", "ver": 2, "exp": expires},
        settings.jwt_signing_key,
        algorithm=JWT_ALGORITHM,
    )
    sessionless = jwt.encode(
        {
            "sub": "ucli_seven",
            "ver": 2,
            "aud": AUTH_ACCESS_AUDIENCE,
            "iss": TOKEN_ISSUER,
            "exp": expires,
        },
        settings.jwt_signing_key,
        algorithm=JWT_ALGORITHM,
    )
    upload, _ = create_upload_token(user_id=7)
    handoff, _ = security.create_billing_portal_handoff_token(
        guild_role="admin",
        user_ref="ubil_test7",
        guild_ref="gbil_test1",
    )
    for refused in (legacy, sessionless, upload, handoff, "not.a.jwt"):
        with pytest.raises(jwt.PyJWTError):
            decode_session_token(refused)

    expired, _ = mint_access_token(
        subject="ucli_seven",
        token_version=0,
        session_id=uuid.uuid4(),
        amr=["pwd"],
        satisfied_providers=[],
        expires_in=timedelta(seconds=-1),
    )
    with pytest.raises(jwt.ExpiredSignatureError):
        decode_session_token(expired)


# ──────────────────────────────────────────────────────────────────────────
# Rotatable verifying keys
#
# The settings holding a peer's public key take concatenated PEM blocks, so
# both the old and the new key are trusted while that peer rotates. These
# cover the loader; the per-peer wiring is exercised beside each verifier.
# ──────────────────────────────────────────────────────────────────────────


_KEYPAIRS = [ed25519.Ed25519PrivateKey.generate() for _ in range(3)]


def private_pem(index: int) -> str:
    return (
        _KEYPAIRS[index]
        .private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        .decode()
    )


def public_bundle(*indexes: int) -> str:
    """A configured value trusting the given keypairs, in order."""
    return "".join(
        _KEYPAIRS[index]
        .public_key()
        .public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode()
        for index in indexes
    )


def test_loader_reads_every_block_in_order_and_refuses_a_bad_one():
    """The ordinary one-key case is the same code path, and an unset setting
    is "no peer", not an error — callers decide what that means for them. A
    silently dropped block would leave a rotation looking configured while the
    key it added does nothing, so an unreadable block, a private key or a key
    that is not Ed25519 is refused outright."""
    keys = security.load_verification_keys(public_bundle(0, 1, 2))
    assert [k.public_bytes_raw() for k in keys] == [
        _KEYPAIRS[i].public_key().public_bytes_raw() for i in (0, 1, 2)
    ]
    assert len(security.load_verification_keys(public_bundle(0))) == 1
    assert security.load_verification_keys("") == ()

    bundle = public_bundle(0) + "-----BEGIN PUBLIC KEY-----\nnope\n"
    with pytest.raises(security.PublicKeyBundleError) as excinfo:
        security.load_verification_keys(bundle)
    assert "block 2" in str(excinfo.value)

    with pytest.raises(security.PublicKeyBundleError):
        security.load_verification_keys(private_pem(0))

    rsa_pem = (
        rsa.generate_private_key(public_exponent=65537, key_size=2048)
        .public_key()
        .public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode()
    )
    with pytest.raises(security.PublicKeyBundleError) as excinfo:
        security.load_verification_keys(public_bundle(0) + rsa_pem)
    assert "block 2 is not an Ed25519 key" in str(excinfo.value)
