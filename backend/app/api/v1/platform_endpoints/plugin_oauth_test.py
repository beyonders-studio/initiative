"""The plug-in platform's token endpoint and the listing a plug-in token reaches.

A plug-in authenticates with a JWT it signs (RFC 7523 §2.2) against the key set
its registration publishes, and is issued a plug-in token or an installation
token. Every refusal is the OAuth error body RFC 6749 §5.2 defines.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime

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


async def _narrow_ceiling(session: AsyncSession, *scopes: str) -> None:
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
# Plug-in tokens
# ---------------------------------------------------------------------------


async def test_a_plugin_token_names_only_the_client(
    client: AsyncClient, session: AsyncSession, acting_user, role_session
):
    await install_plugin(session, acting_user, role_session, granted=["files:read"])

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


async def test_an_assertion_presented_twice_is_refused_and_written_down(
    client: AsyncClient, session: AsyncSession, acting_user, role_session, capfd
):
    await install_plugin(session, acting_user, role_session, granted=["files:read"])
    assertion = _assertion()
    assert (await _ask(client, assertion=assertion)).status_code == 200

    emitted(capfd)
    again = await _ask(client, assertion=assertion)
    assert again.status_code == 401
    assert _error(again) == "invalid_client"
    (line,) = emitted(capfd, AuditEventType.SECURITY_REPLAY_REJECTED)
    assert line["detail"] == {"channel": "plugin_assertion", "install": CLIENT}


# ---------------------------------------------------------------------------
# Installation tokens
# ---------------------------------------------------------------------------


async def test_an_installation_token_carries_every_granted_scope(
    client: AsyncClient, session: AsyncSession, acting_user, role_session
):
    installed = await install_plugin(
        session,
        acting_user,
        role_session,
        granted=["files:write", "comments:read"],
    )
    installation = await _installation(installed)

    response = await _ask(client, installation=installation)

    assert response.status_code == 200, response.text
    assert response.json()["scope"] == "comments:read files:write"
    token = unseal_access_token(response.json()["access_token"])
    assert isinstance(token, InstallAccessToken)
    assert token.guild_id == installed.guild.id
    assert token.install_id == installed.plugin.id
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


async def test_a_scope_the_pinned_version_dropped_is_not_issued(
    client: AsyncClient, session: AsyncSession, acting_user, role_session
):
    """The seat's grant is left as it was; the next token carries only what
    the pinned version still requests."""
    installed = await install_plugin(
        session,
        acting_user,
        role_session,
        granted=["files:write", "comments:read"],
    )
    installation = await _installation(installed)
    before = await _ask(client, installation=installation)
    assert before.json()["scope"] == "comments:read files:write"

    await _upgrade_dropping(session, installed, ["comments:read"])

    after = await _ask(client, installation=installation)
    assert after.status_code == 200, after.text
    assert after.json()["scope"] == "comments:read"
    refused = await _ask(client, installation=installation, scope="files:write")
    assert refused.status_code == 400
    assert _error(refused) == "invalid_scope"

    (row,) = (await session.exec(select(GuildPlugin))).all()
    assert sorted(row.granted_scopes) == ["comments:read", "files:write"]


async def test_a_scope_the_ceiling_no_longer_allows_is_not_issued(
    client: AsyncClient, session: AsyncSession, acting_user, role_session
):
    """Narrowing the registration's ceiling narrows the next token, and the
    levels it may ask for, whatever the seat granted before."""
    installed = await install_plugin(
        session,
        acting_user,
        role_session,
        granted=["files:write", "comments:read", *_STANDINGS],
    )
    installation = await _installation(installed)
    await _narrow_ceiling(session, "comments:read")

    after = await _ask(client, installation=installation)
    assert after.status_code == 200, after.text
    assert after.json()["scope"] == "comments:read"
    level = await _ask(client, installation=installation, level="community_admin")
    assert level.status_code == 400
    assert _error(level) == "invalid_scope"


async def test_a_placed_initiative_narrows_the_token(
    client: AsyncClient, session: AsyncSession, acting_user, role_session
):
    installed = await install_plugin(
        session, acting_user, role_session, granted=["files:read"]
    )

    response = await _ask(
        client,
        installation=await _installation(installed),
        resource=_placed(installed),
    )

    assert response.status_code == 200, response.text
    token = unseal_access_token(response.json()["access_token"])
    assert isinstance(token, InstallAccessToken)
    assert token.initiative_id == installed.placed.id


# ---------------------------------------------------------------------------
# Standings: asked for by level, never carried by default
# ---------------------------------------------------------------------------


async def test_a_standing_is_carried_only_at_the_level_asked_for(
    client: AsyncClient, session: AsyncSession, acting_user, role_session
):
    installed = await install_plugin(
        session, acting_user, role_session, granted=["files:read", *_STANDINGS]
    )
    installation = await _installation(installed)
    placed = _placed(installed)

    # Granted, but not on a token that did not ask.
    plain = await _ask(client, installation=installation)
    assert plain.status_code == 200, plain.text
    assert plain.json()["scope"] == "files:read"

    moderator = await _ask(
        client, installation=installation, resource=placed, level="moderator"
    )
    assert moderator.status_code == 200, moderator.text
    assert moderator.json()["scope"] == "files:read initiatives:moderate"
    token = unseal_access_token(moderator.json()["access_token"])
    assert isinstance(token, InstallAccessToken)
    assert token.scopes == frozenset({"files:read", "initiatives:moderate"})
    assert token.initiative_id == installed.placed.id

    admin = await _ask(
        client, installation=installation, scope="files:read", level="community_admin"
    )
    assert admin.status_code == 200, admin.text
    assert admin.json()["scope"] == "community:admin files:read"

    # Narrowed, it administers within that one initiative.
    narrowed = await _ask(
        client, installation=installation, resource=placed, level="community_admin"
    )
    assert narrowed.status_code == 200, narrowed.text
    token = unseal_access_token(narrowed.json()["access_token"])
    assert isinstance(token, InstallAccessToken)
    assert token.scopes == frozenset({"files:read", "community:admin"})
    assert token.initiative_id == installed.placed.id


@pytest.mark.parametrize(
    ("granted", "form", "error"),
    [
        *(
            pytest.param(
                ["files:read"], lambda i, scope=scope: {"scope": scope}, "invalid_scope"
            )
            for scope in ("projects:read", "files:write", "not-a-scope")
        ),
        pytest.param(
            ["files:read"],
            lambda i: {"resource": f"urn:initiative:initiative:{i.unplaced.id}"},
            "invalid_target",
            id="unplaced-initiative",
        ),
        pytest.param(
            ["files:read"],
            lambda i: {"resource": "urn:initiative:project:1"},
            "invalid_target",
            id="malformed-resource",
        ),
        # A level the community did not grant.
        pytest.param(
            ["files:read"],
            lambda i: {"level": "moderator", "resource": _placed(i)},
            "invalid_scope",
            id="ungranted-moderator",
        ),
        pytest.param(
            ["files:read"],
            lambda i: {"level": "community_admin"},
            "invalid_scope",
            id="ungranted-community-admin",
        ),
        # A moderator moderates one initiative, which the token names.
        pytest.param(
            ["files:read", *_STANDINGS],
            lambda i: {"level": "moderator"},
            "invalid_target",
            id="moderator-without-initiative",
        ),
        *(
            pytest.param(
                ["files:read", *_STANDINGS],
                lambda i, standing=standing: {"scope": f"files:read {standing}"},
                "invalid_scope",
                id=f"{standing}-by-scope",
            )
            for standing in _STANDINGS
        ),
        pytest.param(
            ["files:read", *_STANDINGS],
            lambda i: {"level": "owner"},
            "invalid_request",
            id="unknown-level",
        ),
        pytest.param(
            ["files:read"],
            lambda i: {"installation": "not-a-reference"},
            "invalid_grant",
            id="unknown-installation",
        ),
        # A plug-in token takes no level.
        pytest.param(
            _STANDINGS,
            lambda i: {"installation": None, "level": "community_admin"},
            "invalid_request",
            id="plugin-token-level",
        ),
        # The member grant's assertion authenticates the client (RFC 7523
        # §3); the member grant itself is in ``plugin_member_tokens_test``.
        pytest.param(
            ["files:read"],
            lambda i: {
                "installation": None,
                "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
            },
            "invalid_request",
            id="member-grant-with-client-assertion",
        ),
        pytest.param(
            ["files:read"],
            lambda i: {"installation": None, "grant_type": "password"},
            "unsupported_grant_type",
            id="unknown-grant-type",
        ),
    ],
)
async def test_a_token_it_will_not_issue_is_refused(
    client: AsyncClient,
    session: AsyncSession,
    acting_user,
    role_session,
    granted,
    form,
    error,
):
    installed = await install_plugin(
        session, acting_user, role_session, granted=granted
    )
    asked = {"installation": await _installation(installed), **form(installed)}
    if asked["installation"] is None:
        del asked["installation"]

    response = await _ask(client, **asked)

    assert response.status_code == 400
    assert _error(response) == error


async def test_a_member_token_takes_no_level(
    client: AsyncClient, session: AsyncSession, acting_user, role_session
):
    """It acts for the member, whose own standing it already is."""
    await install_plugin(session, acting_user, role_session, granted=_STANDINGS)

    response = await client.post(
        TOKEN_URL,
        data={
            "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
            "assertion": "unread",
            "level": "moderator",
        },
    )

    assert response.status_code == 400
    assert response.json() == {
        "error": "invalid_request",
        "error_description": "a member token takes no level",
    }


async def test_another_clients_installation_is_refused(
    client: AsyncClient, session: AsyncSession, acting_user, role_session
):
    await install_plugin(session, acting_user, role_session, granted=["files:read"])
    other = await install_plugin(
        session,
        acting_user,
        role_session,
        granted=["files:read"],
        client_id="tests.other-client",
        listing_uid="OTHERCLIENT001",
    )

    response = await _ask(client, installation=await _installation(other))

    assert response.status_code == 400
    assert _error(response) == "invalid_grant"


async def test_an_operations_plugin_gets_no_token_elsewhere(
    client: AsyncClient, session: AsyncSession, acting_user, role_session
):
    installed = await install_plugin(
        session, acting_user, role_session, granted=["files:read"]
    )
    await _limit_to_operations(session)

    response = await _ask(client, installation=await _installation(installed))

    assert response.status_code == 400
    assert _error(response) == "invalid_grant"


# ---------------------------------------------------------------------------
# Client authentication
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "overrides",
    [
        pytest.param({"audience": "https://elsewhere.example/token"}, id="bad-aud"),
        pytest.param({"kid": "no-such-kid"}, id="unknown-kid"),
        # Signed RS256 with a key the plug-in never registered, under its own
        # kid: the key the kid names decides the algorithm, never the header.
        pytest.param({"key": "foreign-rsa"}, id="foreign-key-under-the-kid"),
        pytest.param({"lifetime": 301}, id="lives-too-long"),
        pytest.param({"issued_ago": 120, "lifetime": 60}, id="expired"),
        pytest.param({"issued_ago": -300, "lifetime": 60}, id="issued-in-future"),
        pytest.param({"client_id": "tests.nobody"}, id="unknown-iss"),
        pytest.param({"subject": "tests.someone-else"}, id="sub-is-not-iss"),
    ],
)
async def test_a_bad_assertion_is_an_invalid_client(
    client: AsyncClient, session: AsyncSession, acting_user, role_session, overrides
):
    await install_plugin(session, acting_user, role_session, granted=["files:read"])
    overrides = dict(overrides)
    issued_ago = overrides.pop("issued_ago", None)
    if issued_ago is not None:
        overrides["issued_at"] = time.time() - issued_ago

    response = await _ask(client, assertion=_assertion(**overrides))

    assert response.status_code == 401
    assert _error(response) == "invalid_client"


_REGISTRATION = (
    "UPDATE public.plugin_service_registrations SET {} WHERE public_id = :client"
)


@pytest.mark.parametrize(
    ("installed_as", "sql"),
    [
        pytest.param({"suspended": True}, None, id="suspended"),
        # A declarative plug-in runs no code, so keys left on its registration
        # authenticate nothing.
        pytest.param(
            {}, _REGISTRATION.format("kind = 'declarative'"), id="declarative"
        ),
        pytest.param({}, _REGISTRATION.format("jwks = NULL"), id="no-key-set"),
        pytest.param(
            {},
            "UPDATE public.publishers SET enabled = false WHERE id = "
            "(SELECT publisher_id FROM public.plugin_service_registrations "
            "WHERE public_id = :client)",
            id="publisher-switched-off",
        ),
    ],
)
async def test_a_registration_that_is_not_live_is_an_invalid_client(
    client: AsyncClient,
    session: AsyncSession,
    acting_user,
    role_session,
    installed_as,
    sql,
):
    await install_plugin(
        session, acting_user, role_session, granted=["files:read"], **installed_as
    )
    if sql:
        await _update(session, sql)

    response = await _ask(client)

    assert response.status_code == 401
    assert _error(response) == "invalid_client"


async def test_a_key_set_published_at_its_address_authenticates(
    client: AsyncClient,
    session: AsyncSession,
    acting_user,
    role_session,
    monkeypatch,
):
    """The key set's fetch is stood in for here; ``plugin_keys_test`` covers it."""
    base = "https://tracker.example.test"
    await install_plugin(session, acting_user, role_session, granted=["files:read"])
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

    response = await _ask(client)

    assert response.status_code == 200, response.text
    assert fetched == [f"{base}/.well-known/jwks.json"]


