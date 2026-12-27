"""Built files answered before the routing."""

from __future__ import annotations

from pathlib import Path

from starlette.responses import PlainTextResponse
from starlette.testclient import TestClient
from starlette.types import Receive, Scope, Send

from app.core import audit_context
from app.core.static_files import BuiltFilesMiddleware, _is_wasm_worker_asset


def test_wasm_worker_match_names_only_those_files() -> None:
    match = _is_wasm_worker_asset
    # The widget sandbox (QuickJS) and the direct message ratchet (vodozemac),
    # bundled by Vite as classic scripts; pdf.js ships an ES module and is
    # emitted under its own version rather than a content hash.
    assert match("assets/workers/sandbox.worker-DQURGIoN.js")
    assert match("assets/workers/ratchet.worker-DQURGIoN.js")
    assert match("assets/workers/formula.worker-DQURGIoN.js")
    assert match("assets/workers/pdf.worker-6.3.289.mjs")

    # Every other built file is an ordinary asset: another worker, a worker
    # whose name merely starts the same way, anything nested under a directory
    # that starts with the name, the sourcemap, and the app's own chunks.
    assert not match("assets/workers/other.worker-DQURGIoN.js")
    assert not match("assets/workers/worker-DQURGIoN.js")
    assert not match("assets/workers/sandbox.worker-DQURGIoN/payload.js")
    assert not match("assets/workers/ratchet.worker-DQURGIoN/payload.js")
    assert not match("assets/workers/pdf.worker-6.3.289/payload.mjs")
    assert not match("assets/workers/sandbox.worker-DQURGIoN.js.map")
    assert not match("assets/workers/pdf.worker-6.3.289.mjs.map")
    assert not match("assets/index-lSaaosYz.js")
    assert not match("assets/workers/")

    # The WebAssembly modules the pdf.js worker fetches are data, not script —
    # `script-src` never applies to them, and they take the app-wide policy.
    assert not match("assets/pdfjs-wasm/6.3.289/jbig2.wasm")
    assert not match("assets/pdfjs-wasm/6.3.289/jbig2_nowasm_fallback.js")


def _skip_api(key: str) -> bool:
    return key.startswith("api/")


def test_only_files_inside_the_directory_are_answered(tmp_path: Path) -> None:
    root = tmp_path / "static"
    (root / "api").mkdir(parents=True)
    (root / "api" / "answer.json").write_text("{}")
    (root / "index.html").write_text("<!doctype html>\n")
    (root / "assets").mkdir()
    (root / "assets" / "app.js").write_text("js")
    # Nothing outside the directory is answered, by a link or by a path.
    (tmp_path / "secret.txt").write_text("secret")
    (root / "leak.txt").symlink_to(tmp_path / "secret.txt")

    layer = BuiltFilesMiddleware(
        PlainTextResponse("the app"), root=root, skip=_skip_api
    )

    assert layer.response("assets/app.js") is not None
    for kept in (
        "api/answer.json",
        "index.html",
        "assets",
        "leak.txt",
        "../secret.txt",
        str(tmp_path / "secret.txt"),
        "nul\x00.js",
    ):
        assert layer.response(kept) is None, kept


def test_a_built_file_goes_out_with_its_headers(tmp_path: Path) -> None:
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "app.js").write_bytes(b"plain")
    (tmp_path / "manifest.webmanifest").write_bytes(b"{}")
    passed: list[str] = []
    routes: list[str | None] = []

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        passed.append(scope["path"])
        await PlainTextResponse("the app")(scope, receive, send)

    layer = BuiltFilesMiddleware(app, root=tmp_path, skip=_skip_api)

    async def counted(scope: Scope, receive: Receive, send: Send) -> None:
        await layer(scope, receive, send)
        routes.append(audit_context.route_of(scope))

    client = TestClient(counted)

    answer = client.get("/assets/app.js")
    assert (answer.status_code, answer.content) == (200, b"plain")
    assert answer.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert answer.headers["content-type"].startswith("text/javascript")
    head = client.head("/assets/app.js")
    assert (head.status_code, head.content) == (200, b"")

    # Outside assets/ a name is not a hash, so a browser asks again sooner.
    answer = client.get("/manifest.webmanifest")
    assert answer.headers["cache-control"] == "public, max-age=3600"

    # A file put in a mounted folder while the app runs is answered at once,
    # and as it is after being replaced.
    (tmp_path / "marketplace").mkdir()
    (tmp_path / "marketplace" / "art.svg").write_text("<svg/>")
    answer = client.get("/marketplace/art.svg")
    assert (answer.status_code, answer.content) == (200, b"<svg/>")
    (tmp_path / "marketplace" / "art.svg").write_text("<svg>replaced</svg>")
    answer = client.get("/marketplace/art.svg")
    assert answer.content == b"<svg>replaced</svg>"
    assert answer.headers["content-length"] == str(len(answer.content))
    assert passed == []
    assert set(routes) == {"/{full_path:path}"}

    # Anything else is the app's, a file removed since included.
    (tmp_path / "marketplace" / "art.svg").unlink()
    for answer in (
        client.post("/assets/app.js"),
        client.get("/assets/missing.js"),
        client.get("/marketplace/art.svg"),
    ):
        assert answer.text == "the app"
    assert passed == [
        "/assets/app.js",
        "/assets/missing.js",
        "/marketplace/art.svg",
    ]
