"""Tests for app-level exception handlers in app.main."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import jwt
import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute, iter_route_contexts
from fastapi.testclient import TestClient
from httpx2 import ASGITransport, AsyncClient
from sqlmodel.ext.asyncio.session import AsyncSession
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route

import app.main as main_module
from app.core import audit_context, front_door
from app.core.config import API_V1_STR, Settings, settings
from app.core.errors import (
    ERRORS_PAGE,
    PROBLEM_JSON,
    CodedError,
    validation_problem,
)
from app.core.messages import AuthMessages, CommonMessages, KindMessages
from app.core.security import SESSION_COOKIE_NAME
from app.main import (
    McpMiddleware,
    SecurityHeadersMiddleware,
    coded_error_handler,
)
from app.testing import (
    captcha_switched_on,
    create_plugin_service_registration,
    in_request_tasks,
)


async def test_coded_error_is_answered_with_its_code_and_status() -> None:
    assert main_module.app.exception_handlers[CodedError] is coded_error_handler

    response = await coded_error_handler(None, CodedError("SOME_REFUSAL", 409))

    assert response.status_code == 409
    assert response.media_type == PROBLEM_JSON
    # A code with no wording carries no sentence.
    assert json.loads(response.body) == {
        "type": f"{ERRORS_PAGE}#SOME_REFUSAL",
        "title": "Conflict",
        "status": 409,
        "code": "SOME_REFUSAL",
    }

    with_params = await coded_error_handler(
        None, CodedError(KindMessages.NOT_FOUND, 404, params={"kind": "file"})
    )
    assert json.loads(with_params.body) == {
        "type": f"{ERRORS_PAGE}#NOT_FOUND",
        "title": "Not Found",
        "status": 404,
        "detail": "File not found",
        "code": "NOT_FOUND",
        "params": {"kind": "file"},
    }


async def test_a_refusal_in_the_frameworks_words_has_no_code(
    client: AsyncClient,
) -> None:
    response = await client.get("/api/v1/no-such-route")

    assert response.headers["content-type"] == PROBLEM_JSON
    assert response.json() == {
        "title": "Not Found",
        "status": 404,
        "detail": "Not Found",
    }


async def test_a_request_past_a_limit_is_told_when_to_try_again(
    client: AsyncClient, rate_limit_of_one_per_minute: None
) -> None:
    await client.get("/api/v1/communities")
    refused = await client.get("/api/v1/communities")

    assert refused.status_code == 429
    assert refused.json()["code"] == AuthMessages.RATE_LIMITED
    assert 1 <= int(refused.headers["Retry-After"]) <= 60


async def test_a_coded_5xx_writes_what_failed_and_names_its_request(
    caplog: pytest.LogCaptureFixture,
) -> None:
    context, token = audit_context.begin(request_id="req-1")
    try:
        with caplog.at_level(logging.WARNING, logger=main_module.__name__):
            await coded_error_handler(
                None, CodedError("SOME_FAILURE", 502, detail="plug-in answered 403")
            )
            await coded_error_handler(None, CodedError("SOME_REFUSAL", 409))
    finally:
        audit_context.end(token)

    assert context.refusal == "SOME_REFUSAL"
    (record,) = caplog.records
    assert record.levelname == "WARNING"
    assert record.getMessage() == "SOME_FAILURE answered 502: plug-in answered 403"


async def test_responses_carry_content_security_policy(client: AsyncClient) -> None:
    # The CSP middleware must attach an enforced policy to served responses.
    resp = await client.get("/api/v1/config")
    csp = resp.headers.get("content-security-policy", "")
    assert "default-src 'self'" in csp
    assert "script-src 'self'" in csp
    assert "object-src 'none'" in csp
    # The suite's APP_URL is http, so the live app must not emit HSTS.
    assert "strict-transport-security" not in resp.headers


async def test_csp_admits_the_stored_captcha_provider(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The provider is a setting, so the header follows the stored value rather
    # than the env the process started with.
    monkeypatch.setattr(settings, "CAPTCHA_PROVIDER", None)
    with captcha_switched_on():
        resp = await client.get("/api/v1/config")
    assert "https://*.hcaptcha.com" in resp.headers.get("content-security-policy", "")


# --- WebAssembly worker assets (WebAssembly is named on these responses only) ---


async def test_only_the_wasm_worker_assets_carry_their_policy(
    client: AsyncClient,
) -> None:
    # End-to-end through the app: the worker bundle answers with the
    # WebAssembly policy, and the chunk next to it answers with the app-wide one.
    # Both filenames carry the stem: the static directory is shared with other
    # xdist workers, so a name common to two runs would be deleted out from
    # under whichever is still reading it.
    for stem, suffix in (
        ("sandbox.worker", ".js"),
        ("ratchet.worker", ".js"),
        ("pdf.worker", ".mjs"),
    ):
        assets = main_module.static_path / "assets"
        worker = assets / "workers" / f"{stem}-t3st{suffix}"
        ordinary = assets / f"index-{stem}-t3st{suffix}"
        worker.parent.mkdir(parents=True, exist_ok=True)
        ordinary.parent.mkdir(parents=True, exist_ok=True)
        worker.write_text("// wasm worker\n")
        ordinary.write_text("// app chunk\n")
        try:
            worker_resp = await client.get(f"/assets/workers/{worker.name}")
            other_resp = await client.get(f"/assets/{ordinary.name}")
        finally:
            worker.unlink(missing_ok=True)
            ordinary.unlink(missing_ok=True)

        assert worker_resp.status_code == 200, stem
        worker_csp = worker_resp.headers.get("content-security-policy", "")
        assert worker_csp == settings.wasm_worker_content_security_policy, stem

        assert other_resp.status_code == 200, stem
        other_csp = other_resp.headers.get("content-security-policy", "")
        assert "'wasm-unsafe-eval'" not in other_csp, stem
        assert "script-src 'self'" in other_csp, stem


@pytest.mark.always
def test_every_route_but_the_pages_sits_under_a_reserved_path() -> None:
    # The built files are answered before the routing, leaving the app only
    # its reserved paths: a route outside them would lose to a file of its name.
    outside = {
        context.path
        for context in iter_route_contexts(main_module.app.router.routes)
        if not main_module._is_reserved_path(context.path.split("{")[0])
    }
    assert outside == {"/{full_path:path}"}


# --- The registered plug-in frame origins (named on documents, and only there) ---


async def test_every_document_frames_the_registered_plugins(
    client: AsyncClient, session: AsyncSession
) -> None:
    """One header, whatever the route. A plug-in opens the same way from a guild
    page, from inside an initiative, and from a tab the SPA navigated to after
    loading somewhere else — so the permission cannot be a property of which
    document the browser happened to ask for."""
    await create_plugin_service_registration(
        session,
        public_id="tests.framed",
        base_url="https://framed.example.test",
        allowed_origins=["https://framed.example.test"],
    )
    index = main_module.static_index_path
    # A real build leaves one here; only a run without one writes and removes it.
    written = not index.is_file()
    if written:
        index.parent.mkdir(parents=True, exist_ok=True)
        index.write_text("<!doctype html>\n")
    try:
        documents = [
            await client.get(route)
            for route in ("/c/7/plugins/12", "/c/7/initiatives/3/plugins/12", "/")
        ]
        api = await client.get("/api/v1/config")
    finally:
        if written:
            index.unlink(missing_ok=True)

    for document in documents:
        assert document.status_code == 200, document.url
        assert "https://framed.example.test" in document.headers.get(
            "content-security-policy", ""
        ), document.url
    # Only a document frames anything, so every other response is unchanged.
    assert "https://framed.example.test" not in api.headers.get(
        "content-security-policy", ""
    )


async def test_the_front_page_goes_only_to_a_visit_without_a_session(
    client: AsyncClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A member opening the app at its own address isn't sent the front page
    rendered ahead; a visit with no session, a crawler's, is."""
    index = tmp_path / "index.html"
    index.write_text('<html><head></head><body><div id="root"></div></body></html>')
    pages = tmp_path / "pages.json"
    welcome = {"title": "Welcome", "description": "Hello.", "markup": "<h1>Hello</h1>"}
    pages.write_text(
        json.dumps({"plain": {"/welcome": welcome}, "plans": {"/welcome": welcome}})
    )
    monkeypatch.setattr(main_module, "static_index_path", index)
    monkeypatch.setattr(front_door, "PRERENDERED_PAGES", pages)
    front_door.answers.cache_clear()
    try:
        visitor = await client.get("/")
        member = await client.get("/", headers={"Cookie": f"{SESSION_COOKIE_NAME}=x"})
        elsewhere = await client.get("/c/7/projects")
    finally:
        front_door.answers.cache_clear()

    assert "<h1>Hello</h1>" in visitor.text
    assert "<h1>Hello</h1>" not in member.text
    assert "<h1>Hello</h1>" not in elsewhere.text
    for response in (visitor, member, elsewhere):
        assert response.status_code == 200
        assert "frame-src" in response.headers["content-security-policy"]


