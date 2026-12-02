"""Which responses are gzipped."""

from __future__ import annotations

from starlette.applications import Starlette
from starlette.responses import Response
from starlette.routing import Route
from starlette.testclient import TestClient

from app.core.compression import TextCompressionMiddleware, compressible

_BODY = b"x" * 4096


def _client() -> TestClient:
    def answer(media_type: str, status: int = 200):
        return lambda _request: Response(
            _BODY, status_code=status, media_type=media_type
        )

    app = Starlette(
        routes=[
            Route("/json", answer("application/json")),
            Route("/picture", answer("image/png")),
            Route("/document", answer("application/pdf")),
            Route("/part", answer("text/csv", 206)),
            Route("/small", lambda _r: Response(b"{}", media_type="application/json")),
        ]
    )
    app.add_middleware(TextCompressionMiddleware, minimum_size=1024, compresslevel=6)
    return TestClient(app)


def test_only_text_worth_shrinking_is_gzipped():
    """Text-like types shrink, and only for a client that takes gzip at a
    quality above zero."""
    client = _client()
    for path, gzipped in (
        ("/json", True),
        ("/picture", False),
        ("/document", False),
        ("/part", False),
        ("/small", False),
    ):
        response = client.get(path, headers={"Accept-Encoding": "gzip"})
        assert response.status_code == (206 if path == "/part" else 200), path
        assert (response.headers.get("content-encoding") == "gzip") is gzipped, path
        if path != "/small":
            assert response.content == _BODY, path

    for accept, takes in (
        ("gzip", True),
        ("br, gzip;q=0.5", True),
        ("*", True),
        ("identity", False),
        ("gzip;q=0, identity", False),
        ("*;q=0", False),
        ("gzip;q=0, *", False),
        ("gzip;q=nope", False),
        ("", False),
    ):
        response = client.get("/json", headers={"Accept-Encoding": accept})
        assert (response.headers.get("content-encoding") == "gzip") is takes, accept

    for content_type, shrinks in (
        ("application/json", True),
        ("text/html; charset=utf-8", True),
        ("image/svg+xml", True),
        ("application/vnd.api+json", True),
        ("text/event-stream", False),
        ("application/jsonl", False),
        ("video/mp4", False),
        ("application/zip", False),
    ):
        assert compressible(content_type) is shrinks, content_type
