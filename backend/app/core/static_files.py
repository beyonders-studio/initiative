"""The app's own built files, answered before the routing.

A first visit asks for some four hundred of them at once. Through the router,
each was tried against every API route before the SPA's catch-all at the end
answered it, and the burst held the event loop for seconds. Here a file costs a
look on disk. The files are public, named by their content hash and the same
for everyone, so nothing the app decides per request applies to them: the layer
sits inside the security headers and gzip, and ahead of the body bound, the
rate limit and the router.

Each request looks on disk rather than in a list made at startup: an operator
may add, replace or remove files in a folder mounted inside the directory while
the app runs (their marketplace artwork). A file is answered only when it
resolves inside the directory. ``index.html`` is never answered here: a
document names the registered plug-ins in its policy, which ``serve_spa`` works
out per request. Neither is a reserved path.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from mimetypes import guess_type
from pathlib import Path
from stat import S_ISREG

from starlette.responses import FileResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.config import settings

# The four WebAssembly workers — the dashboard widget sandbox, the direct
# message ratchet, the spreadsheet formulas and the PDF viewer's pdf.js worker —
# and only they, are served with a policy that admits WebAssembly. Vite emits
# worker bundles into `assets/workers/` with a content hash (see
# `worker.rolldownOptions` in frontend/vite.config.ts) and the pdfjs plugin there puts pdf.js beside them
# under its version, so the match is by directory + stem; the literals are
# pinned by tests on both sides.
_WASM_WORKER_ASSET_PREFIXES = (
    "assets/workers/sandbox.worker-",
    "assets/workers/ratchet.worker-",
    "assets/workers/formula.worker-",
    "assets/workers/pdf.worker-",
)
# The first three are bundled by Vite as classic `.js`; pdf.js ships an ES module
# and is emitted under its own name.
_WASM_WORKER_ASSET_SUFFIXES = (".js", ".mjs")


def _is_wasm_worker_asset(path: str) -> bool:
    """True for the built files that carry the WebAssembly worker policy.

    The hash varies per build, so the tail is open — but only as far as the one
    filename: anything nested below that name is an ordinary asset.
    """
    if not path.endswith(_WASM_WORKER_ASSET_SUFFIXES):
        return False
    return any(
        path.startswith(prefix) and "/" not in path[len(prefix) :]
        for prefix in _WASM_WORKER_ASSET_PREFIXES
    )


@dataclass(frozen=True, slots=True)
class _Route:
    """What a built file is counted under in the request metrics
    (``audit_context.route_of``): the route that answered it before, the
    pages' ``serve_spa``."""

    path: str = "/{full_path:path}"


_ROUTE = _Route()


class BuiltFilesMiddleware:
    """Answer a GET or HEAD for a file under ``root``; pass everything else
    on. ``skip`` names the paths the app keeps, by their path in the URL
    without the leading slash."""

    def __init__(
        self, app: ASGIApp, *, root: Path, skip: Callable[[str], bool]
    ) -> None:
        self.app = app
        self.root = root
        self.skip = skip
        self._inside = root.resolve()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["method"] in ("GET", "HEAD"):
            response = self.response(scope["path"].removeprefix("/"))
            if response is not None:
                scope["route"] = _ROUTE
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)

    def response(self, key: str) -> FileResponse | None:
        if key == "index.html" or self.skip(key):
            return None
        try:
            path = (self.root / key).resolve()
            if not path.is_relative_to(self._inside):
                return None
            stat = path.stat()
        except OSError, ValueError:
            # Missing, or a name no file can have (a NUL, too long).
            return None
        if not S_ISREG(stat.st_mode):
            return None
        headers = {
            # Hashed names change with their content; the rest may not.
            "Cache-Control": "public, max-age=31536000, immutable"
            if key.startswith("assets/")
            else "public, max-age=3600"
        }
        # The security headers set the app-wide policy only where a response
        # has none, so this one wins where it applies.
        if _is_wasm_worker_asset(key):
            headers["Content-Security-Policy"] = (
                settings.wasm_worker_content_security_policy
            )
        # Handed the stat, the response skips its own.
        return FileResponse(
            path,
            headers=headers,
            media_type=guess_type(path.name)[0] or "text/plain",
            stat_result=stat,
        )