async def test_register_validation_error_omits_input(client: AsyncClient) -> None:
    # End-to-end: a 422 from a real endpoint must not echo the submitted value.
    resp = await client.post(
        "/api/v1/auth/register",
        json={"email": "not-an-email", "password": "supersecret-no-echo"},
    )
    # FastAPI's default 422 echoes back ``input`` and a pydantic docs ``url``.
    assert resp.status_code == 422
    assert "supersecret-no-echo" not in resp.text
    assert "errors.pydantic.dev" not in resp.text
    body = resp.json()
    assert body["code"] == CommonMessages.REQUEST_INVALID
    assert "#/email" in [error["pointer"] for error in body["errors"]]
    assert all(set(error) == {"detail", "pointer"} for error in body["errors"])


def test_a_validators_own_code_is_the_answers_code() -> None:
    response = validation_problem(
        [
            {"loc": ("query", "limit"), "msg": "Input should be less than 100"},
            {
                "loc": ("body", "a/b", 0),
                "msg": "Value error, FIELD_CANNOT_BE_NULL",
                "ctx": {"error": ValueError("FIELD_CANNOT_BE_NULL")},
            },
            {"loc": (), "msg": "Invalid JSON"},
        ]
    )

    body = json.loads(response.body)
    assert body["code"] == "FIELD_CANNOT_BE_NULL"
    assert body["errors"] == [
        {"detail": "Input should be less than 100", "parameter": "limit"},
        {
            "detail": body["detail"],
            "pointer": "#/a~1b/0",
            "code": "FIELD_CANNOT_BE_NULL",
        },
        {"detail": "Invalid JSON", "pointer": "#"},
    ]


