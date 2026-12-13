"""Tests for the shared rate limiter configuration.

The suite sets ``limiter.enabled = False`` (see ``conftest.py``); the tests
that throttle turn it on for themselves.
"""

import uuid

import jwt
import pytest
from fastapi import FastAPI
from httpx2 import ASGITransport, AsyncClient
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware, _find_route_handler
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.routing import Mount

from app.core import audit_context, identify
from app.core.config import settings
from app.core.plugin_access_token import seal_install_token
from app.core.rate_limit import (
    _default_limits,
    build_limiter,
    get_user_or_ip_key,
    limiter,
)
from app.core.routing import MOUNTED, route_endpoint
from app.core.security import (
    SESSION_COOKIE_NAME,
    create_upload_token,
    mint_access_token,
)
from app.main import app
from app.testing import create_user, get_auth_headers, in_request_tasks


def test_the_default_limits_are_derived_from_the_setting(monkeypatch):
    for configured, expected in (
        ("100/minute", ["100/minute"]),
        # An empty value means "no global default" — and must NOT be passed to
        # slowapi as ``[""]`` (which raises ValueError during parsing).
        ("", []),
        ("   ", []),
    ):
        monkeypatch.setattr(settings, "RATE_LIMIT_DEFAULT", configured)
        assert _default_limits() == expected, configured
        # A limiter built from it constructs without error.
        built = build_limiter(settings.RATE_LIMIT_STORAGE_URI)
        assert len(built._default_limits) == len(expected), configured


def _scope(path: str, method: str = "GET", host=app) -> dict:
    return {
        "type": "http",
        "method": method,
        "path": path,
        "headers": [],
        "root_path": "",
        "app": host,
    }


def test_the_middleware_reads_the_route_the_router_runs():
    """Upstream picks one by scanning every route and keeping the LAST that
    matches; this app ends with a catch-all serving the SPA, which matches
    everything. ``route_endpoint`` resolves the way the router does instead,
    once for every layer that asks (the body bound and the default limit).

    A mount carries no endpoint. That must not read back as "no route", which
    slowapi treats as exempt — a whole mounted surface would lose the default
    limit. Built here rather than read off the app so the case is covered
    whether or not this configuration mounts anything."""
    assert route_endpoint(_scope("/api/v1/version")).__name__ == "get_version"
    assert route_endpoint(_scope("/api/v1/readyz")).__name__ == "readyz"
    assert route_endpoint(_scope("/api/v1/version", method="DELETE")) is None

    scope = _scope("/api/v1/version")
    first = route_endpoint(scope)
    scope["app"] = Starlette()
    assert route_endpoint(scope) is first

    # Pins why this app cannot use the stock middleware. Should a later
    # slowapi resolve first-match, this fails and the override can go.
    upstream = _scope("/api/v1/version")
    del upstream["app"]
    assert _find_route_handler(app.routes, upstream).__name__ == "serve_spa"

    host = Starlette(routes=[Mount("/sub", app=Starlette())])
    assert route_endpoint(_scope("/sub/anything", host=host)) is MOUNTED


def _burst_app(burst_limiter: Limiter) -> FastAPI:
    burst_app = FastAPI()
    burst_app.state.limiter = burst_limiter
    burst_app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
    burst_app.add_middleware(SlowAPIMiddleware)

    @burst_app.get("/undecorated")
    async def undecorated() -> dict[str, bool]:
        return {"ok": True}

    return burst_app


# slowapi announces the fallback with the deprecated ``Logger.warn``.
@pytest.mark.filterwarnings("ignore:The 'warn' method is deprecated:DeprecationWarning")
async def test_the_default_limit_throttles_an_undecorated_route(monkeypatch):
    """Built on a throwaway app + a fresh Limiter (its own in-memory storage),
    so it shares no state with the suite-wide limiter and can't flake against
    other tests' requests. Enabled here on purpose; the suite-wide limiter
    stays off.

    With RATE_LIMIT_DEFAULT unset, undecorated routes are unthrottled. With
    the shared storage down, the limits are counted in memory rather than
    every request failing."""
    unthrottled = _burst_app(
        Limiter(
            key_func=lambda request: "fixed-test-key",
            default_limits=[],
            storage_uri="memory://",
        )
    )
    transport = ASGITransport(app=in_request_tasks(unthrottled))
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        statuses = [(await c.get("/undecorated")).status_code for _ in range(10)]
    assert all(code == 200 for code in statuses)

    monkeypatch.setattr(settings, "RATE_LIMIT_DEFAULT", "3/minute")
    unreachable = build_limiter("redis://127.0.0.1:1/0")
    transport = ASGITransport(app=in_request_tasks(_burst_app(unreachable)))
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        statuses = [(await c.get("/undecorated")).status_code for _ in range(5)]
    assert unreachable._storage_dead
    assert statuses == [200, 200, 200, 429, 429]


def _session_token(subject: str) -> str:
    token, _ = mint_access_token(
        subject=subject,
        token_version=0,
        session_id=uuid.uuid4(),
        amr=["pwd"],
        satisfied_providers=[],
    )
    return token


def _install_token() -> str:
    token, _ = seal_install_token(
        guild_id=7,
        install_id=3,
        client_id="acme.widgets",
        scopes=frozenset(),
        initiative_id=None,
    )
    return token


