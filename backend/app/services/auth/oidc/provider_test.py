"""Tests for the composed OIDC relying-party flow (begin/complete/refresh).

A fake IdP (discovery + JWKS + token endpoint) runs behind an
``httpx2.MockTransport``, so the full begin → callback → verified-claims path is
exercised with no network. Failure tests attack each trust decision in
``complete``: the state, the token response, the signing key, and the id_token
claims.
"""

from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest

from app.services.auth.oidc.flow_state import decode_flow_state
from app.services.auth.oidc.provider import (
    OidcClientConfig,
    OidcFlowError,
    OidcProvider,
)
from app.testing.oidc import (
    CLIENT_ID,
    ISSUER,
    OTHER_KEY,
    FakeIdp,
)
from app.testing.oidc import (
    mint_id_token as _mint_id_token,
)

REDIRECT_URI = "https://app.example.com/api/v1/auth/oidc/callback"


def _provider(idp: FakeIdp, *, client_secret: str | None = "s3cret") -> OidcProvider:
    config = OidcClientConfig(
        issuer=ISSUER,
        client_id=CLIENT_ID,
        redirect_uri=REDIRECT_URI,
        client_secret=client_secret,
    )
    return OidcProvider(config, client_factory=idp.client_factory())


async def _begin_and_complete(idp: FakeIdp, provider: OidcProvider):
    """Run the full flow, minting the id_token with the nonce the flow chose
    (read from the authorization URL, as the real IdP would)."""
    begun = await provider.begin()
    nonce = parse_qs(urlsplit(begun.authorization_url).query)["nonce"][0]
    if idp.token_response is None:
        idp.token_response = httpx2.Response(
            200,
            json={
                "access_token": "at-123",
                "refresh_token": "rt-456",
                "id_token": _mint_id_token(nonce=nonce),
                "token_type": "Bearer",
            },
        )
    return await provider.complete(code="auth-code-1", state=begun.state)


async def test_begin_builds_authorization_url():
    idp = FakeIdp()
    provider = _provider(idp)

    begun = await provider.begin(
        mobile=True, device_name="Pixel", app_challenge="c" * 43
    )
    parts = urlsplit(begun.authorization_url)
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == f"{ISSUER}/authorize"
    params = {k: v[0] for k, v in parse_qs(parts.query).items()}
    assert params["response_type"] == "code"
    assert params["client_id"] == CLIENT_ID
    assert params["redirect_uri"] == REDIRECT_URI
    assert params["scope"] == "openid email profile"
    assert params["code_challenge_method"] == "S256"
    assert params["state"] == begun.state

    # The URL's nonce and challenge match the state's.
    flow = decode_flow_state(begun.state)
    assert params["nonce"] == flow.nonce
    assert params["code_challenge"] == flow.code_challenge
    assert flow.mobile is True
    assert flow.device_name == "Pixel"
    # The app's own challenge rides the state; the IdP is sent a different one.
    assert flow.app_challenge == "c" * 43
    assert params["code_challenge"] != flow.app_challenge

    # An endpoint with a query of its own keeps it.
    idp = FakeIdp()
    idp.discovery_doc["authorization_endpoint"] = f"{ISSUER}/authorize?tenant=acme"
    begun = await _provider(idp).begin()
    params = parse_qs(urlsplit(begun.authorization_url).query)
    assert params["tenant"] == ["acme"]
    assert "client_id" in params


async def test_complete_returns_the_verified_identity():
    """The code exchange posts the verifier sealed in the state, and the
    verified id_token's identity comes back with the tokens."""
    idp = FakeIdp()
    provider = _provider(idp)

    begun = await provider.begin()
    flow = decode_flow_state(begun.state)
    idp.token_response = httpx2.Response(
        200,
        json={
            "access_token": "at-123",
            "refresh_token": "rt-456",
            "id_token": _mint_id_token(nonce=flow.nonce),
            "token_type": "Bearer",
        },
    )
    done = await provider.complete(code="auth-code-1", state=begun.state)
    assert done.subject == "idp-subject-1"
    assert done.claims["email"] == "alice@example.com"
    assert done.access_token == "at-123"
    assert done.refresh_token == "rt-456"
    assert done.mobile is False
    assert done.app_challenge == ""

    form = idp.token_request_form
    assert form["grant_type"] == "authorization_code"
    assert form["code"] == "auth-code-1"
    assert form["redirect_uri"] == REDIRECT_URI
    assert form["client_id"] == CLIENT_ID
    assert form["client_secret"] == "s3cret"
    assert form["code_verifier"] == flow.code_verifier

    # With no client_secret, none is posted.
    idp = FakeIdp()
    provider = _provider(idp, client_secret=None)
    begun = await provider.begin()
    flow = decode_flow_state(begun.state)
    idp.token_response = httpx2.Response(
        200, json={"id_token": _mint_id_token(nonce=flow.nonce)}
    )
    done = await provider.complete(code="c", state=begun.state)
    assert done.subject == "idp-subject-1"
    assert "client_secret" not in idp.token_request_form

    # With no algorithms in discovery, the default pair is used.
    idp = FakeIdp(algs=None)
    done = await _begin_and_complete(idp, _provider(idp))
    assert done.subject == "idp-subject-1"


