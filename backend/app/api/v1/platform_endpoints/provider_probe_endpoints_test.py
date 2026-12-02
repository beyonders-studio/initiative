"""Who may look a provider up, and what the answer carries.

The looking-up itself is covered in ``app/services/auth/provider_probe_test.py``;
these are the gate and the shape of the response. Only the operator reaches
this surface — a community connects to a provider rather than describing one,
so it names no address to look up.
"""

import pytest
from httpx2 import AsyncClient
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.messages import AuthProviderMessages
from app.models.platform.user import UserRole
from app.services.auth import provider_probe
from app.testing.factories import (
    create_auth_provider,
    create_user,
    get_auth_headers,
)
from app.testing.oidc import ISSUER, FakeIdp

OPERATOR_BASE = "/api/v1/settings/auth/providers"


@pytest.fixture
def fake_idp(monkeypatch: pytest.MonkeyPatch) -> FakeIdp:
    """Point the probe's own discovery client at a fake provider.

    Patched at ``fresh_discovery``, which is where the service builds it, so
    the endpoints are exercised exactly as they ship.
    """
    idp = FakeIdp()
    monkeypatch.setattr(
        provider_probe,
        "fresh_discovery",
        lambda **_: provider_probe.OidcDiscovery(
            cache_ttl_seconds=0, client_factory=idp.client_factory()
        ),
    )
    return idp


async def _owner_headers(session: AsyncSession) -> dict[str, str]:
    owner = await create_user(session, role=UserRole.owner)
    return get_auth_headers(owner)


# ── The operator's registry ────────────────────────────────────────────────


async def test_discover_reports_what_the_address_offers(
    client: AsyncClient, session: AsyncSession, fake_idp: FakeIdp
):
    """Only a config manager may look an address up. A non-https address is
    turned away at the schema, the same rule the issuer field already holds,
    and a mismatch is reported as a code."""
    for role in (UserRole.member, UserRole.operator):
        user = await create_user(session, role=role)
        response = await client.post(
            f"{OPERATOR_BASE}/discover",
            headers=get_auth_headers(user),
            json={"issuer": ISSUER},
        )
        assert response.status_code == 403, (role, response.text)

    headers = await _owner_headers(session)

    response = await client.post(
        f"{OPERATOR_BASE}/discover",
        headers=headers,
        json={"issuer": "http://idp.example.com"},
    )
    assert response.status_code == 422, response.text

    fake_idp.discovery_doc["scopes_supported"] = ["openid", "email", "groups"]
    fake_idp.discovery_doc["claims_supported"] = ["sub", "groups"]
    response = await client.post(
        f"{OPERATOR_BASE}/discover", headers=headers, json={"issuer": ISSUER}
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True
    assert body["error_code"] is None
    assert body["issuer"] == ISSUER
    assert body["authorization_endpoint"] == f"{ISSUER}/authorize"
    assert body["token_endpoint"] == f"{ISSUER}/token"
    assert body["jwks_uri"] == f"{ISSUER}/jwks"
    assert body["signing_algs"] == ["RS256", "ES256"]
    assert body["scopes_supported"] == ["openid", "email", "groups"]
    assert body["claims_supported"] == ["sub", "groups"]
    # Computed from the deployment's own APP_URL, because it has to match the
    # finished provider's callback exactly at the far end.
    assert body["callback_url_template"].endswith("/auth/{slug}/callback")

    fake_idp.discovery_doc["issuer"] = "https://somewhere-else.example.com"
    response = await client.post(
        f"{OPERATOR_BASE}/discover", headers=headers, json={"issuer": ISSUER}
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is False
    assert body["error_code"] == AuthProviderMessages.DISCOVERY_ISSUER_MISMATCH
    # The address it actually named is not handed back.
    assert body["issuer"] is None


async def test_test_uses_the_stored_issuer(
    client: AsyncClient, session: AsyncSession, fake_idp: FakeIdp
):
    """A provider that is not there is a 404."""
    headers = await _owner_headers(session)

    response = await client.post(f"{OPERATOR_BASE}/9999/test", headers=headers)

    assert response.status_code == 404, response.text
    assert response.json()["detail"] == AuthProviderMessages.NOT_FOUND

    provider = await create_auth_provider(session, slug="corp")

    response = await client.post(f"{OPERATOR_BASE}/{provider.id}/test", headers=headers)

    assert response.status_code == 200, response.text
    assert response.json()["ok"] is True
    # A provider listing nothing costs only the suggestions.
    assert response.json()["scopes_supported"] == []
    assert response.json()["claims_supported"] == []
    assert fake_idp.calls.count("/.well-known/openid-configuration") == 1
