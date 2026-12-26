"""The app as the server runs it."""

from __future__ import annotations

import asyncio
import contextvars
import gzip
import json
from functools import cache
from typing import Any

from fastapi.routing import APIRoute, iter_route_contexts

from app.api.openapi import refusals_of
from app.api.refusals import Codes, declared
from app.core import audit_context
from app.core.errors import PROBLEM_JSON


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


@cache
def _declared(app: Any) -> dict[tuple[str, str | None], Codes]:
    """What each route that declares its refusals can refuse with."""
    return {
        (method, route.path_format): declared(refusals_of(route, method))
        for route in iter_route_contexts(list(app.routes))
        if isinstance(route.original_route, APIRoute)
        and declared(route.original_route.responses)
        for method in route.methods or ()
    }


def refusals_declared(app: Any) -> Any:
    """The app, failing the test when a route that declares its refusals
    (``app/api/refusals.py``) answers a code it doesn't declare."""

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

        await in_request_tasks(app)(scope, receive, heard)
        where = scope.get("method"), audit_context.route_of(scope)
        codes = _declared(app).get(where) if body else None
        if codes is None:
            return
        if body.startswith(b"\x1f\x8b"):
            body = gzip.decompress(body)
        code = json.loads(body).get("code")
        assert code is None or status >= 500 or code in codes.get(status, ()), (
            f"{where[0]} {where[1]} answered {status} {code}, which its "
            "responses=refuses(...) doesn't declare."
        )

    return serve
