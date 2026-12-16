"""CRUD tests for the login provider registry owner endpoints."""

import json

from httpx2 import AsyncClient
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.audit_events import AuditEventType
from app.core.encryption import SALT_OIDC_CLIENT_SECRET, decrypt_field
from app.db.request_context import Unattributed
from app.db.session import set_rls_context
from app.models.platform.auth_provider import AuthProvider
from app.models.platform.auth_provider_secret import AuthProviderSecret
from app.models.platform.federated_identity import FederatedIdentity
from app.models.platform.user import UserRole
from app.models.tenant.claim_rule_initiative import ClaimRuleInitiative
from app.models.tenant.initiative import InitiativeMember
from app.testing import emitted, route_session_to_guild
from app.testing.factories import (
    create_auth_provider,
    create_claim_rule,
    create_federated_identity,
    create_guild,
    create_initiative,
    create_initiative_member,
    create_user,
    get_auth_headers,
)

BASE = "/api/v1/settings/auth/providers"

_VALID_CREATE = {
    "slug": "corp",
    "display_name": "Corp SSO",
    "issuer": "https://idp.example.com",
    "client_id": "client-123",
    "client_secret": "s3cret-value",
}


async def _owner_headers(session: AsyncSession) -> dict[str, str]:
    owner = await create_user(session, role=UserRole.owner)
    return get_auth_headers(owner)


async def test_owner_creates_provider_secret_write_only(
    client: AsyncClient, session: AsyncSession, capfd
):
    """The secret is stored, never returned, and never written to the audit
    record, which names every field the row was born with and carries a value
    only for those whose type rules out a secret. A taken slug conflicts, a
    non-https issuer is refused, and a slug, which forms the login URLs, is
    lowercase alphanumerics and inner dashes only. An enabled provider is
    offered by the public login-page listing; a disabled one is not."""
    owner = await create_user(session, role=UserRole.owner)
    owner_id = owner.id
    headers = get_auth_headers(owner)
    capfd.readouterr()
    response = await client.post(BASE, headers=headers, json=_VALID_CREATE)

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["slug"] == "corp"
    assert body["secret_set"] is True
    # Too short to spare any of its end.
    assert body["secret_hint"] is None
    # What the operator registers with their IdP, following the slug.
    assert body["callback_url"].endswith("/api/v1/auth/corp/callback")
    assert "client_secret" not in body
    assert "s3cret-value" not in response.text

    rows = emitted(capfd, AuditEventType.AUTH_PROVIDER_CREATED)
    assert [(r["actor_user_id"], r["target"]) for r in rows] == [
        (owner_id, {"type": "auth_provider", "id": body["id"]})
    ]
    detail = rows[0]["detail"]
    assert detail["secret_set"] is True
    assert {"display_name", "issuer", "client_id", "enabled"} <= set(detail["changed"])
    assert detail["values"]["enabled"] == {"from": None, "to": True}
    assert "display_name" not in detail["values"]
    written = json.dumps(rows[0])
    assert "s3cret-value" not in written
    assert _VALID_CREATE["issuer"] not in written

    row = (
        await session.exec(select(AuthProvider).where(AuthProvider.slug == "corp"))
    ).one()
    secret = await session.get(AuthProviderSecret, row.id)
    assert decrypt_field(secret.client_secret_encrypted, SALT_OIDC_CLIENT_SECRET) == (
        "s3cret-value"
    )

    response = await client.post(BASE, headers=headers, json=_VALID_CREATE)
    assert response.status_code == 409
    assert response.json()["code"] == "AUTH_PROVIDER_SLUG_TAKEN"

    for refused in (
        {"slug": "other", "issuer": "http://idp.example.com"},
        {"slug": "corp-"},
        {"slug": "-corp"},
        {"slug": "Corp"},
        {"slug": "a" * 65},
    ):
        response = await client.post(
            BASE, headers=headers, json={**_VALID_CREATE, **refused}
        )
        assert response.status_code == 422, refused

    await client.post(
        BASE,
        headers=headers,
        json={**_VALID_CREATE, "slug": "dark", "enabled": False},
    )
    listing = await client.get("/api/v1/auth/providers")
    slugs = [p["slug"] for p in listing.json()["providers"]]
    assert "corp" in slugs
    assert "dark" not in slugs


