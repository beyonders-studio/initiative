"""One installed plug-in calling another through Initiative.

The caller holds ``plugins:<target>`` and calls
``POST /plugin-platform/plugins/{public_id}/endpoints/{endpoint_id}`` on its own
installation or member token. Initiative checks the call and makes it with a
context token naming the caller, the actor and, for a member, the target's own
reference for them.

The seam these tests stub is ``plugin_data._read_body``, where the call leaves for
the plug-in called; everything above it runs for real.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import httpx2
import jwt
import pytest
from httpx2 import AsyncClient
from sqlalchemy import delete
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.audit_events import AuditEventType
from app.core.config import settings
from app.core.messages import PluginDataMessages, PluginHubMessages
from app.core.plugin_access_token import seal_install_token
from app.models.platform.guild import CommunityRole, GuildMembership
from app.models.tenant.guild_plugin import GuildPlugin
from app.models.tenant.guild_plugin_user_connection import GuildPluginUserConnection
from app.models.tenant.initiative import InitiativeRule
from app.models.tenant.plugin_member_consent import PluginMemberConsent
from app.models.tenant.plugin_placement import PluginPlacement
from app.services.marketplace import plugin_data as plugin_data_service
from app.services.marketplace.context_jwt_test import _PRIVATE_PEM
from app.services.marketplace.plugin_refs import ensure_plugin_ref
from app.services.tenant.initiatives import get_member_role
from app.services.tenant.plugin_connection_flows import TokenSet, seal_tokens
from app.testing import (
    create_guild_plugin,
    create_plugin_service_registration,
    create_plugin_user_connection,
    emitted,
    route_as,
    route_session_to_guild,
)
from app.testing.fake_vendor import API_HOST, FakeVendor, declarative_plugin
from app.testing.plugin_clients import CLIENT, InstalledPlugin, install_plugin

TARGET = "tests.github"
TARGET_UID = "TESTGTHB000001"
TARGET_BASE = "http://127.0.0.1:9200"
PLUGINS_SCOPE = f"plugins:{TARGET}"
PURPOSE = "node-1"

#: A read either actor may call, the community's and a member's connection
#: either satisfying it.
ISSUES = f"plugin.{TARGET}.issues"
#: A write only a member may call.
COMMENT = f"plugin.{TARGET}.comment"
#: A write the community may call.
OPEN_ISSUE = f"plugin.{TARGET}.open_issue"
#: A read that is not part of the public surface.
PRIVATE = f"plugin.{TARGET}.private"
#: Long after any test ends, as a stored token's expiry.
_LATER = 4102444800


def _url(endpoint_id: str, public_id: str = TARGET) -> str:
    return f"/api/v1/plugin-platform/plugins/{public_id}/endpoints/{endpoint_id}"


def _target_definition() -> dict[str, Any]:
    return {
        "plugin_kind": "service",
        "service": {"public_id": TARGET, "protocol": 1},
        "features": ["endpoints"],
        "connections": [
            {
                "id": "workspace",
                "scope": "static",
                "label": {"en": "Workspace"},
                "fields": [
                    {
                        "key": "org",
                        "type": "string",
                        "label": {"en": "Org"},
                        "required": True,
                    }
                ],
            },
            {
                "id": "account",
                "scope": "interactive",
                "label": {"en": "Account"},
                "fields": [{"key": "login", "type": "string", "label": {"en": "L"}}],
            },
        ],
        "endpoints": [
            {
                "id": ISSUES,
                "direction": "read",
                "public": True,
                "actors": ["installation", "member"],
                "requires": {"any_of": ["workspace", "account"]},
                "params": [{"key": "repo", "type": "string", "label": {"en": "R"}}],
                "cache_ttl_seconds": 60,
            },
            {
                "id": COMMENT,
                "direction": "write",
                "public": True,
                "actors": ["member"],
                "params": [{"key": "body", "type": "string", "label": {"en": "B"}}],
            },
            {
                "id": OPEN_ISSUE,
                "direction": "write",
                "public": True,
                "actors": ["installation"],
            },
            {
                "id": PRIVATE,
                "direction": "read",
                "actors": ["installation"],
            },
        ],
    }


@pytest.fixture(autouse=True)
def _signing_key(monkeypatch):
    monkeypatch.setattr(
        settings, "PLUGIN_PLATFORM_SIGNING_PRIVATE_KEY_PEM", _PRIVATE_PEM
    )
    monkeypatch.setattr(settings, "PLUGIN_PLATFORM_SIGNING_KEY_ID", "plugin-platform-1")


@pytest.fixture(autouse=True)
def _clean_cache():
    plugin_data_service.clear_plugin_data_cache()
    plugin_data_service._inflight.clear()
    yield
    plugin_data_service.clear_plugin_data_cache()
    plugin_data_service._inflight.clear()


@pytest.fixture
def upstream(monkeypatch):
    """Stand in for the plug-in called, recording every request it receives."""

    class Recorder:
        def __init__(self) -> None:
            self.calls: list[httpx2.Request] = []

        def claims(self, index: int = -1) -> dict[str, Any]:
            header = self.calls[index].headers["Authorization"]
            return jwt.decode(
                header.removeprefix("Bearer "),
                options={"verify_signature": False},
                algorithms=["EdDSA"],
            )

    recorder = Recorder()

    async def _fake_read_body(request, *, transport=None):
        recorder.calls.append(request)
        return {"endpoint": "x", "actor": "installation", "result": {"number": 7}}

    monkeypatch.setattr(plugin_data_service, "_read_body", _fake_read_body)
    return recorder


async def _hub(
    session: AsyncSession,
    acting_user,
    role_session,
    *,
    declarative: bool = False,
    definition: dict[str, Any] | None = None,
) -> tuple[InstalledPlugin, GuildPlugin]:
    """A caller granted ``plugins:tests.github``, and the target installed in
    the same community, placed where the caller is, where its members' role
    uses it. A ``declarative`` target is called by Initiative itself, on the
    community's stored token."""
    installed = await install_plugin(
        session,
        acting_user,
        role_session,
        granted=[PLUGINS_SCOPE],
        requested=[PLUGINS_SCOPE, "files:read"],
    )
    if declarative:
        await create_plugin_service_registration(
            session,
            public_id=TARGET,
            listing_uid=TARGET_UID,
            base_url=None,
            allowed_origins=[],
            jwks={},
            kind="declarative",
        )
    else:
        await create_plugin_service_registration(
            session, public_id=TARGET, listing_uid=TARGET_UID, base_url=TARGET_BASE
        )
    config, secrets = seal_tokens(
        TokenSet(access_token="gho_community", expires_at=_LATER),
        config={"owner": "acme"},
        secrets={},
    )
    target = await create_guild_plugin(
        session,
        installed.guild,
        installed.seat.user,
        definition=definition
        or (declarative_plugin(TARGET) if declarative else _target_definition()),
        listing_uid=TARGET_UID,
        name="GitHub",
        **(
            {"config": {"workspace": config}, "secrets": {"workspace": secrets}}
            if declarative
            else {
                "config": {"workspace": {"org": "acme"}},
                "connection_refs": {"workspace": "gcr_workspace"},
            }
        ),
    )
    await route_session_to_guild(session, installed.guild.id)
    session.add(
        PluginPlacement(install_id=target.id, initiative_id=installed.placed.id)
    )
    await _hold(session, installed, target, "use")
    return installed, target