async def test_no_assertion_is_an_invalid_client(
    client: AsyncClient, session: AsyncSession, acting_user, role_session
):
    await install_plugin(session, acting_user, role_session, granted=["files:read"])

    response = await client.post(TOKEN_URL, data={"grant_type": "client_credentials"})

    assert response.status_code == 401
    assert _error(response) == "invalid_client"


async def test_a_json_body_is_an_invalid_request(client: AsyncClient):
    response = await client.post(TOKEN_URL, json={"grant_type": "client_credentials"})

    assert response.status_code == 400
    assert _error(response) == "invalid_request"


# ---------------------------------------------------------------------------
# The plug-in's installs
# ---------------------------------------------------------------------------


async def test_a_plugin_token_lists_the_installs_a_page_at_a_time(
    client: AsyncClient, session: AsyncSession, acting_user, role_session
):
    """Read from the install index, with the next page named in a ``Link``
    header until the last."""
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
    assert page.json() == [{"installation": await _installation(first), "active": True}]
    link = page.headers["link"]
    assert link.startswith("<?") and link.endswith('>; rel="next"')
    last = await client.get(f"{INSTALLATIONS_URL}{link[1:-13]}", headers=headers)
    assert last.json() == [
        {"installation": await _installation(second), "active": True}
    ]
    assert "link" not in last.headers