async def test_non_owner_tiers_are_refused(
    client: AsyncClient, session: AsyncSession, capfd
):
    """config.manage is owner-only; every verb refuses lower tiers, and a
    refusal records nothing."""
    provider = await create_auth_provider(session)
    for role in (UserRole.member, UserRole.operator):
        headers = get_auth_headers(await create_user(session, role=role))
        capfd.readouterr()

        assert (await client.get(BASE, headers=headers)).status_code == 403
        assert (
            await client.post(BASE, headers=headers, json=_VALID_CREATE)
        ).status_code == 403
        assert (
            await client.patch(
                f"{BASE}/{provider.id}", headers=headers, json={"display_name": "X"}
            )
        ).status_code == 403
        assert (
            await client.delete(f"{BASE}/{provider.id}", headers=headers)
        ).status_code == 403
        written = [r["event_type"] for r in emitted(capfd)]
        assert [e for e in written if e.startswith("auth_provider.")] == [], role


async def test_a_providers_address_is_fixed_for_its_lifetime(
    client: AsyncClient, session: AsyncSession, capfd
):
    """The callback URL follows the slug and a slug never changes, so the
    address an operator registers with their IdP is good for as long as the
    provider is — which is what makes showing it worth doing. ``oidc`` is the
    slug the pre-generalization callback URL resolves to, and that is all it
    is: it edits and deletes like any other, and its deletion is recorded with
    the kind it was."""
    owner = await create_user(session, role=UserRole.owner)
    owner_id = owner.id
    headers = get_auth_headers(owner)
    row = await create_auth_provider(session, slug="corp")
    row_id = row.id
    platform_row = await create_auth_provider(session, slug="oidc")
    platform_id = platform_row.id

    async def _listed() -> dict[int, dict]:
        return {
            e["id"]: e
            for e in (await client.get(BASE, headers=headers)).json()["items"]
        }

    before = (await _listed())[row_id]["callback_url"]
    await client.patch(
        f"{BASE}/{row_id}",
        headers=headers,
        json={"display_name": "Renamed", "slug": "acme"},
    )
    after = (await _listed())[row_id]
    assert after["display_name"] == "Renamed"
    assert after["slug"] == "corp"
    assert after["callback_url"] == before

    update = await client.patch(
        f"{BASE}/{platform_id}", headers=headers, json={"display_name": "X"}
    )
    assert update.status_code == 200, update.text
    assert update.json()["display_name"] == "X"
    # The address an install has already registered with its IdP.
    assert (await _listed())[platform_id]["callback_url"].endswith(
        "/api/v1/auth/oidc/callback"
    )

    capfd.readouterr()
    assert (
        await client.delete(f"{BASE}/{platform_id}", headers=headers)
    ).status_code == 204
    rows = emitted(capfd, AuditEventType.AUTH_PROVIDER_DELETED)
    assert [(r["actor_user_id"], r["target"], r["detail"]) for r in rows] == [
        (owner_id, {"type": "auth_provider", "id": platform_id}, {"kind": "oidc"})
    ]


async def test_update_secret_semantics(
    client: AsyncClient, session: AsyncSession, capfd
):
    """client_secret: absent = keep, empty = clear, value = replace. Each
    edit is recorded with what moved and whether the secret did, never its
    value; an edit that changes nothing records nothing. An explicit null on
    issuer/client_id/display_name/enabled would leave an enabled provider the
    login flow refuses, so the schema rejects it."""
    owner = await create_user(session, role=UserRole.owner)
    owner_id = owner.id
    headers = get_auth_headers(owner)
    created = await client.post(BASE, headers=headers, json=_VALID_CREATE)
    provider_id = created.json()["id"]
    capfd.readouterr()

    same = await client.patch(
        f"{BASE}/{provider_id}",
        headers=headers,
        json={"display_name": "Corp SSO", "enabled": True},
    )
    assert same.status_code == 200, same.text
    assert emitted(capfd, AuditEventType.AUTH_PROVIDER_UPDATED) == []

    kept = await client.patch(
        f"{BASE}/{provider_id}", headers=headers, json={"display_name": "Renamed"}
    )
    assert kept.status_code == 200
    assert kept.json()["display_name"] == "Renamed"
    assert kept.json()["secret_set"] is True

    replaced = await client.patch(
        f"{BASE}/{provider_id}",
        headers=headers,
        json={"enabled": False, "client_secret": "rotated-0123456789abcd"},
    )
    assert replaced.json()["secret_set"] is True
    assert replaced.json()["secret_hint"] == "••••••••abcd"
    rows = emitted(capfd, AuditEventType.AUTH_PROVIDER_UPDATED)
    assert [(r["actor_user_id"], r["target"]["id"]) for r in rows] == [
        (owner_id, provider_id),
        (owner_id, provider_id),
    ]
    assert rows[0]["detail"]["changed"] == ["display_name"]
    assert rows[1]["detail"]["changed"] == ["enabled"]
    assert rows[1]["detail"]["values"]["enabled"] == {"from": True, "to": False}
    assert rows[1]["detail"]["secret_changed"] is True
    assert "rotated-0123456789abcd" not in json.dumps(rows)
    row_id = replaced.json()["id"]
    secret = await session.get(AuthProviderSecret, row_id)
    await session.refresh(secret)
    assert (
        decrypt_field(secret.client_secret_encrypted, SALT_OIDC_CLIENT_SECRET)
        == "rotated-0123456789abcd"
    )

    cleared = await client.patch(
        f"{BASE}/{provider_id}", headers=headers, json={"client_secret": ""}
    )
    assert cleared.json()["secret_set"] is False
    # Clearing removes the companion row rather than leaving an empty one.
    session.expire_all()
    assert await session.get(AuthProviderSecret, provider_id) is None

    for field_name in ("issuer", "client_id", "display_name", "enabled"):
        response = await client.patch(
            f"{BASE}/{provider_id}", headers=headers, json={field_name: None}
        )
        assert response.status_code == 422, field_name