async def _hold(
    session: AsyncSession, installed, target, permission: str, *, enabled=True
) -> None:
    """The placed initiative's member role's answer for one of the target's
    permissions."""
    await route_session_to_guild(session, installed.guild.id)
    role = await get_member_role(session, initiative_id=installed.placed.id)
    assert role is not None
    rule = (
        await session.exec(
            select(InitiativeRule).where(
                InitiativeRule.initiative_role_id == role.id,
                InitiativeRule.install_id == target.id,
                InitiativeRule.key == permission,
            )
        )
    ).first() or InitiativeRule(
        initiative_id=installed.placed.id,
        initiative_role_id=role.id,
        install_id=target.id,
        key=permission,
        enabled=enabled,
    )
    rule.enabled = enabled
    session.add(rule)
    await session.commit()


def _installation_headers(
    installed: InstalledPlugin,
    scopes: tuple[str, ...] = (PLUGINS_SCOPE,),
    initiative_id: int | None = None,
) -> dict[str, str]:
    token, _exp = seal_install_token(
        guild_id=installed.guild.id,
        install_id=installed.plugin.id,
        client_id=CLIENT,
        scopes=frozenset(scopes),
        initiative_id=initiative_id,
    )
    return {"Authorization": f"Bearer {token}"}


async def _member(
    session: AsyncSession,
    acting_user,
    installed: InstalledPlugin,
    *,
    access: str = "read_write",
):
    """A member of the placed initiative who let the caller act as them."""
    member = await acting_user(
        guild_role=CommunityRole.member,
        guild=installed.guild,
        initiative=installed.placed,
        initiative_role="member",
    )
    await route_session_to_guild(session, installed.guild.id)
    session.add(
        PluginMemberConsent(
            install_id=installed.plugin.id,
            user_id=member.user.id,
            purpose=PURPOSE,
            label="Comment as you",
            requested_access="read_write",
            granted_access=access,
            granted_at=datetime.now(UTC),
        )
    )
    await session.commit()
    return member