def _request(
    *,
    user_id: int | None = None,
    headers: list[tuple[bytes, bytes]] | None = None,
    query: bytes = b"",
) -> Request:
    request = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/",
            "headers": headers or [],
            "query_string": query,
        }
    )
    if user_id is not None:
        request.state.user_id = user_id
    return request


def _bearer(token: str) -> Request:
    return _request(headers=[(b"authorization", f"Bearer {token}".encode())])


def test_every_limit_is_keyed_by_the_account_where_there_is_one():
    """Several accounts commonly share one address, so the account is the
    counter rather than the address it arrived from — the one the request was
    admitted as, or before that, the one its credential names. The address is
    the one the request's context holds, as the outermost middleware reads
    it."""
    assert limiter._key_func is get_user_or_ip_key
    upload = "app.api.v1.platform_endpoints.auth.issue_upload_token"
    assert all(
        limit.key_func is get_user_or_ip_key for limit in limiter._route_limits[upload]
    )

    _, context = audit_context.begin(request_id="x", source_ip="198.51.100.7")
    try:
        # A session is counted by its subject before it is admitted.
        assert get_user_or_ip_key(_bearer(_session_token("ref-1"))) == "subject:ref-1"
        # A token that fails its check is counted by address.
        forged = jwt.encode({"sub": "ref-1"}, "x" * 32, algorithm="HS256")
        assert get_user_or_ip_key(_bearer(forged)) == "198.51.100.7"
        assert get_user_or_ip_key(_bearer("junk")) == "198.51.100.7"
        # An upload token in the URL is counted by its account.
        token, _ = create_upload_token(user_id=9)
        assert get_user_or_ip_key(_request(query=f"token={token}".encode())) == (
            "user:9"
        )
        # An installed plug-in's token is counted by its install, and read
        # only as a bearer.
        assert get_user_or_ip_key(_bearer(_install_token())) == (
            "install:acme.widgets:7:3"
        )
        cookie = f"{SESSION_COOKIE_NAME}={_install_token()}".encode()
        assert get_user_or_ip_key(_request(headers=[(b"cookie", cookie)])) == (
            "198.51.100.7"
        )
        # A signed-in account is its own counter, and an admitted plug-in is
        # counted by client and install.
        assert get_user_or_ip_key(_request(user_id=42)) == "user:42"
        request = _request()
        request.state.plugin_install = ("acme.widgets", 7, 3)
        assert get_user_or_ip_key(request) == "install:acme.widgets:7:3"
        # The address is the counter when nobody is named.
        assert get_user_or_ip_key(_request()) == "198.51.100.7"
    finally:
        audit_context.end(context)
    _, context = audit_context.begin(request_id="y", source_ip="testclient")
    try:
        assert get_user_or_ip_key(_request()) == "127.0.0.1"
    finally:
        audit_context.end(context)


async def test_the_default_limit_on_the_real_app(
    client, session, monkeypatch, rate_limit_of_one_per_minute
):
    """What the default does on the app as assembled, catch-all and all,
    through the real router, where slowapi's last-match resolution does not
    land on the right route.

    - A route carrying ``@limiter.limit`` is left to its decorator rather than
      also counted against the default, so one set ABOVE the default is not
      quietly held down to it: ``/auth/upload-token`` asks for 60 a minute.
    - An undecorated route takes the default, counted per account; a junk
      credential shares the address with none.
    - The default limit reads the credential before the dependencies run, and
      they read what it read rather than decoding it again.
    - An exempt route takes no limit, and neither does a built file; a path
      that falls back to the index is counted like any other request."""
    from app import main

    first = get_auth_headers(await create_user(session))
    second = get_auth_headers(await create_user(session))
    for _ in range(2):
        response = await client.post("/api/v1/auth/upload-token", headers=first)
        assert response.status_code == 200, response.text

    assert (await client.get("/api/v1/version", headers=first)).status_code == 200
    assert (await client.get("/api/v1/version", headers=first)).status_code == 429
    assert (await client.get("/api/v1/version", headers=second)).status_code == 200
    junk = {"Authorization": "Bearer junk"}
    assert (await client.get("/api/v1/version", headers=junk)).status_code == 200
    assert (await client.get("/api/v1/version")).status_code == 429

    decoded: list[str] = []
    decode = identify.decode_session_token

    def _counting(token: str):
        decoded.append(token)
        return decode(token)

    monkeypatch.setattr(identify, "decode_session_token", _counting)
    response = await client.get("/api/v1/me", headers=second)
    assert response.status_code == 200, response.text
    assert len(decoded) == 1

    assert (await client.get("/api/v1/healthz")).status_code == 200
    assert (await client.get("/api/v1/healthz")).status_code == 200

    built = main.static_path / "assets" / f"limit-{uuid.uuid4().hex}.js"
    built.parent.mkdir(parents=True, exist_ok=True)
    built.write_text("")
    try:
        for _ in range(2):
            assert (await client.get(f"/assets/{built.name}")).status_code == 200
    finally:
        built.unlink(missing_ok=True)
    assert (await client.get("/no-such-page")).status_code != 429
    assert (await client.get("/no-such-page")).status_code == 429