# --- HSTS (Strict-Transport-Security) ---


async def _hsts_for(app_url: str) -> str | None:
    """Run a request through SecurityHeadersMiddleware with the header value
    that ``app_url`` would produce, and return the emitted HSTS header (or None).

    The real ``_STRICT_TRANSPORT_SECURITY`` is computed once at import from the
    process Settings, so this drives the middleware with the value a fresh
    ``Settings(APP_URL=...)`` would have produced — covering both http and https.
    """
    hsts_value = (
        "max-age=63072000; includeSubDomains"
        if Settings(APP_URL=app_url).app_url_is_https
        else None
    )
    probe = FastAPI()
    probe.add_middleware(SecurityHeadersMiddleware)

    @probe.get("/ping")
    async def _ping() -> dict[str, str]:
        return {"ok": "true"}

    # Patch the module-level constant the middleware reads.
    original = main_module._STRICT_TRANSPORT_SECURITY
    main_module._STRICT_TRANSPORT_SECURITY = hsts_value
    try:
        async with AsyncClient(
            transport=ASGITransport(app=in_request_tasks(probe)), base_url="http://test"
        ) as ac:
            resp = await ac.get("/ping")
    finally:
        main_module._STRICT_TRANSPORT_SECURITY = original
    return resp.headers.get("strict-transport-security")


async def test_hsts_emitted_for_https_app_url() -> None:
    # An https APP_URL must yield a long-lived, subdomain-covering HSTS header.
    hsts = await _hsts_for("https://app.example.com")
    assert hsts == "max-age=63072000; includeSubDomains"


# --- API docs ---


async def test_docs_page_serves_scoped_csp(client: AsyncClient) -> None:
    # The custom /docs route relaxes CSP so Swagger's jsDelivr assets load, but
    # the relaxation must stay scoped to that page — /config keeps script-src 'self'.
    docs = await client.get("/api/v1/docs")
    assert docs.status_code == 200
    schema = await client.get("/api/v1/openapi.json")
    assert schema.status_code == 200
    assert schema.json()["info"]["title"]
    docs_csp = docs.headers.get("content-security-policy", "")
    assert "https://cdn.jsdelivr.net" in docs_csp
    assert "https://static.cloudflareinsights.com" in docs_csp

    config_resp = await client.get("/api/v1/config")
    assert config_resp.status_code == 200
    other_csp = config_resp.headers.get("content-security-policy", "")
    assert "script-src" in other_csp
    assert "cdn.jsdelivr.net" not in other_csp.split("script-src")[1].split(";")[0]