def _member_headers(installed: InstalledPlugin, member) -> dict[str, str]:
    token, _exp = seal_install_token(
        guild_id=installed.guild.id,
        install_id=installed.plugin.id,
        client_id=CLIENT,
        scopes=frozenset({PLUGINS_SCOPE}),
        initiative_id=None,
        user_id=member.user.id,
        purpose=PURPOSE,
    )
    return {"Authorization": f"Bearer {token}"}


async def _connect(session: AsyncSession, installed, target, member) -> None:
    """The member's own account on the target."""
    config, secrets = seal_tokens(
        TokenSet(access_token="gho_member", expires_at=_LATER),
        config={"login": "alice"},
        secrets={},
    )
    await create_plugin_user_connection(
        session,
        target,
        member.user,
        connection_id="account",
        connection_ref="cr_member_account",
        config=config,
        secrets=secrets,
    )


# ---------------------------------------------------------------------------
# The call
# ---------------------------------------------------------------------------


async def test_an_installation_call_is_checked_made_and_audited(
    client: AsyncClient,
    session: AsyncSession,
    acting_user,
    role_session,
    upstream,
    capfd,
):
    """A call the hub will not make never reaches the plug-in called: a token
    without the scope, an endpoint that is not public or is for members alone,
    an undeclared parameter; a target not placed in the initiative the token is
    narrowed to, or not installed; and a scope the seat took back, though the
    token still carries it. One it makes names the caller and passes the
    answer back, and every call is written to the audit stream without its
    params."""
    installed, target = await _hub(session, acting_user, role_session)
    headers = _installation_headers(installed)
    narrowed = _installation_headers(installed, initiative_id=installed.placed.id)

    async def refused(endpoint: str, params, headers, status: int, detail: str):
        response = await client.post(
            _url(endpoint), json={"params": params}, headers=headers
        )
        assert response.status_code == status, (endpoint, response.text)
        assert response.json()["code"] == detail

    await refused(
        ISSUES,
        {},
        _installation_headers(installed, ("files:read",)),
        403,
        PluginHubMessages.INSUFFICIENT_SCOPE,
    )
    await refused(PRIVATE, {}, headers, 403, PluginHubMessages.ENDPOINT_NOT_PUBLIC)
    await refused(
        COMMENT, {"body": "Done"}, headers, 403, PluginHubMessages.ACTOR_NOT_SUPPORTED
    )
    await refused(
        ISSUES, {"nope": "x"}, headers, 400, PluginDataMessages.INVALID_PARAMS
    )
    assert upstream.calls == []

    response = await client.post(
        _url(ISSUES), json={"params": {"repo": "acme/web"}}, headers=headers
    )

    assert response.status_code == 200, response.text
    assert response.json() == {
        "endpoint": "x",
        "actor": "installation",
        "result": {"number": 7},
    }
    (request,) = upstream.calls
    assert str(request.url) == f"{TARGET_BASE}/v1/endpoints"
    claims = upstream.claims()
    assert claims["aud"] == f"initiative-plugin:{TARGET}"
    assert claims["plugin_install_id"] == target.id
    assert claims["endpoint_id"] == ISSUES
    assert claims["act"] == {"sub": CLIENT}
    assert claims["actor"] == "installation"
    assert "member" not in claims
    assert "initiative_id" not in claims
    # The community's handle only.
    assert claims["connection_refs"] == {"workspace": "gcr_workspace"}

    # Narrowed to the initiative the target is placed in; a write is not cached.
    for _ in range(2):
        written = await client.post(_url(OPEN_ISSUE), json={}, headers=narrowed)
        assert written.status_code == 200, written.text
    assert len(upstream.calls) == 3
    assert upstream.claims()["initiative_id"] == installed.placed.id

    capfd.readouterr()
    await client.post(
        _url(ISSUES), json={"params": {"repo": "secret-repo-name"}}, headers=headers
    )
    await client.post(_url(PRIVATE), json={}, headers=headers)
    answered, refusal = emitted(capfd, AuditEventType.PLUGIN_HUB_CALL)
    assert answered["guild_id"] == installed.guild.id
    assert answered["detail"] == {
        "caller": CLIENT,
        "target": TARGET,
        "endpoint": ISSUES,
        "actor": "installation",
        "outcome": "ok",
        "direction": "read",
    }
    assert refusal["detail"]["outcome"] == PluginHubMessages.ENDPOINT_NOT_PUBLIC
    assert "secret-repo-name" not in str(answered)
    made = len(upstream.calls)

    await route_session_to_guild(session, installed.guild.id)
    await session.exec(
        delete(PluginPlacement).where(col(PluginPlacement.install_id) == target.id)
    )
    await session.commit()
    await refused(OPEN_ISSUE, {}, narrowed, 403, PluginHubMessages.TARGET_NOT_PLACED)

    await session.delete(await session.get(GuildPlugin, target.id))
    await session.commit()
    await refused(ISSUES, {}, headers, 404, PluginHubMessages.TARGET_NOT_INSTALLED)

    s = await role_session("app_user")
    await route_as(s, user_id=installed.seat.user.id, guild_id=installed.guild.id)
    row = (
        await s.exec(select(GuildPlugin).where(GuildPlugin.id == installed.plugin.id))
    ).one()
    row.granted_scopes = ["files:read"]
    s.add(row)
    await s.commit()
    await refused(ISSUES, {}, headers, 403, PluginHubMessages.INSUFFICIENT_SCOPE)
    assert len(upstream.calls) == made


