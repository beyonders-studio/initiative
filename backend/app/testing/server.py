"""The app as the server runs it."""

from __future__ import annotations

import asyncio
import contextvars
import gzip
import json
from typing import Any

from app.api.openapi import listed_refusals, refusals_of
from app.core import audit_context
from app.core.errors import PROBLEM_JSON, is_code
from app.core.routing import route_endpoint


def in_request_tasks(app: Any) -> Any:
    """``app`` with each request run in a task of its own, as uvicorn runs it.

    What a request sets in a context variable stays in that request, rather
    than reaching the test that sent it or the next request. The task starts
    from a copy of the test's context, so what a fixture set there is read as
    before.
    """

    async def serve(scope: dict, receive: Any, send: Any) -> None:
        await asyncio.create_task(
            app(scope, receive, send), context=contextvars.copy_context()
        )

    return serve


def refusals_listed(app: Any) -> Any:
    """``app``, failing the test when a route refuses with a code its entry in
    the API's document doesn't list (``app/api/refusals.json``)."""

    async def serve(scope: dict, receive: Any, send: Any) -> None:
        status, media, body = 0, "", b""

        async def heard(message: dict) -> None:
            nonlocal status, media, body
            if message["type"] == "http.response.start":
                status = message["status"]
                media = dict(message["headers"]).get(b"content-type", b"").decode()
            elif message["type"] == "http.response.body" and media == PROBLEM_JSON:
                body += message.get("body", b"")
            await send(message)

        await app(scope, receive, heard)
        path = audit_context.route_of(scope) if body else None
        if body.startswith(b"\x1f\x8b"):
            body = gzip.decompress(body)
        code = json.loads(body).get("code") if path else None
        endpoint = route_endpoint(scope) if is_code(code) else None
        method = scope["method"]
        if not endpoint or f"{method} {path}" not in listed_refusals():
            return
        listed = refusals_of(method, path, endpoint, checked=True)
        assert code in listed.get(str(status), ()), (
            f"{method} {path} answered {status} {code}, which its entry in "
            "app/api/refusals.json doesn't list. Run scripts/ci/check codegen; "
            "if it still doesn't, scripts/build_refusals.py can't see where the "
            "code is raised."
        )

    return serve