@pytest.mark.parametrize(
    "paused_by",
    [
        "install_off",
        "guild_on_hold",
        "guild_deleted",
        "install_on_hold",
        "out_of_reach",
        "install_suspended",
    ],
)
async def test_a_paused_install_is_listed_as_inactive(
    client: AsyncClient,
    session: AsyncSession,
    acting_user,
    role_session,
    paused_by: str,
):
    installed = await install_plugin(
        session, acting_user, role_session, granted=["files:read"]
    )
    plugin_token = (await _ask(client)).json()["access_token"]
    installation = await _installation(installed)
    if paused_by == "install_off":
        switched = await client.patch(
            installed.seat.g(f"/plugins/{installed.plugin.id}"),
            json={"enabled": False},
            headers=installed.seat.headers,
        )
        assert switched.status_code == 200, switched.text
    elif paused_by == "out_of_reach":
        await _limit_to_operations(session)
    elif paused_by.startswith("install_"):
        column, value = (
            ("status", "on_hold")
            if paused_by == "install_on_hold"
            else ("suspended_at", datetime.now(UTC))
        )
        await session.exec(
            text(
                f"UPDATE public.plugin_installs SET {column} = :v WHERE guild_id = :g"
            ).bindparams(v=value, g=installed.guild.id)
        )
        invalidate_registrations()
    else:
        status = "on_hold" if paused_by == "guild_on_hold" else "deleted"
        await session.exec(
            text("UPDATE public.guilds SET status = :s WHERE id = :id").bindparams(
                s=status, id=installed.guild.id
            )
        )
    await session.commit()
    # The index follows the install on the index sweep's next visit.
    await route_session_to_guild(session, installed.guild.id)
    await plugin_installs.reindex_community(session, installed.guild.id)

    response = await client.get(
        INSTALLATIONS_URL, headers={"Authorization": f"Bearer {plugin_token}"}
    )

    assert response.status_code == 200, response.text
    if paused_by in ("out_of_reach", "install_suspended"):
        # Suspended there: nothing about it goes out, its listing included.
        assert response.json() == []
        return
    [listed] = response.json()
    assert listed["installation"] == installation
    assert listed["active"] is False


