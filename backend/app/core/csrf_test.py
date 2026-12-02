"""Origin checking for cookie-authenticated writes.

Each case is a request shape a browser can actually produce, including a
multipart form post from another origin -- which is a simple request, so no
preflight is involved and CORS is not what decides it.
"""

from __future__ import annotations

import pytest
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from app.core.config import settings
from app.core.csrf import CSRF_ERROR_CODE, CsrfOriginMiddleware
from app.core.security import SESSION_COOKIE_NAME

SERVED = "https://app.example.test"


async def _write(request):
    return JSONResponse({"wrote": True})


@pytest.fixture
def client(monkeypatch) -> TestClient:
    monkeypatch.setattr(
        type(settings), "cors_origins", property(lambda _self: [SERVED])
    )
    app = Starlette(
        routes=[
            Route("/write", _write, methods=["POST", "PUT", "PATCH", "DELETE"]),
            Route("/read", _write, methods=["GET"]),
        ]
    )
    app.add_middleware(CsrfOriginMiddleware)
    return TestClient(app)


_SESSION = SESSION_COOKIE_NAME
_ATTACKER = {"origin": "https://attacker.test"}

#: (case, cookie, method, path, request keywords, status). Each is a request
#: shape a browser can actually produce.
_CASES = [
    # A form on another origin, multipart so no preflight is involved, with
    # the session cookie attached as a browser would attach it.
    (
        "cross-site form post",
        _SESSION,
        "POST",
        "/write",
        {
            "files": {"file": ("x.png", b"data", "image/png")},
            "headers": {**_ATTACKER, "sec-fetch-site": "cross-site"},
        },
        403,
    ),
    # Browsers send Origin on an unsafe method as a matter of course, so its
    # absence is not an answer of yes.
    ("no origin at all", _SESSION, "POST", "/write", {"json": {}}, 403),
    # Every unsafe method, so the rule does not depend on which verb a route
    # happens to use.
    *(
        (
            f"cross-site {method}",
            _SESSION,
            method,
            "/write",
            {"headers": _ATTACKER},
            403,
        )
        for method in ("POST", "PUT", "PATCH", "DELETE")
    ),
    (
        "same origin",
        _SESSION,
        "POST",
        "/write",
        {"json": {}, "headers": {"origin": SERVED, "sec-fetch-site": "same-origin"}},
        200,
    ),
    # The SPA hosted somewhere other than the API. Sec-Fetch-Site says
    # cross-site and it is legitimate; the allowlist is what distinguishes it,
    # and it is the same list CORS already credentials.
    (
        "split-origin deployment",
        _SESSION,
        "POST",
        "/write",
        {"json": {}, "headers": {"origin": SERVED, "sec-fetch-site": "cross-site"}},
        200,
    ),
    # Browsers send no Sec-Fetch-* to an origin they do not consider
    # trustworthy, so a deployment reached over plain HTTP at a LAN name gets
    # no conclusive answer -- and its Origin is not the configured APP_URL
    # either. The Host it was addressed to is what settles it (issue #1857).
    (
        "plain http deployment",
        _SESSION,
        "POST",
        "/write",
        {
            "json": {},
            "headers": {"origin": "http://nas.local:8173", "host": "nas.local:8173"},
        },
        200,
    ),
    # The fallback compares the two; it does not stop asking.
    (
        "another origin without fetch metadata",
        _SESSION,
        "POST",
        "/write",
        {
            "json": {},
            "headers": {"origin": "http://attacker.test", "host": "nas.local:8173"},
        },
        403,
    ),
    (
        "another port on the same host",
        _SESSION,
        "POST",
        "/write",
        {
            "json": {},
            "headers": {"origin": "http://nas.local:9999", "host": "nas.local:8173"},
        },
        403,
    ),
    # A browser that did answer is not second-guessed: cross-site is an answer
    # of no, whatever the Host happens to say.
    (
        "fetch metadata over the host comparison",
        _SESSION,
        "POST",
        "/write",
        {
            "json": {},
            "headers": {
                "origin": "http://nas.local:8173",
                "host": "nas.local:8173",
                "sec-fetch-site": "cross-site",
            },
        },
        403,
    ),
    # The proxy terminates TLS and was not asked to forward the scheme, so the
    # server sees http while the page was served over https. Same host, and
    # the browser would not have sent the request at all were it not.
    (
        "tls page behind a proxy that drops the scheme",
        _SESSION,
        "POST",
        "/write",
        {"json": {}, "headers": {"origin": "https://nas.local", "host": "nas.local"}},
        200,
    ),
    # Same-site includes sibling subdomains, which is wider than the allowlist
    # this is meant to match.
    (
        "same site",
        _SESSION,
        "POST",
        "/write",
        {
            "json": {},
            "headers": {
                "origin": "https://other.example.test",
                "sec-fetch-site": "same-site",
            },
        },
        403,
    ),
    # Bearer tokens, API keys and device tokens are out of scope here; asking
    # them for an Origin would break API scripts and mobile shells for nothing.
    # Another scheme authenticates nothing, so beside it the cookie is still
    # what the request is authenticated by, and it is asked.
    (
        "bearer",
        _SESSION,
        "POST",
        "/write",
        {"json": {}, "headers": {"authorization": "bearer a-token"}},
        200,
    ),
    (
        "basic",
        _SESSION,
        "POST",
        "/write",
        {"json": {}, "headers": {"authorization": "Basic a-token"}},
        403,
    ),
    # No session cookie, so this has nothing to say about it. Whether the
    # request is allowed is the authentication layer's decision, and a 403
    # from here would hide the 401 that explains it.
    ("anonymous", None, "POST", "/write", {"json": {}, "headers": _ATTACKER}, 200),
    ("a read", _SESSION, "GET", "/read", {"headers": _ATTACKER}, 200),
    # Whole-name comparison: `x_session_token` contains the session cookie's
    # name without being it.
    (
        "a cookie merely ending in the session name",
        f"x_{SESSION_COOKIE_NAME}",
        "POST",
        "/write",
        {"json": {}, "headers": _ATTACKER},
        200,
    ),
]