async def test_a_flow_that_does_not_hold_is_refused_with_its_reason():
    for kwargs in (
        {"issuer": ISSUER, "client_id": "", "redirect_uri": REDIRECT_URI},
        {"issuer": "", "client_id": CLIENT_ID, "redirect_uri": REDIRECT_URI},
        {"issuer": ISSUER, "client_id": CLIENT_ID, "redirect_uri": ""},
    ):
        with pytest.raises(ValueError):
            OidcClientConfig(**kwargs)

    # A missing code or undecodable state raises with no request made.
    for code, state, reason in (
        ("", "whatever", "missing_authorization_code"),
        ("c", "garbage", "invalid_state"),
    ):
        idp = FakeIdp()
        with pytest.raises(OidcFlowError) as err:
            await _provider(idp).complete(code=code, state=state)
        assert err.value.code == reason
        assert idp.calls == []

    error = httpx2.Response(
        400,
        json={
            "error": "invalid_grant",
            "error_description": "User someone@example.com is not assigned",
        },
    )
    cases = [
        ("token endpoint error", {}, error, None, "token_request_failed"),
        (
            "no id_token",
            {},
            httpx2.Response(200, json={"access_token": "at-only"}),
            None,
            "token_missing_id_token",
        ),
        (
            "not an object",
            {},
            httpx2.Response(200, json=["not", "an", "object"]),
            None,
            "token_request_failed",
        ),
        ("unknown kid", {}, None, {"kid": "not-in-jwks"}, "id_token_unverifiable"),
        ("another signing key", {}, None, {"priv": OTHER_KEY}, "id_token_rejected"),
        ("another nonce", {}, None, {"nonce": "a-replayed-nonce"}, "id_token_rejected"),
        ("another audience", {}, None, {"aud": "another-client"}, "id_token_rejected"),
        # Discovery listing only HS256 raises OidcFlowError.
        ("symmetric algs only", {"algs": ("HS256",)}, None, {}, "id_token_rejected"),
        (
            "alg outside the advertised set",
            {"algs": ("ES256",)},
            None,
            {},
            "id_token_rejected",
        ),
    ]
    for case, idp_kwargs, response, mint, reason in cases:
        idp = FakeIdp(**idp_kwargs)
        provider = _provider(idp)
        begun = await provider.begin()
        if response is None:
            claims = {"nonce": decode_flow_state(begun.state).nonce, **mint}
            response = httpx2.Response(200, json={"id_token": _mint_id_token(**claims)})
        idp.token_response = response
        with pytest.raises(OidcFlowError) as err:
            await provider.complete(code="c", state=begun.state)
        assert err.value.code == reason, case
        if response is error:
            # The message holds the OAuth error code, not its description.
            assert "invalid_grant" in str(err.value)
            assert "someone@example.com" not in str(err.value)


async def test_fetch_userinfo_reads_the_advertised_endpoint_with_the_bearer():
    idp = FakeIdp(userinfo_claims={"sub": "idp-subject-1", "email": "a@example.com"})
    claims = await _provider(idp).fetch_userinfo("at-123")
    assert claims == {"sub": "idp-subject-1", "email": "a@example.com"}
    assert idp.userinfo_bearer_tokens == ["Bearer at-123"]

    idp = FakeIdp()  # no userinfo_claims: discovery omits userinfo_endpoint
    assert await _provider(idp).fetch_userinfo("at-123") is None
    assert "/userinfo" not in idp.calls

    idp = FakeIdp(userinfo_claims={"sub": "idp-subject-1"})
    idp.userinfo_response = httpx2.Response(401, json={"error": "invalid_token"})
    with pytest.raises(OidcFlowError) as err:
        await _provider(idp).fetch_userinfo("expired")
    assert err.value.code == "userinfo_failed"