async def test_an_installation_token_does_not_list_installs(
    client: AsyncClient, session: AsyncSession, acting_user, role_session
):
    installed = await install_plugin(
        session, acting_user, role_session, granted=["files:read"]
    )
    installation_token = (
        await _ask(client, installation=await _installation(installed))
    ).json()["access_token"]

    response = await client.get(
        INSTALLATIONS_URL, headers={"Authorization": f"Bearer {installation_token}"}
    )

    assert response.status_code == 401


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


async def _register(session: AsyncSession, client_id: str, listing_uid: str) -> None:
    await create_plugin_service_registration(
        session, public_id=client_id, listing_uid=listing_uid, jwks=client_jwks()
    )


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


async def test_sign_in_grants_leave_the_plugins_token_grants_alone(
    client: AsyncClient,
    session: AsyncSession,
    acting_user,
    role_session,
    two_grants_each,
):
    installed = await install_plugin(
        session, acting_user, role_session, granted=["files:read"]
    )
    installation = await _installation(installed)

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


async def test_each_plugin_is_counted_on_its_own(
    client: AsyncClient, session: AsyncSession, two_grants_each
):
    """Both ask from one address; neither's grants are the other's."""
    await _register(session, CLIENT, "TOKENCLIENT001")
    await _register(session, OTHER_CLIENT, "OTHERCLIENT001")

    for _ in range(2):
        assert (await _ask(client)).status_code == 200
        assert (await _sign_in_grant(client)).status_code == 400
    _limited(await _ask(client))
    _limited(await _sign_in_grant(client))

    other = await _ask(client, assertion=_assertion(client_id=OTHER_CLIENT))
    assert other.status_code == 200, other.text
    assert (await _sign_in_grant(client, OTHER_CLIENT)).status_code == 400


