"""An AI assistant's sign-in: it registers, the person allows it on the
authorize page, and its code buys a sign-in of its own that reads as a
personal API key reaching every community, renews by rotation, is listed
beside the person's other sign-ins and ends when revoked."""

from __future__ import annotations

import base64
import hashlib
import secrets
from urllib.parse import parse_qs, urlsplit

import pytest
from httpx2 import AsyncClient
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.core.messages import GuildMessages
from app.models.platform.guild import CommunityRole
from app.services.auth import assistant_sign_in
from app.testing import guild_administration
from app.testing.factories import signed_in_headers

REGISTER_URL = "/api/v1/oauth/register"
REVOKE_URL = "/api/v1/oauth/revoke"
TOKEN_URL = "/api/v1/plugin-platform/oauth/token"
CLIENT_URL = "/api/v1/plugin-platform/oauth/authorize/client"
AUTHORIZE_URL = "/api/v1/plugin-platform/oauth/authorize"
#: A registered return address may carry a query of its own.
CALLBACK = "https://claude.ai/api/mcp/auth_callback?from=initiative"


@pytest.fixture(autouse=True)
def mcp_served(monkeypatch):
    monkeypatch.setattr(settings, "ENABLE_MCP", True)


def _pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(32)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .rstrip(b"=")
        .decode()
    )
    return verifier, challenge


async def test_a_registration_names_where_it_may_return(client: AsyncClient):
    """Return addresses are https anywhere or http on a loopback address; the
    registration is the client id, and a loopback one returns on any port."""
    refused = await client.post(
        REGISTER_URL, json={"redirect_uris": ["http://evil.example.test/cb"]}
    )
    assert refused.status_code == 400
    assert refused.json()["error"] == "invalid_redirect_uri"
    secret = await client.post(
        REGISTER_URL,
        json={
            "redirect_uris": [CALLBACK],
            "token_endpoint_auth_method": "client_secret_basic",
        },
    )
    assert secret.json()["error"] == "invalid_client_metadata"

    local = await client.post(
        REGISTER_URL,
        json={
            "client_name": "Claude Code",
            "redirect_uris": ["http://localhost:4000/cb"],
        },
    )
    assert local.status_code == 201, local.text
    registered = assistant_sign_in.read_client(local.json()["client_id"])
    assert registered is not None and registered.name == "Claude Code"
    assert (
        registered.redirect_for("http://localhost:5123/cb")
        == "http://localhost:5123/cb"
    )
    assert registered.redirect_for("http://localhost:5123/other") is None
    assert registered.redirect_for("https://localhost:5123/cb") is None


async def test_an_assistant_signs_in_as_a_key_to_the_whole_account(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """The page names the assistant and where it returns; the code is spent
    once with its verifier; the sign-in reaches communities as a key does,
    held to their AI rules, never the account's own settings; it renews only
    as itself, is listed by name, and ends when revoked."""
    person = await acting_user(guild_role=CommunityRole.superadmin)
    browser = await signed_in_headers(session, person.user)
    registered = await client.post(
        REGISTER_URL, json={"client_name": "Claude", "redirect_uris": [CALLBACK]}
    )
    client_id = registered.json()["client_id"]
    verifier, challenge = _pkce()
    request = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": CALLBACK,
        "state": "state-1",
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "resource": assistant_sign_in.mcp_resource(),
    }

    asking = await client.get(CLIENT_URL, params=request)
    assert asking.status_code == 200, asking.text
    assert asking.json()["assistant"] is True
    assert asking.json()["name"] == "Claude"
    assert asking.json()["return_host"] == "claude.ai"
    assert asking.json()["refusal_redirect"] is None

    allowed = await client.post(AUTHORIZE_URL, json=request, headers=browser)
    assert allowed.status_code == 200, allowed.text
    returned = parse_qs(urlsplit(allowed.json()["redirect_to"]).query)
    assert returned["from"] == ["initiative"]
    code = returned["code"][0]
    spend = {
        "grant_type": "authorization_code",
        "client_id": client_id,
        "code": code,
        "redirect_uri": CALLBACK,
        "code_verifier": verifier,
    }

    wrong = await client.post(TOKEN_URL, data={**spend, "code_verifier": _pkce()[0]})
    assert wrong.json()["error"] == "invalid_grant"
    # A wrong answer spends the code.
    spent = await client.post(TOKEN_URL, data=spend)
    assert spent.json()["error"] == "invalid_grant"

    verifier, challenge = _pkce()
    allowed = await client.post(
        AUTHORIZE_URL, json={**request, "code_challenge": challenge}, headers=browser
    )
    code = parse_qs(urlsplit(allowed.json()["redirect_to"]).query)["code"][0]
    issued = await client.post(
        TOKEN_URL, data={**spend, "code": code, "code_verifier": verifier}
    )
    assert issued.status_code == 200, issued.text
    tokens = issued.json()
    assistant = {"Authorization": f"Bearer {tokens['access_token']}"}

    communities = await client.get("/api/v1/communities", headers=assistant)
    assert communities.status_code == 200, communities.text
    assert [c["id"] for c in communities.json()["items"]] == [person.guild.id]
    await guild_administration(session, person.guild, auth_options=["restrictions"])
    off = await client.patch(
        f"/api/v1/communities/{person.guild.id}/auth-settings",
        headers=person.headers,
        json={"allow_ai": False},
    )
    assert off.status_code == 200, off.text
    refused = await client.get(person.g("/initiatives"), headers=assistant)
    assert refused.status_code == 403
    assert refused.json()["code"] == GuildMessages.COMMUNITY_AI_REFUSED
    own_sessions = await client.get("/api/v1/auth/sessions", headers=assistant)
    assert own_sessions.status_code == 403

    listed = await client.get("/api/v1/auth/sessions", headers=browser)
    assert [
        (s["label"], s["kind"])
        for s in listed.json()["items"]
        if s["kind"] == "assistant"
    ] == [("Claude", "assistant")]

    # Never renewed as a browser's sign-in.
    as_browser = await client.post(
        "/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]}
    )
    assert as_browser.status_code == 401
    renewed = await client.post(
        TOKEN_URL,
        data={
            "grant_type": "refresh_token",
            "client_id": client_id,
            "refresh_token": tokens["refresh_token"],
        },
    )
    assert renewed.status_code == 200, renewed.text
    renewal = renewed.json()["refresh_token"]

    await client.post(REVOKE_URL, data={"token": renewal, "client_id": client_id})
    ended = await client.post(
        TOKEN_URL,
        data={
            "grant_type": "refresh_token",
            "client_id": client_id,
            "refresh_token": renewal,
        },
    )
    assert ended.json()["error"] == "invalid_grant"