async def test_refresh_redeems_the_token_and_verifies_the_id_token():
    """The refresh grant is posted as this client, and the id_token that comes
    back is checked as a sign-in's is, less the nonce. One that does not hold
    is reported beside the rotated token rather than raised."""
    idp = FakeIdp()
    tokens = {"access_token": "at-2", "refresh_token": "rt-2"}
    idp.token_response = httpx2.Response(
        200, json={**tokens, "id_token": _mint_id_token(nonce="sign-in-nonce")}
    )
    refreshed = await _provider(idp).refresh("rt-1")
    assert refreshed.claims is not None
    assert refreshed.claims["sub"] == "idp-subject-1"
    assert (refreshed.access_token, refreshed.refresh_token) == ("at-2", "rt-2")
    assert refreshed.rejected is None
    assert idp.token_request_form == {
        "grant_type": "refresh_token",
        "refresh_token": "rt-1",
        "client_id": CLIENT_ID,
        "client_secret": "s3cret",
    }

    # The provider may send no id_token on a refresh.
    idp = FakeIdp()
    idp.token_response = httpx2.Response(200, json=tokens)
    refreshed = await _provider(idp).refresh("rt-1")
    assert (refreshed.claims, refreshed.rejected) == (None, None)

    for mint, reason in (
        ({"iss": "https://elsewhere.example.com"}, "id_token_rejected"),
        ({"aud": "another-client"}, "id_token_rejected"),
        ({"priv": OTHER_KEY}, "id_token_rejected"),
        ({"kid": "not-in-jwks"}, "id_token_unverifiable"),
    ):
        idp = FakeIdp()
        id_token = _mint_id_token(nonce="sign-in-nonce", **mint)
        idp.token_response = httpx2.Response(200, json={**tokens, "id_token": id_token})
        refreshed = await _provider(idp).refresh("rt-1")
        assert (refreshed.claims, refreshed.rejected) == (None, reason), mint
        assert refreshed.refresh_token == "rt-2"


async def test_a_refresh_the_provider_refuses_says_so():
    """A refused grant is told apart from a request that failed, so the caller
    knows to drop the token."""
    for response, reason in (
        (
            httpx2.Response(400, json={"error": "invalid_grant"}),
            "refresh_token_refused",
        ),
        (
            httpx2.Response(401, json={"error": "invalid_client"}),
            "refresh_token_refused",
        ),
        (httpx2.Response(503), "token_request_failed"),
        (httpx2.Response(200, json={"refresh_token": "rt-2"}), "token_request_failed"),
    ):
        idp = FakeIdp()
        idp.token_response = response
        with pytest.raises(OidcFlowError) as err:
            await _provider(idp).refresh("rt-1")
        assert err.value.code == reason, response.status_code


async def test_a_flow_begun_as_a_proof_asks_for_and_holds_a_fresh_sign_in():
    """Begun as a proof, the provider is asked to authenticate the person
    afresh, and only an ``auth_time`` inside the flow's own lifetime is taken
    as one."""
    import time

    idp = FakeIdp()
    provider = _provider(idp)
    plain = parse_qs(urlsplit((await provider.begin()).authorization_url).query)
    assert "max_age" not in plain
    assert "prompt" not in plain

    now = int(time.time())
    for auth_time, held in ((now, True), (now - 3600, False), (None, False)):
        idp = FakeIdp()
        provider = _provider(idp)
        begun = await provider.begin(reauth=True)
        params = parse_qs(urlsplit(begun.authorization_url).query)
        assert params["max_age"] == ["0"]
        assert params["prompt"] == ["login"]
        idp.token_response = httpx2.Response(
            200,
            json={
                "id_token": _mint_id_token(
                    nonce=decode_flow_state(begun.state).nonce, auth_time=auth_time
                )
            },
        )
        if held:
            done = await provider.complete(code="c", state=begun.state)
            assert done.reauth is True
        else:
            with pytest.raises(OidcFlowError) as err:
                await provider.complete(code="c", state=begun.state)
            assert err.value.code == "reauth_not_fresh", auth_time