def test_mcp_is_served_with_or_without_the_trailing_slash() -> None:
    """Both spellings of the MCP URL reach the mount, and neither redirects.

    ``ENABLE_MCP`` is off in the suite, so this mirrors the wiring in
    ``app.main`` — a sub-app mounted at ``/api/v1/mcp`` whose only route is its
    own root — and drives it over HTTP. ``root_path`` is echoed back because it
    is what the mount resolved, so the two spellings arriving alike is the
    assertion.
    """
    prefix = f"{API_V1_STR}/mcp"

    class _Root:  # a bare ASGI app, as fastmcp's streamable-HTTP handler is
        async def __call__(self, scope, receive, send) -> None:
            await PlainTextResponse(scope["root_path"])(scope, receive, send)

    mounted = FastAPI()
    mounted.mount(prefix, Starlette(routes=[Route("/", endpoint=_Root())]))
    mounted.add_middleware(McpMiddleware, prefix=prefix)

    http = TestClient(mounted, headers={"Authorization": "Bearer ppk_opaque"})
    bare = http.get(prefix, follow_redirects=False)
    slashed = http.get(f"{prefix}/", follow_redirects=False)
    assert bare.status_code == slashed.status_code == 200
    assert bare.text == slashed.text == prefix

    # The rewrite is that one path and nothing around it.
    assert http.get(f"{prefix}other", follow_redirects=False).status_code == 404

    # With no credential, each spelling is challenged to sign in, naming the
    # address as it was asked for; an expired token is told it is invalid.
    anonymous = TestClient(mounted)
    for asked in (prefix, f"{prefix}/"):
        refused = anonymous.post(asked)
        assert refused.status_code == 401
        assert refused.headers["www-authenticate"] == (
            f'Bearer resource_metadata="{settings.APP_URL.rstrip("/")}'
            f'/.well-known/oauth-protected-resource{asked}"'
        )
    unsigned = jwt.encode({"sub": "someone"}, "k" * 32, algorithm="HS256")
    expired = anonymous.post(prefix, headers={"Authorization": f"Bearer {unsigned}"})
    assert expired.status_code == 401
    assert 'error="invalid_token"' in expired.headers["www-authenticate"]


@pytest.mark.always
def test_every_operation_has_its_own_name() -> None:
    names = [
        route.name
        for route in iter_route_contexts(main_module.app.routes)
        if isinstance(route.original_route, APIRoute) and route.include_in_schema
    ]
    assert sorted({n for n in names if names.count(n) > 1}) == []


#: Query parameter names a list does not take, and what it takes instead.
_LIST_PARAM_SPELLINGS = {
    "q": "search",
    "query": "search",
    "offset": "page",
    "skip": "page",
    "per_page": "page_size",
}


@pytest.mark.always
def test_every_list_pages_and_searches_the_same_way() -> None:
    """A list takes ``search`` for its search box and ``page``/``page_size`` for
    its pages, and a paged answer says whether there is more (``has_next``) —
    either itself, or in each group of a grouped answer. A feed that pages by
    ``cursor`` takes ``limit``, and is not a paged list."""
    spec = main_module.app.openapi()
    schemas = spec["components"]["schemas"]

    def resolved(schema: dict) -> dict:
        ref = schema.get("$ref")
        return schemas[ref.rsplit("/", 1)[-1]] if ref else schema

    def says_if_more(schema: dict) -> bool:
        fields = resolved(schema).get("properties", {})
        return "has_next" in fields or any(
            "has_next" in resolved(field.get("items", {})).get("properties", {})
            for field in fields.values()
            if field.get("type") == "array"
        )

    misspelt, unpaired, unpaged = [], [], []
    for path, operations in spec["paths"].items():
        for method, operation in operations.items():
            route = f"{method.upper()} {path}"
            params = {
                p["name"] for p in operation.get("parameters", []) if p["in"] == "query"
            }
            misspelt += [
                f"{route}: {name} -> {_LIST_PARAM_SPELLINGS[name]}"
                for name in sorted(params & _LIST_PARAM_SPELLINGS.keys())
            ]
            if ("page" in params) != ("page_size" in params):
                unpaired.append(route)
            if "page" in params:
                answer = (
                    operation["responses"]
                    .get("200", {})
                    .get("content", {})
                    .get("application/json", {})
                    .get("schema", {})
                )
                if not says_if_more(answer):
                    unpaged.append(route)

    assert misspelt == []
    assert unpaired == []
    # Subclass ``PageMeta`` and build the answer with ``build_paginated_response``.
    assert unpaged == []
