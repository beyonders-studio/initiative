"""Sign in with Initiative: the authorize page's reads, the code it sends a
person back with, and the token endpoint's two grants for it.

A plug-in that names ``sign_in`` in its manifest sends somebody to Initiative;
they allow it, and come back with a code the plug-in spends, with its
registered key, for an ID token listing each community where they may open it,
with the handoff's claims for each place there. Every renewal asks again.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
from urllib.parse import parse_qs, urlsplit

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519
from httpx2 import AsyncClient
from limits import parse
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import rate_limit
from app.core.config import settings
from app.core.messages import PluginSignInMessages
from app.models.platform.guild import CommunityRole
from app.services.auth import sessions as auth_sessions
from app.services.marketplace import plugin_oauth, plugin_sign_in
from app.services.marketplace.plugin_refs import ensure_plugin_ref
from app.testing import (
    create_marketplace_listing,
    create_plugin_service_registration,
    marketplace_uid,
)
from app.testing.factories import signed_in_headers
from app.testing.plugin_clients import (
    CLIENT,
    install_plugin,
    mint_client_assertion,
)

TOKEN_URL = "/api/v1/plugin-platform/oauth/token"
CLIENT_URL = "/api/v1/plugin-platform/oauth/authorize/client"
PLACES_URL = "/api/v1/plugin-platform/oauth/authorize/places"
AUTHORIZE_URL = "/api/v1/plugin-platform/oauth/authorize"
LISTING = marketplace_uid("hoard")
ASSERTION_TYPE = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
#: The registration's address (``create_plugin_service_registration``) with the
#: manifest's ``return_path``.
REDIRECT = "https://app.example.test/signed-in"

SIGNS_IN = {
    "features": ["pages"],
    "pages": [
        {
            "id": "inventory",
            "path": "/inventory",
            "name": {"en": "Inventory"},
            "scopes": ["community", "initiative"],
        }
    ],
    "sign_in": {"page": "inventory", "return_path": "/signed-in"},
}

_SIGNING_KEY_PEM = (
    ed25519.Ed25519PrivateKey.generate()
    .private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    .decode("ascii")
)


@pytest.fixture(autouse=True)
def signing_key(monkeypatch):
    monkeypatch.setattr(
        settings, "PLUGIN_PLATFORM_SIGNING_PRIVATE_KEY_PEM", _SIGNING_KEY_PEM
    )
    monkeypatch.setattr(settings, "PLUGIN_PLATFORM_SIGNING_KEY_ID", "test-key")


async def _offered(session: AsyncSession, acting_user, role_session):
    """The plug-in installed, registered and listed with a ``sign_in``."""
    installed = await install_plugin(
        session,
        acting_user,
        role_session,
        granted=[],
        listing_uid=LISTING,
        declares=SIGNS_IN,
    )
    await create_marketplace_listing(
        session,
        uid=LISTING,
        public_id=CLIENT,
        kind="plugin",
        name="Hoard",
        definition={
            "plugin_kind": "service",
            "service": {"public_id": CLIENT, "protocol": 1},
            "default_name": "Hoard",
            **SIGNS_IN,
        },
    )
    return installed


def _request(**overrides) -> dict[str, str]:
    """An authorize request as the SDK sends one, and its PKCE verifier under
    ``_verifier``."""
    verifier = secrets.token_urlsafe(32)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .rstrip(b"=")
        .decode()
    )
    return {
        "response_type": "code",
        "client_id": CLIENT,
        "redirect_uri": REDIRECT,
        "scope": "openid",
        "state": "state-1",
        "nonce": "nonce-1",
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "_verifier": verifier,
        **overrides,
    }


def _query(request: dict[str, str]) -> dict[str, str]:
    return {k: v for k, v in request.items() if not k.startswith("_")}


async def _spend(client: AsyncClient, **form):
    return await client.post(
        TOKEN_URL,
        data={
            "client_assertion_type": ASSERTION_TYPE,
            "client_assertion": mint_client_assertion(
                audience=plugin_oauth.token_endpoint_url()
            ),
            **form,
        },
    )


async def _code(client: AsyncClient, headers, request) -> dict[str, str]:
    response = await client.post(AUTHORIZE_URL, json=_query(request), headers=headers)
    assert response.status_code == 200, response.text
    redirect = urlsplit(response.json()["redirect_to"])
    assert f"{redirect.scheme}://{redirect.netloc}{redirect.path}" == REDIRECT
    return {k: v[0] for k, v in parse_qs(redirect.query).items()}


def _claims(id_token: str) -> dict:
    return jwt.decode(
        id_token,
        options={"verify_signature": False},
        audience=CLIENT,
    )


# ---------------------------------------------------------------------------
# The request and its places
# ---------------------------------------------------------------------------


async def test_the_page_names_the_plugin_asking_and_where_it_may_open(
    client: AsyncClient, session: AsyncSession, acting_user, role_session
):
    """The provider publishes where to find it. A request that cannot name
    where to answer is checked before anything else and answered here, never
    sent anywhere; one whose client and address check out is sent back to the
    plug-in. The community admin opens the page at community level and in the
    initiative it is placed in, not in the one it is not; a member the
    placement does not admit has nowhere to open it."""
    installed = await _offered(session, acting_user, role_session)

    discovery = await client.get("/.well-known/openid-configuration")

    assert discovery.status_code == 200
    body = discovery.json()
    assert body["issuer"] == plugin_sign_in.issuer()
    assert (
        body["authorization_endpoint"] == f"{plugin_sign_in.issuer()}/oauth/authorize"
    )
    assert body["token_endpoint"] == plugin_oauth.token_endpoint_url()
    assert body["id_token_signing_alg_values_supported"] == ["EdDSA"]
    assert body["code_challenge_methods_supported"] == ["S256"]
    assert "communities" in body["claims_supported"]
    # The same metadata under the name OAuth clients look for.
    oauth = await client.get("/.well-known/oauth-authorization-server")
    assert oauth.json() == body

    response = await client.get(CLIENT_URL, params=_query(_request()))

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["name"] == "Hoard"
    assert body["assistant"] is False
    assert body["listing_public_id"] == CLIENT
    assert body["refusal_redirect"] is None
    assert body["mcp_client_name"] is None

    # A plug-in signing somebody in for an MCP client names it and its host.
    for_client = await client.get(
        CLIENT_URL,
        params=_query(_request(mcp_client_name="Claude", mcp_client_host="claude.ai")),
    )
    assert for_client.json()["mcp_client_name"] == "Claude"
    assert for_client.json()["mcp_client_host"] == "claude.ai"
    cancel = parse_qs(urlsplit(body["cancel_redirect"]).query)
    assert cancel == {
        "error": ["access_denied"],
        "state": ["state-1"],
        "iss": [plugin_sign_in.issuer()],
    }

    answered_here = []
    for overrides, code in (
        ({"client_id": "tests.nobody"}, PluginSignInMessages.UNKNOWN_CLIENT),
        (
            {"redirect_uri": "https://elsewhere.example.test/signed-in"},
            PluginSignInMessages.REDIRECT_MISMATCH,
        ),
        (
            {"redirect_uri": f"{REDIRECT}?next=x"},
            PluginSignInMessages.REDIRECT_MISMATCH,
        ),
    ):
        refused = await client.get(CLIENT_URL, params=_query(_request(**overrides)))
        if refused.status_code != 400 or refused.json().get("detail") != code:
            answered_here.append((overrides, refused.status_code, refused.text))
    assert not answered_here, answered_here

    sent_back = []
    for overrides in (
        {"code_challenge_method": "plain"},
        {"code_challenge": ""},
        {"nonce": ""},
        {"scope": "profile"},
        {"resource": "https://elsewhere.example.test/"},
        {"mcp_client_name": "Claude"},
        {"mcp_client_name": "Claude", "mcp_client_host": "evil.test/claude.ai"},
    ):
        malformed = await client.get(CLIENT_URL, params=_query(_request(**overrides)))
        assert malformed.status_code == 200, (overrides, malformed.text)
        refusal = parse_qs(urlsplit(malformed.json()["refusal_redirect"]).query)
        if refusal["state"] != ["state-1"] or refusal["error"][0] not in {
            "invalid_request",
            "invalid_scope",
            "invalid_target",
        }:
            sent_back.append((overrides, refusal))
    assert not sent_back, sent_back

    # A plug-in that names no sign-in is not offered one.
    quiet = marketplace_uid("quiet")
    await create_plugin_service_registration(
        session, public_id="tests.quiet", listing_uid=quiet
    )
    await create_marketplace_listing(
        session,
        uid=quiet,
        public_id="tests.quiet",
        kind="plugin",
        definition={
            "plugin_kind": "service",
            "service": {"public_id": "tests.quiet", "protocol": 1},
            "default_name": "Quiet",
        },
    )
    not_offered = await client.get(
        CLIENT_URL, params=_query(_request(client_id="tests.quiet"))
    )
    assert not_offered.json()["detail"] == PluginSignInMessages.NOT_OFFERED

    places = await client.get(
        PLACES_URL, params=_query(_request()), headers=installed.seat.headers
    )

    assert places.status_code == 200, places.text
    body = places.json()
    assert body["installed_community_ids"] == [installed.guild.id]
    assert [(p["community_id"], p["initiative_id"]) for p in body["places"]] == [
        (installed.guild.id, None),
        (installed.guild.id, installed.placed.id),
    ]
    assert body["places"][1]["initiative_name"] == installed.placed.name

    member = await acting_user(guild_role=CommunityRole.member, guild=installed.guild)
    headers = await signed_in_headers(session, member.user)

    nowhere = await client.get(PLACES_URL, params=_query(_request()), headers=headers)
    assert nowhere.json() == {
        "places": [],
        "installed_community_ids": [installed.guild.id],
    }

    # Allowing it anyway buys nothing: the account has nowhere to open it.
    request = _request()
    returned = await _code(client, headers, request)
    refused = await _spend(
        client,
        grant_type="authorization_code",
        code=returned["code"],
        redirect_uri=REDIRECT,
        code_verifier=request["_verifier"],
    )
    assert refused.status_code == 400
    assert refused.json()["error"] == "invalid_grant"


# ---------------------------------------------------------------------------
# The code and its renewal
# ---------------------------------------------------------------------------


async def test_the_code_buys_an_id_token_that_each_renewal_asks_for_again(
    client: AsyncClient,
    session: AsyncSession,
    acting_user,
    role_session,
    monkeypatch,
):
    """The code is spent once, and only with its own request; it buys an ID
    token for the account: each community where the person may open the
    plug-in, by the reference it knows them by there, with the handoff's
    claims for each place. Its ``sub`` names the sign-in and stays the same
    across renewals. Sign-in grants are counted before the code is spent, so a
    code refused while the plug-in has no room left is spent once it has some.
    A renewal is spent only by its own plug-in, and signing out of Initiative
    ends it."""
    installed = await _offered(session, acting_user, role_session)
    headers = await signed_in_headers(session, installed.seat.user)
    request = _request()

    returned = await _code(client, headers, request)
    assert returned["state"] == "state-1"
    assert returned["iss"] == plugin_sign_in.issuer()
    spend = {
        "grant_type": "authorization_code",
        "code": returned["code"],
        "redirect_uri": REDIRECT,
        "code_verifier": request["_verifier"],
    }

    for wrong in (
        {"code_verifier": secrets.token_urlsafe(32)},
        {"redirect_uri": f"{REDIRECT}/other"},
    ):
        refused = await _spend(client, **{**spend, **wrong})
        assert refused.status_code == 400, wrong
        assert refused.json()["error"] == "invalid_grant", wrong

    response = await _spend(client, **spend)

    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["refresh_token"].startswith("irt_")
    assert jwt.get_unverified_header(body["id_token"])["typ"] == "JWT"
    claims = _claims(body["id_token"])
    assert claims["iss"] == plugin_sign_in.issuer() != "initiative"
    assert claims["nonce"] == "nonce-1"
    member = await ensure_plugin_ref(
        guild_id=installed.guild.id, public_id=CLIENT, user_id=installed.seat.user.id
    )
    # The sign-in, not the person.
    assert claims["sub"] != member
    [community] = claims["communities"]
    assert community["sub"] == member
    assert community["community_name"] == installed.guild.name
    assert community["surface_id"] == "inventory"
    assert community["plugin_install_id"] == installed.plugin.id
    assert community["community_admin"] is True
    community_wide, in_initiative = community["places"]
    assert set(community_wide) == {"permissions"}
    assert in_initiative["initiative_id"] == installed.placed.id
    assert in_initiative["initiative_name"] == installed.placed.name
    assert "initiative_moderator" in in_initiative
    assert "community_ref" not in claims and "initiative_id" not in claims
    assert "email" not in claims and "name" not in claims

    # Spent once.
    again = await _spend(client, **spend)
    assert again.json()["error"] == "invalid_grant"

    renewed = await _spend(
        client, grant_type="refresh_token", refresh_token=body["refresh_token"]
    )
    assert renewed.status_code == 200, renewed.text
    renewed_claims = _claims(renewed.json()["id_token"])
    assert "nonce" not in renewed_claims
    assert renewed_claims["sub"] == claims["sub"]
    # Spent only by its own plug-in.
    unauthenticated = await client.post(
        TOKEN_URL,
        data={"grant_type": "refresh_token", "refresh_token": body["refresh_token"]},
    )
    assert unauthenticated.status_code == 401
    assert unauthenticated.json()["error"] == "invalid_client"

    request = _request()
    returned = await _code(client, headers, request)
    monkeypatch.setattr(rate_limit.limiter, "enabled", True)
    monkeypatch.setattr(rate_limit, "PLUGIN_SIGN_IN_GRANTS", parse("1/minute"))
    rate_limit.limiter.reset()
    held = {
        "grant_type": "authorization_code",
        "code": returned["code"],
        "redirect_uri": REDIRECT,
        "code_verifier": request["_verifier"],
    }

    try:
        unknown = await _spend(
            client, grant_type="refresh_token", refresh_token="irt_never-issued"
        )
        assert unknown.json()["error"] == "invalid_grant"
        held_up = await _spend(client, **held)
        assert held_up.status_code == 429
        assert held_up.json()["error"] == "temporarily_unavailable"

        rate_limit.limiter.reset()
        spent = await _spend(client, **held)
    finally:
        rate_limit.limiter.reset()
        monkeypatch.setattr(rate_limit.limiter, "enabled", False)

    assert spent.status_code == 200, spent.text
    assert "id_token" in spent.json()

    # Signing out of Initiative ends the plug-in's session at its next renewal.
    await auth_sessions.revoke_all_for_user(session, user_id=installed.seat.user.id)
    await session.commit()
    ended = await _spend(
        client, grant_type="refresh_token", refresh_token=body["refresh_token"]
    )
    assert ended.status_code == 400
    assert ended.json()["error"] == "invalid_grant"