async def test_a_caller_reads_the_steps_of_the_plugins_it_may_call(
    client: AsyncClient, session: AsyncSession, acting_user, role_session
):
    """The steps come with the endpoints they use, and none of how Initiative
    makes the call. They are answered as a call would be: not without the
    scope, not where the plug-in isn't placed, and not once it is switched
    off. An answer that still stands is a 304."""
    definition = _target_definition()
    definition["automations"] = {
        "steps": [
            {
                "endpoint": ISSUES,
                "label": {"en": "Find issues"},
                "fields": [{"key": "repo"}],
            }
        ]
    }
    definition["endpoints"][0]["params"][0]["options_from"] = {
        "endpoint": PRIVATE,
        "key": "names",
    }
    definition["endpoints"][0]["request"] = {"method": "GET", "url": '"secret"'}
    installed, target = await _hub(
        session, acting_user, role_session, definition=definition
    )
    url = "/api/v1/plugin-platform/automations"
    headers = _installation_headers(installed)

    async def answered(headers) -> list[dict[str, Any]]:
        response = await client.get(url, headers=headers)
        assert response.status_code == 200, response.text
        return response.json()["items"]

    response = await client.get(url, headers=headers)
    [item] = response.json()["items"]
    assert item["public_id"] == TARGET
    assert item["version"] == target.listing_version
    assert item["automations"] == definition["automations"]
    assert [endpoint["id"] for endpoint in item["endpoints"]] == [ISSUES, PRIVATE]
    assert set(item["endpoints"][0]) == {"id", "direction", "params", "actors"}

    known = {**headers, "If-None-Match": f"W/{response.headers['etag']}"}
    assert (await client.get(url, headers=known)).status_code == 304

    placed = _installation_headers(installed, initiative_id=installed.placed.id)
    assert len(await answered(placed)) == 1
    assert (
        await answered(_installation_headers(installed, scopes=("files:read",))) == []
    )
    assert (await client.get(url)).status_code == 401

    await route_session_to_guild(session, installed.guild.id)
    await session.exec(
        delete(PluginPlacement).where(col(PluginPlacement.install_id) == target.id)
    )
    await session.commit()
    assert await answered(placed) == []

    await route_session_to_guild(session, installed.guild.id)
    target = (
        await session.exec(select(GuildPlugin).where(GuildPlugin.id == target.id))
    ).one()
    target.enabled = False
    session.add(target)
    await session.commit()
    gone = await client.get(url, headers=known)
    assert gone.status_code == 200
    assert gone.json()["items"] == []


