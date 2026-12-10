"""Rejection tests for the encrypted OIDC flow state.

The state parameter round-trips through the browser, so the suite checks it
from there: altered, expired, cross-context, wrong-key and malformed tokens
must all be rejected; the secrets it carries must not be readable from the
token itself.
"""

from __future__ import annotations

import base64
import hashlib
import json
import time

from app.core.config import settings
from app.core.encryption import (
    SALT_OIDC_CLIENT_SECRET,
    SALT_OIDC_FLOW_STATE,
    _get_fernet,
    encrypt_field,
)
from app.services.auth.oidc.flow_state import (
    FlowStateError,
    create_flow_state,
    decode_flow_state,
)


def test_a_flow_state_round_trips_without_showing_its_secrets():
    """The verifier, nonce, device name and invite do not appear in the state
    string; the device name is capped when made and when read."""
    state, payload = create_flow_state(
        mobile=True,
        device_name="Léa's Pixel 9",
        app_challenge="c" * 43,
        invite_code="invite-abc",
        link_user_id=42,
    )
    decoded = decode_flow_state(state)
    assert decoded == payload
    assert decoded.mobile is True
    assert decoded.device_name == "Léa's Pixel 9"
    assert decoded.app_challenge == "c" * 43
    assert (decoded.invite_code, decoded.link_user_id) == ("invite-abc", 42)
    assert payload.code_verifier not in state
    assert payload.nonce not in state
    assert "Pixel" not in state
    assert "invite-abc" not in state

    # The defaults, and a fresh verifier and nonce for each flow.
    other_state, other = create_flow_state()
    decoded = decode_flow_state(other_state)
    assert (
        decoded.mobile,
        decoded.device_name,
        decoded.app_challenge,
        decoded.invite_code,
        decoded.link_user_id,
    ) == (False, "", "", "", 0)
    assert decoded == other
    assert other_state != state
    assert other.code_verifier != payload.code_verifier
    assert other.nonce != payload.nonce

    state, payload = create_flow_state(device_name="x" * 500)
    assert len(payload.device_name) == 64
    assert len(decode_flow_state(state).device_name) == 64
    token = encrypt_field(
        json.dumps({"code_verifier": "v" * 43, "nonce": "n", "device_name": "y" * 500}),
        SALT_OIDC_FLOW_STATE,
    )
    assert len(decode_flow_state(token).device_name) == 64


def test_the_verifier_and_challenge_follow_rfc7636():
    _, payload = create_flow_state()
    assert 43 <= len(payload.code_verifier) <= 128
    allowed = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
    assert set(payload.code_verifier) <= allowed
    expected = (
        base64.urlsafe_b64encode(
            hashlib.sha256(payload.code_verifier.encode("ascii")).digest()
        )
        .rstrip(b"=")
        .decode("ascii")
    )
    assert payload.code_challenge == expected
    assert "=" not in payload.code_challenge  # unpadded per the RFC


def test_a_token_that_is_not_a_live_flow_state_minted_here_is_rejected():
    """decode_flow_state raises FlowStateError for each."""
    state, _ = create_flow_state()
    i = len(state) // 2
    fernet = _get_fernet(SALT_OIDC_FLOW_STATE, settings.SECRET_KEY)
    old = json.dumps(
        {"code_verifier": "v" * 43, "nonce": "n", "mobile": False, "device_name": ""}
    )
    tokens = [
        ("altered", state[:i] + ("A" if state[i] != "A" else "B") + state[i + 1 :]),
        (
            "expired",
            fernet.encrypt_at_time(
                old.encode(), current_time=int(time.time()) - 3600
            ).decode(),
        ),
        ("empty", ""),
        ("garbage", "garbage"),
        ("not a token", "gAAAAA..not-a-token"),
        # Plaintext that is not UTF-8.
        ("not utf-8", fernet.encrypt(b"\xff\xfe\xfa garbage bytes").decode()),
    ]
    for case, payload, salt, secret_key in (
        # Encrypted with another salt or another secret key.
        (
            "another salt",
            '{"code_verifier":"v","nonce":"n"}',
            SALT_OIDC_CLIENT_SECRET,
            None,
        ),
        (
            "another secret key",
            '{"code_verifier":"v","nonce":"n"}',
            SALT_OIDC_FLOW_STATE,
            "a-different-secret-key",
        ),
        # Decryptable, but not flow state.
        ("not json", "not json", SALT_OIDC_FLOW_STATE, None),
        ("no verifier", '{"nonce":"n"}', SALT_OIDC_FLOW_STATE, None),
        # code_verifier and nonce must be non-empty strings.
        (
            "empty verifier",
            '{"code_verifier":"","nonce":"n"}',
            SALT_OIDC_FLOW_STATE,
            None,
        ),
        ("empty nonce", '{"code_verifier":"v","nonce":""}', SALT_OIDC_FLOW_STATE, None),
        (
            "null verifier",
            '{"code_verifier":null,"nonce":"n"}',
            SALT_OIDC_FLOW_STATE,
            None,
        ),
        (
            "non-string nonce",
            '{"code_verifier":"v","nonce":42}',
            SALT_OIDC_FLOW_STATE,
            None,
        ),
    ):
        tokens.append((case, encrypt_field(payload, salt, secret_key=secret_key)))

    accepted = []
    for case, token in tokens:
        try:
            decode_flow_state(token, max_age_seconds=600)
        except FlowStateError:
            continue
        accepted.append(case)
    assert not accepted, accepted