async def test_an_assertion_that_does_not_verify_counts_against_no_plugin(
    client: AsyncClient, session: AsyncSession, two_grants_each
):
    await _register(session, CLIENT, "TOKENCLIENT001")

    for _ in range(5):
        forged = await _ask(client, assertion=_assertion(key="foreign-rsa"))
        assert forged.status_code == 401 and _error(forged) == "invalid_client"

    assert (await _ask(client)).status_code == 200


async def test_refusals_before_any_plugin_is_verified_are_counted_by_address(
    client: AsyncClient, session: AsyncSession, monkeypatch, two_grants_each
):
    """Past the address's allowance, each is answered 429. A plug-in verified
    from the same address is not counted there, and is answered as before."""
    monkeypatch.setattr(rate_limit, "UNVERIFIED_TOKEN_REQUESTS", parse("3/minute"))
    await _register(session, CLIENT, "TOKENCLIENT001")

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


async def test_the_endpoint_is_not_counted_by_address(
    client: AsyncClient, session: AsyncSession, rate_limit_of_one_per_minute
):
    """The default limit, one a minute here, holds the rest of the API to an
    address; a verified plug-in's grants are counted by the plug-in alone."""
    await _register(session, CLIENT, "TOKENCLIENT001")

    for _ in range(3):
        response = await _ask(client)
        assert response.status_code == 200, response.text