async def test_a_member_call_acts_for_the_member_as_far_as_they_let_it(
    client: AsyncClient, session: AsyncSession, acting_user, role_session, upstream
):
    """A member's call carries the target's reference for the member, never
    the caller's, and hands on only the member's connections; a read is cached
    per actor. A read-only consent does not write as the member. The install
    seam still stands a member token up first: a withdrawn consent, or a
    guest's time running out, leaves it nothing to act with. As opening the
    target would be, a member's call is held to the permission the endpoint
    names, or ``use``, in the member's role where the target is placed; a call
    made as the community answers to what the community granted alone."""
    installed, target = await _hub(session, acting_user, role_session)
    member = await _member(session, acting_user, installed)
    await _connect(session, installed, target, member)
    reader = await _member(session, acting_user, installed, access="read")
    guest = await _member(session, acting_user, installed)
    body = {"params": {"repo": "acme/web"}}

    for _ in range(2):
        response = await client.post(
            _url(ISSUES), json=body, headers=_installation_headers(installed)
        )
        assert response.status_code == 200, response.text
    assert len(upstream.calls) == 1

    response = await client.post(
        _url(ISSUES), json=body, headers=_member_headers(installed, member)
    )
    assert response.status_code == 200, response.text
    assert len(upstream.calls) == 2
    # A member's call hands on only the member's connections.
    assert upstream.claims()["connection_refs"] == {"account": "cr_member_account"}

    response = await client.post(
        _url(COMMENT),
        json={"params": {"body": "Done"}},
        headers=_member_headers(installed, member),
    )

    assert response.status_code == 200, response.text
    claims = upstream.claims()
    target_ref = await ensure_plugin_ref(
        guild_id=installed.guild.id,
        public_id=target.definition["service"]["public_id"],
        user_id=member.user.id,
    )
    caller_ref = await ensure_plugin_ref(
        guild_id=installed.guild.id,
        public_id=installed.public_id,
        user_id=member.user.id,
    )
    assert claims["actor"] == "member"
    assert claims["member"] == target_ref
    assert target_ref != caller_ref
    assert caller_ref not in upstream.calls[-1].headers["Authorization"]
    assert caller_ref.encode() not in upstream.calls[-1].content

    read_only = await client.post(
        _url(COMMENT),
        json={"params": {"body": "Done"}},
        headers=_member_headers(installed, reader),
    )
    assert read_only.status_code == 403
    assert read_only.json()["code"] == PluginHubMessages.INSUFFICIENT_SCOPE
    assert len(upstream.calls) == 3

    now = datetime.now(UTC)
    await route_session_to_guild(session, installed.guild.id)
    consent = (
        await session.exec(
            select(PluginMemberConsent).where(
                PluginMemberConsent.user_id == reader.user.id
            )
        )
    ).one()
    consent.revoked_at = now
    session.add(consent)
    membership = (
        await session.exec(
            select(GuildMembership).where(
                GuildMembership.guild_id == installed.guild.id,
                GuildMembership.user_id == guest.user.id,
            )
        )
    ).one()
    membership.guest_until = now - timedelta(minutes=1)
    session.add(membership)
    await session.commit()
    for left in (reader, guest):
        response = await client.post(
            _url(ISSUES), json={}, headers=_member_headers(installed, left)
        )
        assert response.status_code == 401
    assert len(upstream.calls) == 3

    definition = _target_definition()
    definition["permissions"] = [
        {"id": "triage", "level": "initiative", "name": {"en": "Triage"}}
    ]
    definition["endpoints"][0]["permission"] = "triage"
    target.definition = definition
    session.add(target)
    await session.commit()

    async def call(endpoint_id: str, headers) -> int:
        response = await client.post(
            _url(endpoint_id), json={"params": {}}, headers=headers
        )
        if response.status_code == 403:
            assert response.json()["code"] == PluginDataMessages.PERMISSION_REQUIRED
        return response.status_code

    assert await call(ISSUES, _member_headers(installed, member)) == 403
    assert await call(ISSUES, _installation_headers(installed)) == 200
    await _hold(session, installed, target, "triage")
    assert await call(ISSUES, _member_headers(installed, member)) == 200
    await _hold(session, installed, target, "use", enabled=False)
    assert await call(COMMENT, _member_headers(installed, member)) == 403