async def test_delete_cascades_identity_links(
    client: AsyncClient, session: AsyncSession
):
    headers = await _owner_headers(session)
    provider = await create_auth_provider(session, slug="corp")
    user = await create_user(session)
    await create_federated_identity(session, user, provider=provider)
    guild = await create_guild(session, creator=user)
    initiative = await create_initiative(session, guild, user)
    member = await create_initiative_member(
        session, initiative, await create_user(session)
    )
    member.oidc_provider_id = provider.id
    session.add(member)
    await session.commit()
    rule = await create_claim_rule(
        session,
        provider=provider,
        guild=guild,
        initiative=initiative,
        initiative_role_id=member.role_id,
    )
    await set_rls_context(session, Unattributed())
    provider_id, user_id, guild_id = provider.id, user.id, guild.id
    managed = (member.initiative_id, member.user_id)
    rule_id = rule.id

    response = await client.delete(f"{BASE}/{provider_id}", headers=headers)
    assert response.status_code == 204

    session.expire_all()
    assert (
        await session.exec(select(AuthProvider).where(AuthProvider.slug == "corp"))
    ).one_or_none() is None
    identities = (
        await session.exec(
            select(FederatedIdentity).where(FederatedIdentity.user_id == user_id)
        )
    ).all()
    assert identities == []
    # The initiative membership the provider managed is released in the
    # guild's schema.
    await route_session_to_guild(session, guild_id)
    released = (
        await session.exec(
            select(InitiativeMember.oidc_provider_id).where(
                InitiativeMember.initiative_id == managed[0],
                InitiativeMember.user_id == managed[1],
            )
        )
    ).one()
    assert released is None
    # Its rules go with it, and so does the initiative one placed people in.
    assert await session.get(ClaimRuleInitiative, (rule_id, 0)) is None


async def test_delete_refused_while_the_provider_is_an_accounts_only_way_in(
    client: AsyncClient, session: AsyncSession
):
    """An account with no password, linked only to this provider, holds it as
    its only credential, so the delete is refused and the provider stays. A
    hash no scheme accepts is not a password (the 0152 downgrade writes
    ``'!'`` into rows that had none). A second enabled link is another way in,
    so the provider is free to go; a disabled provider cannot serve a login,
    so a link to one is not. The platform login has always needed a stored
    client secret — PKCE-only is a guild-provider affordance — so the platform
    row is a real alternative only once it carries one."""
    from app.services.auth import provider_registry
    from app.services.auth.platform_provider import PLATFORM_OIDC_SLUG

    headers = await _owner_headers(session)
    spare = await create_auth_provider(session, slug="spare")
    dormant = await create_auth_provider(session, slug="dormant", enabled=False)
    platform = await create_auth_provider(session, slug=PLATFORM_OIDC_SLUG)

    async def _delete(slug: str, *, hashed_password=None, also=None) -> int:
        provider = await create_auth_provider(session, slug=slug)
        user = await create_user(session, hashed_password=hashed_password)
        await create_federated_identity(session, user, provider=provider)
        if also is not None:
            await create_federated_identity(session, user, provider=also)
        provider_id = provider.id
        response = await client.delete(f"{BASE}/{provider_id}", headers=headers)
        kept = (
            await session.exec(
                select(AuthProvider.id).where(AuthProvider.id == provider_id)
            )
        ).one_or_none() is not None
        if response.status_code == 409:
            assert response.json()["code"] == "AUTH_PROVIDER_SOLE_CREDENTIAL"
        assert kept is (response.status_code == 409), slug
        return response.status_code

    assert await _delete("sole") == 409
    assert await _delete("marked", hashed_password="!") == 409
    assert await _delete("beside-spare", also=spare) == 204
    assert await _delete("beside-dormant", also=dormant) == 409
    assert await _delete("beside-secretless", also=platform) == 409

    await provider_registry.set_provider_secret(session, platform.id, "s3cret")
    await session.commit()
    assert await _delete("beside-platform", also=platform) == 204
