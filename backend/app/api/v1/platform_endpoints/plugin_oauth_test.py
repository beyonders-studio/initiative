"""The plug-in platform's token endpoint and the listing a plug-in token reaches.

A plug-in authenticates with a JWT it signs (RFC 7523 §2.2) against the key set
its registration publishes, and is issued a plug-in token or an installation
token. Every refusal is the OAuth error body RFC 6749 §5.2 defines.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from typing import Any

import pytest
from httpx2 import AsyncClient
from limits import parse
from sqlalchemy import text
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import rate_limit
from app.core.audit_events import AuditEventType
from app.core.plugin_access_token import (
    ACCESS_TOKEN_PREFIX,
    InstallAccessToken,
    PluginAccessToken,
    unseal_access_token,
)
from app.core.plugin_scopes import ALL_SCOPES
from app.core.rate_limit import limiter
from app.models.tenant.guild_plugin import GuildPlugin
from app.services.marketplace import plugin_installs, plugin_keys, plugin_oauth
from app.services.marketplace.plugin_refs import ensure_plugin_guild_ref
from app.services.marketplace.registration_lookup import invalidate_registrations
from app.services.tenant import plugin_updates
from app.testing import create_plugin_service_registration, route_session_to_guild
from app.testing.audit import emitted
from app.testing.plugin_clients import (
    CLIENT,
    InstalledPlugin,
    client_jwks,
    install_plugin,
    mint_client_assertion,
)

TOKEN_URL = "/api/v1/plugin-platform/oauth/token"
INSTALLATIONS_URL = "/api/v1/plugin-platform/installations"
ASSERTION_TYPE = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
#: Standings: asked for by level, never carried by default.
_STANDINGS = ["initiatives:moderate", "community:admin"]


def _assertion(**overrides) -> str:
    overrides.setdefault("audience", plugin_oauth.token_endpoint_url())
    return mint_client_assertion(**overrides)


async def _ask(client: AsyncClient, *, assertion: str | None = None, **form):
    body = {
        "grant_type": "client_credentials",
        "client_assertion_type": ASSERTION_TYPE,
        "client_assertion": assertion if assertion is not None else _assertion(),
        **form,
    }
    return await client.post(TOKEN_URL, data=body)


def _error(response) -> str:
    return response.json()["error"]


async def _update(session: AsyncSession, sql: str, **params) -> None:
    await session.exec(text(sql).bindparams(client=CLIENT, **params))
    await session.commit()
    invalidate_registrations()


async def _limit_to_operations(session: AsyncSession) -> None:
    """Limit the client's registration to the operations community, which no
    test community is."""
    await _update(
        session,
        "UPDATE public.plugin_service_registrations SET availability = 'operations' "
        "WHERE public_id = :client",
    )


async def _set_ceiling(session: AsyncSession, *scopes: str) -> None:
    await _update(
        session,
        "UPDATE public.plugin_service_registrations SET scope_ceiling = :ceiling "
        "WHERE public_id = :client",
        ceiling=list(scopes),
    )


async def _installation(installed: InstalledPlugin) -> str:
    return await ensure_plugin_guild_ref(
        guild_id=installed.guild.id, public_id=installed.public_id
    )


def _placed(installed: InstalledPlugin) -> str:
    return f"urn:initiative:initiative:{installed.placed.id}"


# ---------------------------------------------------------------------------
# Tokens
# ---------------------------------------------------------------------------


async def test_a_token_carries_what_was_granted_and_asked_for_and_no_more(
    client: AsyncClient, session: AsyncSession, acting_user, role_session
):
    """A plug-in token names only the client. An installation token carries
    every granted scope, narrowed by scope, by a placed initiative, and given a
    standing only at the level asked for; anything beyond that is refused."""
    plain = await install_plugin(
        session,
        acting_user,
        role_session,
        granted=["files:write", "comments:read"],
    )
    standing = await install_plugin(
        session,
        acting_user,
        role_session,
        granted=["files:read", *_STANDINGS],
        register=False,
    )
    other = await install_plugin(
        session,
        acting_user,
        role_session,
        granted=["files:read"],
        client_id="tests.other-client",
        listing_uid="OTHERCLIENT001",
    )
    installation = await _installation(plain)
    standing_installation = await _installation(standing)
    placed = _placed(standing)

    response = await _ask(client)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["token_type"] == "Bearer"
    assert body["expires_in"] == 600
    assert body["scope"] == ""
    assert body["access_token"].startswith(ACCESS_TOKEN_PREFIX)
    assert response.headers["cache-control"] == "no-store"
    token = unseal_access_token(body["access_token"])
    assert token == PluginAccessToken(client_id=CLIENT, exp=token.exp)

    response = await _ask(client, installation=installation)

    assert response.status_code == 200, response.text
    assert response.json()["scope"] == "comments:read files:write"
    token = unseal_access_token(response.json()["access_token"])
    assert isinstance(token, InstallAccessToken)
    assert token.guild_id == plain.guild.id
    assert token.install_id == plain.plugin.id
    assert token.client_id == CLIENT
    assert token.scopes == frozenset({"files:write", "comments:read"})
    assert token.initiative_id is None

    # Down-scoped, and a written resource asked for at read.
    narrowed = await _ask(client, installation=installation, scope="comments:read")
    assert narrowed.status_code == 200, narrowed.text
    assert narrowed.json()["scope"] == "comments:read"
    token = unseal_access_token(narrowed.json()["access_token"])
    assert isinstance(token, InstallAccessToken)
    assert token.scopes == frozenset({"comments:read"})
    read = await _ask(client, installation=installation, scope="files:read")
    assert read.status_code == 200, read.text
    assert read.json()["scope"] == "files:read"

    # A placed initiative narrows the token.
    placed_in = await _ask(client, installation=installation, resource=_placed(plain))
    assert placed_in.status_code == 200, placed_in.text
    token = unseal_access_token(placed_in.json()["access_token"])
    assert isinstance(token, InstallAccessToken)
    assert token.initiative_id == plain.placed.id

    # Standings: granted, but not on a token that did not ask.
    plain_standing = await _ask(client, installation=standing_installation)
    assert plain_standing.status_code == 200, plain_standing.text
    assert plain_standing.json()["scope"] == "files:read"

    moderator = await _ask(
        client, installation=standing_installation, resource=placed, level="moderator"
    )
    assert moderator.status_code == 200, moderator.text
    assert moderator.json()["scope"] == "files:read initiatives:moderate"
    token = unseal_access_token(moderator.json()["access_token"])
    assert isinstance(token, InstallAccessToken)
    assert token.scopes == frozenset({"files:read", "initiatives:moderate"})
    assert token.initiative_id == standing.placed.id

    admin = await _ask(
        client,
        installation=standing_installation,
        scope="files:read",
        level="community_admin",
    )
    assert admin.status_code == 200, admin.text
    assert admin.json()["scope"] == "community:admin files:read"

    # Narrowed, it administers within that one initiative.
    narrowed = await _ask(
        client,
        installation=standing_installation,
        resource=placed,
        level="community_admin",
    )
    assert narrowed.status_code == 200, narrowed.text
    token = unseal_access_token(narrowed.json()["access_token"])
    assert isinstance(token, InstallAccessToken)
    assert token.scopes == frozenset({"files:read", "community:admin"})
    assert token.initiative_id == standing.placed.id

    refusals: list[tuple[dict[str, str], str]] = [
        ({"installation": installation, "scope": "projects:read"}, "invalid_scope"),
        (
            {"installation": standing_installation, "scope": "files:write"},
            "invalid_scope",
        ),
        ({"installation": installation, "scope": "not-a-scope"}, "invalid_scope"),
        (
            {
                "installation": standing_installation,
                "resource": f"urn:initiative:initiative:{standing.unplaced.id}",
            },
            "invalid_target",
        ),
        (
            {"installation": installation, "resource": "urn:initiative:project:1"},
            "invalid_target",
        ),
        # A level the community did not grant.
        (
            {
                "installation": installation,
                "level": "moderator",
                "resource": _placed(plain),
            },
            "invalid_scope",
        ),
        ({"installation": installation, "level": "community_admin"}, "invalid_scope"),
        # A moderator moderates one initiative, which the token names.
        (
            {"installation": standing_installation, "level": "moderator"},
            "invalid_target",
        ),
        *(
            (
                {
                    "installation": standing_installation,
                    "scope": f"files:read {standing_scope}",
                },
                "invalid_scope",
            )
            for standing_scope in _STANDINGS
        ),
        ({"installation": standing_installation, "level": "owner"}, "invalid_request"),
        ({"installation": "not-a-reference"}, "invalid_grant"),
        # Another client's installation.
        ({"installation": await _installation(other)}, "invalid_grant"),
        # A plug-in token takes no level.
        ({"level": "community_admin"}, "invalid_request"),
        # The member grant's assertion authenticates the client (RFC 7523
        # §3); the member grant itself is in ``plugin_member_tokens_test``.
        (
            {"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer"},
            "invalid_request",
        ),
        ({"grant_type": "password"}, "unsupported_grant_type"),
    ]
    issued_anyway = []
    for form, error in refusals:
        response = await _ask(client, **form)
        if response.status_code != 400 or _error(response) != error:
            issued_anyway.append((form, error, response.status_code, response.text))
    assert not issued_anyway, issued_anyway

    # A member token takes no level: it acts for the member, whose own
    # standing it already is.
    member = await client.post(
        TOKEN_URL,
        data={
            "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
            "assertion": "unread",
            "level": "moderator",
        },
    )
    assert member.status_code == 400
    assert member.json() == {
        "error": "invalid_request",
        "error_description": "a member token takes no level",
    }


async def test_a_scope_to_use_another_plugin_is_issued_and_asked_for_by_name(
    client: AsyncClient, session: AsyncSession, acting_user, role_session
):
    installed = await install_plugin(
        session,
        acting_user,
        role_session,
        granted=["files:read", "plugins:tests.github"],
        requested=["files:read", "plugins:tests.github"],
    )
    installation = await _installation(installed)

    everything = await _ask(client, installation=installation)
    assert everything.status_code == 200, everything.text
    assert everything.json()["scope"] == "files:read plugins:tests.github"

    narrowed = await _ask(
        client, installation=installation, scope="plugins:tests.github"
    )
    assert narrowed.status_code == 200, narrowed.text
    token = unseal_access_token(narrowed.json()["access_token"])
    assert isinstance(token, InstallAccessToken)
    assert token.scopes == frozenset({"plugins:tests.github"})

    other = await _ask(client, installation=installation, scope="plugins:tests.other")
    assert other.status_code == 400
    assert _error(other) == "invalid_scope"


async def _upgrade_dropping(session: AsyncSession, installed: InstalledPlugin, keep):
    """Move the install to a version whose manifest requests only ``keep``,
    through the same re-pin the Update button and the sweep use."""
    await route_session_to_guild(session, installed.guild.id)
    row = (
        await session.exec(
            select(GuildPlugin).where(GuildPlugin.id == installed.plugin.id)
        )
    ).one()
    definition = {
        **row.definition,
        "service": {**row.definition["service"], "scopes": list(keep)},
    }
    await plugin_updates.apply_version(
        session,
        row,
        plugin_updates.PendingUpdate(version="1.1.0", definition=definition),
        guild_id=installed.guild.id,
    )
    await session.commit()


async def test_a_scope_no_longer_allowed_is_not_issued(
    client: AsyncClient, session: AsyncSession, acting_user, role_session
):
    """Narrowing the registration's ceiling narrows the next token, and the
    levels it may ask for, whatever the seat granted before. A pinned version
    that drops a scope leaves the seat's grant as it was; the next token
    carries only what that version still requests. A registration limited to
    the operations community gets no token elsewhere."""
    installed = await install_plugin(
        session,
        acting_user,
        role_session,
        granted=["files:write", "comments:read", *_STANDINGS],
    )
    installation = await _installation(installed)
    before = await _ask(client, installation=installation)
    assert before.json()["scope"] == "comments:read files:write"

    await _set_ceiling(session, "comments:read")

    after = await _ask(client, installation=installation)
    assert after.status_code == 200, after.text
    assert after.json()["scope"] == "comments:read"
    level = await _ask(client, installation=installation, level="community_admin")
    assert level.status_code == 400
    assert _error(level) == "invalid_scope"

    await _set_ceiling(session, *ALL_SCOPES)
    restored = await _ask(client, installation=installation)
    assert restored.json()["scope"] == "comments:read files:write"

    await _upgrade_dropping(session, installed, ["comments:read"])

    after = await _ask(client, installation=installation)
    assert after.status_code == 200, after.text
    assert after.json()["scope"] == "comments:read"
    refused = await _ask(client, installation=installation, scope="files:write")
    assert refused.status_code == 400
    assert _error(refused) == "invalid_scope"
    (row,) = (await session.exec(select(GuildPlugin))).all()
    assert sorted(row.granted_scopes) == sorted(
        ["comments:read", "files:write", *_STANDINGS]
    )

    await _limit_to_operations(session)

    elsewhere = await _ask(client, installation=installation)
    assert elsewhere.status_code == 400
    assert _error(elsewhere) == "invalid_grant"


# ---------------------------------------------------------------------------
# Client authentication
# ---------------------------------------------------------------------------


_REGISTRATION = (
    "UPDATE public.plugin_service_registrations SET {} WHERE public_id = :client"
)


async def test_a_client_that_does_not_authenticate_is_an_invalid_client(
    client: AsyncClient,
    session: AsyncSession,
    acting_user,
    role_session,
    monkeypatch,
    capfd,
):
    """A bad or missing assertion, one presented twice, or one for a
    registration that is not live is an ``invalid_client``. A key set
    published at its address authenticates; its fetch is stood in for here,
    and ``plugin_keys_test`` covers it."""
    await install_plugin(session, acting_user, role_session, granted=["files:read"])

    bad: dict[str, dict[str, Any]] = {
        "bad-aud": {"audience": "https://elsewhere.example/token"},
        "unknown-kid": {"kid": "no-such-kid"},
        "foreign-key-under-the-kid": {"key": "foreign-rsa"},
        "lives-too-long": {"lifetime": 301},
        "expired": {"issued_at": time.time() - 120, "lifetime": 60},
        "issued-in-future": {"issued_at": time.time() + 300, "lifetime": 60},
        "unknown-iss": {"client_id": "tests.nobody"},
        "sub-is-not-iss": {"subject": "tests.someone-else"},
    }
    accepted = []
    for case, overrides in bad.items():
        response = await _ask(client, assertion=_assertion(**overrides))
        if response.status_code != 401 or _error(response) != "invalid_client":
            accepted.append((case, response.status_code, response.text))
    assert not accepted, accepted

    unsigned = await client.post(TOKEN_URL, data={"grant_type": "client_credentials"})
    assert unsigned.status_code == 401
    assert _error(unsigned) == "invalid_client"
    as_json = await client.post(TOKEN_URL, json={"grant_type": "client_credentials"})
    assert as_json.status_code == 400
    assert _error(as_json) == "invalid_request"

    # Presented twice: refused, and written down.
    assertion = _assertion()
    assert (await _ask(client, assertion=assertion)).status_code == 200
    emitted(capfd)
    again = await _ask(client, assertion=assertion)
    assert again.status_code == 401
    assert _error(again) == "invalid_client"
    (line,) = emitted(capfd, AuditEventType.SECURITY_REPLAY_REJECTED)
    assert line["detail"] == {"channel": "plugin_assertion", "install": CLIENT}

    # A registration that is not live, each way in turn and then put back.
    publisher = (
        "UPDATE public.publishers SET enabled = {} WHERE id = "
        "(SELECT publisher_id FROM public.plugin_service_registrations "
        "WHERE public_id = :client)"
    )
    not_live = [
        (
            "suspended",
            _REGISTRATION.format("suspended_at = now()"),
            _REGISTRATION.format("suspended_at = NULL"),
        ),
        # A declarative plug-in runs no code, so keys left on its registration
        # authenticate nothing.
        (
            "declarative",
            _REGISTRATION.format("kind = 'declarative'"),
            _REGISTRATION.format("kind = 'container'"),
        ),
        ("publisher-switched-off", publisher.format("false"), publisher.format("true")),
    ]
    authenticated = []
    for case, broken, mended in not_live:
        await _update(session, broken)
        response = await _ask(client)
        if response.status_code != 401 or _error(response) != "invalid_client":
            authenticated.append((case, response.status_code, response.text))
        await _update(session, mended)
    assert not authenticated, authenticated
    assert (await _ask(client)).status_code == 200

    await _update(session, _REGISTRATION.format("jwks = NULL"))
    no_key_set = await _ask(client)
    assert no_key_set.status_code == 401
    assert _error(no_key_set) == "invalid_client"

    base = "https://tracker.example.test"
    await _update(
        session,
        _REGISTRATION.format("jwks = NULL, base_url = :base, jwks_uri = :uri"),
        base=base,
        uri=f"{base}/.well-known/jwks.json",
    )
    fetched: list[str] = []

    async def _fetch(jwks_uri, transport):
        fetched.append(jwks_uri)
        return plugin_keys._parse(client_jwks(), jwks_uri)

    monkeypatch.setattr(plugin_keys, "_fetch", _fetch)
    plugin_keys.clear_fetched_keys()

    published = await _ask(client)

    assert published.status_code == 200, published.text
    assert fetched == [f"{base}/.well-known/jwks.json"]


# ---------------------------------------------------------------------------
# The plug-in's installs
# ---------------------------------------------------------------------------


async def test_a_plugin_token_lists_the_installs_a_page_at_a_time(
    client: AsyncClient, session: AsyncSession, acting_user, role_session
):
    """Read from the install index, with the next page named in a ``Link``
    header until the last. A paused install is listed as inactive; one where
    the plug-in is suspended is not listed at all. An installation token lists
    nothing."""
    first = await install_plugin(
        session, acting_user, role_session, granted=["files:write"]
    )
    second = await install_plugin(
        session, acting_user, role_session, granted=[], register=False
    )
    plugin_token = (await _ask(client)).json()["access_token"]
    headers = {"Authorization": f"Bearer {plugin_token}"}

    page = await client.get(INSTALLATIONS_URL, params={"limit": 1}, headers=headers)

    assert page.status_code == 200, page.text
    assert page.json()["items"] == [
        {"installation": await _installation(first), "active": True}
    ]
    link = page.headers["link"]
    assert link.startswith("<?") and link.endswith('>; rel="next"')
    last = await client.get(f"{INSTALLATIONS_URL}{link[1:-13]}", headers=headers)
    assert last.json()["items"] == [
        {"installation": await _installation(second), "active": True}
    ]
    assert "link" not in last.headers

    installation_token = (
        await _ask(client, installation=await _installation(first))
    ).json()["access_token"]
    refused = await client.get(
        INSTALLATIONS_URL, headers={"Authorization": f"Bearer {installation_token}"}
    )
    assert refused.status_code == 401

    paused = {"install_off": first, "guild_on_hold": second}
    for paused_by in ("guild_deleted", "install_on_hold", "install_suspended"):
        paused[paused_by] = await install_plugin(
            session, acting_user, role_session, granted=[], register=False
        )
    installations = {
        paused_by: await _installation(installed)
        for paused_by, installed in paused.items()
    }
    switched = await client.patch(
        first.seat.g(f"/plugins/{first.plugin.id}"),
        json={"enabled": False},
        headers=first.seat.headers,
    )
    assert switched.status_code == 200, switched.text
    for paused_by, status in (
        ("guild_on_hold", "on_hold"),
        ("guild_deleted", "deleted"),
    ):
        await session.exec(
            text("UPDATE public.guilds SET status = :s WHERE id = :id").bindparams(
                s=status, id=paused[paused_by].guild.id
            )
        )
    for paused_by, column, value in (
        ("install_on_hold", "status", "on_hold"),
        ("install_suspended", "suspended_at", datetime.now(UTC)),
    ):
        await session.exec(
            text(
                f"UPDATE public.plugin_installs SET {column} = :v WHERE guild_id = :g"
            ).bindparams(v=value, g=paused[paused_by].guild.id)
        )
    await session.commit()
    invalidate_registrations()
    # The index follows each install on the index sweep's next visit.
    for installed in paused.values():
        await route_session_to_guild(session, installed.guild.id)
        await plugin_installs.reindex_community(session, installed.guild.id)

    response = await client.get(INSTALLATIONS_URL, headers=headers)

    assert response.status_code == 200, response.text
    # Suspended there: nothing about it goes out, its listing included.
    assert {
        entry["installation"]: entry["active"] for entry in response.json()["items"]
    } == {
        installations[paused_by]: False
        for paused_by in (
            "install_off",
            "guild_on_hold",
            "guild_deleted",
            "install_on_hold",
        )
    }

    await _limit_to_operations(session)

    out_of_reach = await client.get(INSTALLATIONS_URL, headers=headers)

    assert out_of_reach.status_code == 200, out_of_reach.text
    assert out_of_reach.json()["items"] == []


# ---------------------------------------------------------------------------
# Limits
# ---------------------------------------------------------------------------

OTHER_CLIENT = "tests.other-client"


@pytest.fixture
def two_grants_each(client, monkeypatch):
    """The limiter on, with two token grants and two sign-in grants a window
    for each plug-in. Takes ``client``, whose setup turns the limiter off."""
    monkeypatch.setattr(limiter, "enabled", True)
    monkeypatch.setattr(rate_limit, "PLUGIN_TOKEN_GRANTS", parse("2/minute"))
    monkeypatch.setattr(rate_limit, "PLUGIN_SIGN_IN_GRANTS", parse("2/minute"))
    limiter.reset()
    yield
    limiter.reset()


async def _sign_in_grant(client: AsyncClient, client_id: str = CLIENT):
    """A renewal the plug-in was handed by nobody: counted, then refused."""
    return await client.post(
        TOKEN_URL,
        data={
            "grant_type": "refresh_token",
            "refresh_token": "irt_never-issued",
            "client_assertion_type": ASSERTION_TYPE,
            "client_assertion": _assertion(client_id=client_id),
        },
    )


def _limited(response) -> None:
    assert response.status_code == 429, response.text
    assert _error(response) == "temporarily_unavailable"
    assert response.headers["retry-after"] == "60"
    assert response.headers["cache-control"] == "no-store"


async def test_each_plugin_is_counted_on_its_own_and_not_by_address(
    client: AsyncClient,
    session: AsyncSession,
    acting_user,
    role_session,
    monkeypatch,
    rate_limit_of_one_per_minute,
    two_grants_each,
):
    """The default limit, one a minute here, holds the rest of the API to an
    address; a verified plug-in's grants are counted by the plug-in alone, its
    sign-in grants apart from its token grants. An assertion that does not
    verify counts against no plug-in: refusals before any plug-in is verified
    are counted by address, and past that allowance each is answered 429."""
    installed = await install_plugin(
        session, acting_user, role_session, granted=["files:read"]
    )
    installation = await _installation(installed)
    await create_plugin_service_registration(
        session,
        public_id=OTHER_CLIENT,
        listing_uid="OTHERCLIENT001",
        jwks=client_jwks(),
    )

    for _ in range(5):
        forged = await _ask(client, assertion=_assertion(key="foreign-rsa"))
        assert forged.status_code == 401 and _error(forged) == "invalid_client"

    for _ in range(2):
        refused = await _sign_in_grant(client)
        assert refused.status_code == 400 and _error(refused) == "invalid_grant"
    _limited(await _sign_in_grant(client))

    issued = await _ask(client, installation=installation)
    assert issued.status_code == 200, issued.text
    # A member grant shares the token allowance.
    member = await client.post(
        TOKEN_URL,
        data={
            "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
            "assertion": _assertion(
                subject="upl_nobody", extra={"installation": installation}
            ),
        },
    )
    assert member.status_code == 400 and _error(member) == "invalid_grant"
    _limited(await _ask(client, installation=installation))
    _limited(await _sign_in_grant(client))

    # Both ask from one address; neither's grants are the other's.
    other = await _ask(client, assertion=_assertion(client_id=OTHER_CLIENT))
    assert other.status_code == 200, other.text
    assert (await _sign_in_grant(client, OTHER_CLIENT)).status_code == 400

    monkeypatch.setattr(rate_limit, "UNVERIFIED_TOKEN_REQUESTS", parse("3/minute"))
    limiter.reset()

    for _ in range(3):
        forged = await _ask(client, assertion=_assertion(key="foreign-rsa"))
        assert forged.status_code == 401 and _error(forged) == "invalid_client"
    _limited(await _ask(client, assertion=_assertion(key="foreign-rsa")))
    _limited(await client.post(TOKEN_URL, data={"grant_type": "client_credentials"}))
    _limited(await client.post(TOKEN_URL, json={"grant_type": "client_credentials"}))

    issued = await _ask(client)
    assert issued.status_code == 200, issued.text
    refused = await _sign_in_grant(client)
    assert refused.status_code == 400 and _error(refused) == "invalid_grant"