# ---------------------------------------------------------------------------
# A declarative target
# ---------------------------------------------------------------------------


def _with_member_account(requires: dict[str, Any] | None) -> dict[str, Any]:
    """:func:`declarative_plugin` with a member's own account beside the
    community's workspace: its read open to members, on the workspace, under
    ``requires``; and a member's comment on their account."""
    definition = declarative_plugin(TARGET)
    (workspace,) = definition["connections"]
    workspace["fields"] = [{"key": "owner", "type": "string", "label": {"en": "O"}}]
    definition["connections"].append(
        {**workspace, "id": "account", "scope": "interactive", "fields": []}
    )
    issues, label = definition["endpoints"]
    issues["actors"] = ["installation", "member"]
    if requires is not None:
        issues["requires"] = requires
    definition["endpoints"].append(
        {
            **label,
            "id": COMMENT,
            "actors": ["member"],
            "requires": {"all_of": ["workspace", "account"]},
            "request": {
                "method": "POST",
                "url": (
                    f'"https://{API_HOST}/repos/" & connections.workspace.owner'
                    ' & "/" & params.repo & "/issues/" & params.number & "/comments"'
                ),
                "body": '{"seen": connections}',
                "connection": "account",
            },
        }
    )
    return definition


async def test_a_declarative_target_is_called_by_initiative_on_the_callers_connection(
    client: AsyncClient,
    session: AsyncSession,
    acting_user,
    role_session,
    monkeypatch,
):
    """The hub's checks are the same; the call is Initiative's own, on the
    community's credential. A read answers its unavailable code; a write is
    refused with it; a throttle is the plug-in being unavailable, which a caller
    retries. A write naming a connection per actor runs on the caller's: the
    community's for the installation, and a member's own, which ``requires``
    need not name; a member who has not connected it is told to, and the vendor
    is not called. A member's write reads the community connection without its
    secrets."""
    definition = _with_member_account(None)
    label = definition["endpoints"][1]
    label.update(actors=["member", "installation"], requires={"all_of": ["workspace"]})
    label["request"]["connection"] = {"member": "account", "installation": "workspace"}
    vendor = FakeVendor()
    vendor.install(monkeypatch)
    installed, target = await _hub(
        session, acting_user, role_session, declarative=True, definition=definition
    )
    member = await _member(session, acting_user, installed)
    community = _installation_headers(installed)

    for endpoint, answer, status, body in (
        (
            "issues",
            {"body": [{"title": "Broken build"}]},
            200,
            {
                "endpoint": f"plugin.{TARGET}.issues",
                "actor": "installation",
                "result": {"titles": ["Broken build"], "total": 1},
            },
        ),
        ("issues", {"status": 404}, 200, None),
        ("label", {"status": 422, "body": {"message": "locked"}}, 422, "locked"),
        ("label", {"status": 403}, 403, "not-authorized"),
        ("label", {"status": 429}, 502, PluginDataMessages.SERVICE_UNAVAILABLE),
    ):
        plugin_data_service.clear_plugin_data_cache()
        vendor.api_answers = [answer]
        response = await client.post(
            _url(f"plugin.{TARGET}.{endpoint}"),
            json={
                "params": {
                    "repo": "acme/web",
                    **({"number": 7} if endpoint == "label" else {}),
                }
            },
            headers=community,
        )
        assert response.status_code == status, (answer, response.text)
        if status != 200:
            assert response.json()["code"] == body
        elif body is None:
            assert response.json()["result"] == {"unavailable": "not-found"}
        else:
            assert response.json() == body
        auth = vendor.api_requests[-1]["headers"]["authorization"]
        assert auth == "Bearer gho_community"

    labelled = {"params": {"repo": "web", "number": 7}}
    vendor.api_answers = [{"body": {"number": 7}}]
    response = await client.post(
        _url(f"plugin.{TARGET}.label"), json=labelled, headers=community
    )
    assert response.status_code == 200, response.text
    assert response.json()["actor"] == "installation"
    auth = vendor.api_requests[-1]["headers"]["authorization"]
    assert auth == "Bearer gho_community"
    asked = len(vendor.api_requests)

    unconnected = await client.post(
        _url(f"plugin.{TARGET}.label"),
        json=labelled,
        headers=_member_headers(installed, member),
    )
    assert unconnected.status_code == 409, unconnected.text
    assert unconnected.json()["code"] == PluginDataMessages.CONNECTION_REQUIRED
    assert len(vendor.api_requests) == asked

    await _connect(session, installed, target, member)
    vendor.api_answers = [{"body": {"number": 7}}, {"body": {"number": 7}}]
    response = await client.post(
        _url(f"plugin.{TARGET}.label"),
        json=labelled,
        headers=_member_headers(installed, member),
    )
    assert response.status_code == 200, response.text
    assert response.json()["actor"] == "member"
    assert vendor.api_requests[-1]["headers"]["authorization"] == "Bearer gho_member"

    response = await client.post(
        _url(COMMENT), json=labelled, headers=_member_headers(installed, member)
    )

    assert response.status_code == 200, response.text
    assert response.json()["actor"] == "member"
    sent = vendor.api_requests[-1]
    assert sent["url"] == f"https://{API_HOST}/repos/acme/web/issues/7/comments"
    assert sent["headers"]["authorization"] == "Bearer gho_member"
    assert sent["body"] == {
        "seen": {"workspace": {"owner": "acme"}, "account": {"login": "alice"}}
    }