def test_a_cookie_authenticated_write_must_come_from_the_served_origin(client):
    """A refusal is counted by the security rules and not written down."""
    from app.services.platform import security_signals

    security_signals.discard()
    try:
        for case, cookie, method, path, kwargs, status in _CASES:
            client.cookies.clear()
            if cookie is not None:
                client.cookies.set(cookie, "a-session")
            response = client.request(method, path, **kwargs)
            assert response.status_code == status, case
            if status == 403:
                assert response.json()["detail"] == CSRF_ERROR_CODE, case
        assert "csrf_burst" in security_signals._counts.rules
    finally:
        security_signals.discard()

    # Same host, different scheme: a different origin, and the one direction
    # the host comparison must not wave through.
    app = Starlette(routes=[Route("/write", _write, methods=["POST"])])
    app.add_middleware(CsrfOriginMiddleware)
    tls_client = TestClient(app, base_url="https://nas.local")
    tls_client.cookies.set(SESSION_COOKIE_NAME, "a-session")
    response = tls_client.post(
        "/write", json={}, headers={"origin": "http://nas.local"}
    )
    assert response.status_code == 403


# --- WebSocket handshakes ----------------------------------------------------
#
# WebSockets carry the session cookie and are not bound by the same-origin
# policy, and five routes fall back to that cookie when the first message
# supplies no token (collaboration, tool rows, events, queues, notifications).
# The HTTP rule above does not reach them: the middleware returned early on any
# non-HTTP scope.


def _ws_scope(
    *,
    cookie: str | None = None,
    origin: str | None = None,
    host: str | None = None,
    scheme: str = "ws",
) -> dict:
    headers = []
    if cookie is not None:
        headers.append((b"cookie", cookie.encode()))
    if origin is not None:
        headers.append((b"origin", origin.encode()))
    if host is not None:
        headers.append((b"host", host.encode()))
    return {
        "type": "websocket",
        "path": "/ws",
        "scheme": scheme,
        "headers": headers,
    }


async def _handshake(scope: dict) -> list[dict]:
    """Drive one handshake through the middleware and collect what it sent."""
    sent: list[dict] = []
    connected = {"value": False}

    async def app(_scope, _receive, send):
        connected["value"] = True
        await send({"type": "websocket.accept"})

    async def receive():
        return {"type": "websocket.connect"}

    async def send(message):
        sent.append(message)

    await CsrfOriginMiddleware(app)(scope, receive, send)
    return [*sent, {"reached_plugin": connected["value"]}]


async def test_a_websocket_handshake_with_a_session_cookie_is_held_to_the_origin(
    monkeypatch,
):
    """A plain-HTTP handshake is the other half of issue #1857: the same
    deployment's event stream, which carries no fetch metadata to an
    untrusted origin either. A handshake without a session cookie is a
    token-authenticated client; whether it may connect is the route's
    decision, and refusing it here would hide that answer."""
    monkeypatch.setattr(type(settings), "cors_origins", property(lambda _s: [SERVED]))
    cookie = f"{SESSION_COOKIE_NAME}=a-session"
    for case, scope, connects in (
        ("cross-site", _ws_scope(cookie=cookie, origin="https://attacker.test"), False),
        ("same origin", _ws_scope(cookie=cookie, origin=SERVED), True),
        (
            "plain http on the host comparison",
            _ws_scope(
                cookie=cookie, origin="http://nas.local:8173", host="nas.local:8173"
            ),
            True,
        ),
        (
            "another origin on the same host",
            _ws_scope(
                cookie=cookie, origin="http://attacker.test", host="nas.local:8173"
            ),
            False,
        ),
        ("no session cookie", _ws_scope(origin="https://attacker.test"), True),
    ):
        result = await _handshake(scope)
        assert result[-1]["reached_plugin"] is connects, case
        if not connects:
            assert result[0]["type"] == "websocket.close", case
