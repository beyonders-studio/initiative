"""The page a link opens, and the download.

Served under the app's own address, so the browser sends its session along,
and the exporter asks the app whose it is. The link's key never reaches the
app: the first visit puts it in a cookie of this path alone. The page is
sandboxed and a download is answered to a person's own navigation only, so
no script of the app's can read either.
"""

from __future__ import annotations

import hmac
import html
import logging
from datetime import UTC, datetime
from urllib.parse import quote

import httpx2 as httpx
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from starlette.routing import Route

from app.audit_export.exporter import PATH, Exporter, audit, say
from app.audit_export.record import StoredFile, digest
from app.core.audit_events import AuditEventType
from app.core.email_i18n import SUPPORTED_EMAIL_LOCALES, translate

logger = logging.getLogger(__name__)

KEY_COOKIE = "audit_export_key"
#: The app's session cookie (``app.core.security``).
SESSION_COOKIE = "session_token"

_HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none';"
        " form-action 'none'; frame-ancestors 'none';"
        " sandbox allow-downloads allow-top-navigation-by-user-activation"
    ),
    "Cross-Origin-Resource-Policy": "same-origin",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
}


def _locale(request: Request) -> str:
    for part in request.headers.get("accept-language", "").split(","):
        code = part.split(";")[0].strip().split("-")[0].lower()
        if code in SUPPORTED_EMAIL_LOCALES:
            return code
    return "en"


def _page(
    request: Request,
    body: str,
    link: str,
    label: str,
    *,
    status: int = 200,
    **values: str,
) -> HTMLResponse:
    locale = _locale(request)

    def word(key: str) -> str:
        return translate(f"auditExport.page.{key}", locale, **values)

    return HTMLResponse(
        f"""<!doctype html>
<html lang="{locale}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{word("title")}</title>
<style>
:root {{ color-scheme: light dark }}
body {{ font: 16px/1.5 system-ui, sans-serif; margin: 15vh auto; max-width: 30rem; padding: 0 1rem }}
a {{ display: inline-block; padding: .6rem 1rem; border-radius: .5rem; background: #4338ca; color: #fff; text-decoration: none }}
</style></head>
<body><main><h1>{word("title")}</h1><p>{word(body)}</p>
<p><a href="{html.escape(link)}">{word(label)}</a></p></main></body></html>""",
        status_code=status,
        headers=_HEADERS,
    )


def build_app(exporter: Exporter, app_client: httpx.AsyncClient) -> Starlette:
    public_url = exporter.settings.public_url

    def gone(request: Request) -> Response:
        return _page(request, "gone", public_url, "home", status=404)

    def held(request: Request, key: str | None) -> StoredFile | None:
        """The file the path names, when ``key`` opens it."""
        file = exporter.record.file(request.path_params["export_id"])
        if file is None or file.expires_at <= datetime.now(UTC) or not key:
            return None
        return file if hmac.compare_digest(file.token, digest(key)) else None

    async def signed_in_as(request: Request) -> int | None:
        """Whose session the browser sent, as the app answers it."""
        session = request.cookies.get(SESSION_COOKIE)
        if not session:
            return None
        answer = await app_client.get(
            "/api/v1/me", headers={"Cookie": f"{SESSION_COOKIE}={session}"}
        )
        if answer.status_code != 200:
            return None
        found = answer.json().get("id")
        return found if isinstance(found, int) else None

    async def admit(request: Request) -> StoredFile | Response:
        file = held(request, request.cookies.get(KEY_COOKIE))
        if file is None:
            return gone(request)
        user_id = await signed_in_as(request)
        if user_id is None:
            back = quote(f"{PATH}/{file.export_id}", safe="")
            return _page(
                request,
                "signIn",
                f"{public_url}/login?next={back}",
                "signInButton",
                status=401,
            )
        still_seated = any(
            (seat.guild_id, seat.user_id) == (file.guild_id, file.user_id)
            for seat in await exporter.database.seats()
        )
        if user_id != file.user_id or not still_seated:
            return _page(request, "refused", public_url, "home", status=403)
        return file

    async def show(request: Request) -> Response:
        key = request.query_params.get("key")
        if key is not None:
            file = held(request, key)
            if file is None:
                return gone(request)
            here = f"{PATH}/{file.export_id}"
            answer = RedirectResponse(
                here,
                status_code=303,
                headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
            )
            answer.set_cookie(
                KEY_COOKIE,
                key,
                path=here,
                expires=file.expires_at,
                httponly=True,
                secure=exporter.settings.secure_cookies,
                samesite="lax",
            )
            return answer
        file = await admit(request)
        if isinstance(file, Response):
            return file
        people = await exporter.database.people(file.guild_id)
        return _page(
            request,
            "ready",
            f"{public_url}{PATH}/{file.export_id}/download",
            "download",
            community=people.community,
            expires=say(file.expires_at),
        )

    async def download(request: Request) -> Response:
        # What a browser says of a person following a link, and no script can.
        if (
            request.headers.get("sec-fetch-mode") != "navigate"
            or request.headers.get("sec-fetch-dest") != "document"
        ):
            return Response(status_code=403, headers=_HEADERS)
        file = await admit(request)
        if isinstance(file, Response):
            return file
        path = exporter.path(file.export_id)
        if not path.is_file():
            return gone(request)
        audit(
            AuditEventType.AUDIT_EXPORT_DOWNLOADED,
            guild_id=file.guild_id,
            user_id=file.user_id,
            detail={"export_id": file.export_id},
            source_ip=request.client.host if request.client else None,
        )
        return FileResponse(
            path,
            media_type="text/csv" if file.format == "csv" else "application/jsonl",
            filename=f"audit-log-{file.export_id}.{file.format}",
            headers=_HEADERS,
        )

    async def healthy(_: Request) -> Response:
        return Response("ok")

    return Starlette(
        routes=[
            Route("/healthz", healthy),
            Route(f"{PATH}/{{export_id}}", show),
            Route(f"{PATH}/{{export_id}}/download", download),
        ]
    )