async def test_a_member_read_runs_on_the_connections_its_requires_names(
    client: AsyncClient,
    session: AsyncSession,
    acting_user,
    role_session,
    monkeypatch,
):
    """A member's read runs on the community's connection once its
    ``requires`` names it, in either form, and is refused until then. A cached
    read follows the member's connection fields: the same parameters on the
    same connection are answered from the cache until the connection's fields
    change."""
    vendor = FakeVendor()
    vendor.install(monkeypatch)
    installed, target = await _hub(
        session,
        acting_user,
        role_session,
        declarative=True,
        definition=_with_member_account(None),
    )
    member = await _member(session, acting_user, installed)
    headers = _member_headers(installed, member)

    async def pin(definition: dict[str, Any]) -> None:
        await route_session_to_guild(session, installed.guild.id)
        target.definition = definition
        session.add(target)
        await session.commit()

    unnamed = await client.post(
        _url(ISSUES), json={"params": {"repo": "acme/web"}}, headers=headers
    )
    assert unnamed.status_code == 409, unnamed.text
    assert unnamed.json()["code"] == PluginDataMessages.NEEDS_CONFIGURATION
    assert vendor.api_requests == []

    for requires in ({"all_of": ["workspace"]}, {"any_of": ["workspace"]}):
        await pin(_with_member_account(requires))
        plugin_data_service.clear_plugin_data_cache()
        vendor.api_answers = [{"body": [{"title": "Broken build"}]}]
        response = await client.post(
            _url(ISSUES), json={"params": {"repo": "acme/web"}}, headers=headers
        )
        assert response.status_code == 200, (requires, response.text)
        assert response.json()["result"] == {"titles": ["Broken build"], "total": 1}
        auth = vendor.api_requests[-1]["headers"]["authorization"]
        assert auth == "Bearer gho_community"

    definition = _with_member_account({"all_of": ["workspace", "account"]})
    definition["endpoints"][0]["request"]["url"] = (
        f'"https://{API_HOST}/repos/" & connections.account.login & "/issues"'
    )
    await pin(definition)
    await _connect(session, installed, target, member)
    vendor.api_answers = [
        {"body": [{"title": "Alice's"}]},
        {"body": [{"title": "Bob's"}]},
    ]
    asked = len(vendor.api_requests)

    async def titles() -> list[str]:
        response = await client.post(
            _url(ISSUES), json={"params": {"repo": "web"}}, headers=headers
        )
        assert response.status_code == 200, response.text
        return response.json()["result"]["titles"]

    assert await titles() == ["Alice's"]
    assert await titles() == ["Alice's"]
    assert len(vendor.api_requests) == asked + 1

    await route_session_to_guild(session, installed.guild.id)
    row = (
        await session.exec(
            select(GuildPluginUserConnection).where(
                GuildPluginUserConnection.connection_ref == "cr_member_account"
            )
        )
    ).one()
    row.config = {**row.config, "login": "bob"}
    session.add(row)
    await session.commit()

    assert await titles() == ["Bob's"]
    assert [request["url"] for request in vendor.api_requests[asked:]] == [
        f"https://{API_HOST}/repos/alice/issues",
        f"https://{API_HOST}/repos/bob/issues",
    ]
