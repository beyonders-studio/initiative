"""What the front door answers beside the app: its pages with their words
already in them, the sitemap that lists them, and robots.txt, for whatever
reads the site without running JavaScript (AI crawlers, research tools, link
previews).

The pages are rendered when the image is built
(``frontend/scripts/build-prerender.mjs`` writes ``pages.json``): each page's
markup, title and description, as a server with no plans to sell shows it
(``plain``) and as one with a billing portal does (``plans``). Here each goes
into the built ``index.html``, once per process: the markup inside ``#root``,
where ``index.html`` hides it from a browser that runs the app and the app
replaces it, and the page's own title, description and address in the head.
Nothing in them comes from a request, a person or a community.
"""

from __future__ import annotations

import json
from functools import cache
from html import escape, unescape
from pathlib import Path

from app.core.config import settings

#: Copied beside the built files in the image.
PRERENDERED_PAGES = Path("prerender") / "pages.json"
#: Stands in for the billing portal's address in a rendered page
#: (``frontend/src/pages/site/prerender.tsx``): only the server knows it.
PORTAL_PLACEHOLDER = "https://billing.invalid"
_ROOT = '<div id="root"></div>'
_HTML = "text/html; charset=utf-8"
_TITLE = ("<title>", "</title>")
_DESCRIPTION = ('<meta name="description" content="', '"')


def _between(document: str, opening: str, closing: str) -> str:
    return unescape(document.partition(opening)[2].partition(closing)[0])


def _replace_between(document: str, opening: str, closing: str, value: str) -> str:
    """``document`` with what follows ``opening``, up to ``closing``, in place
    of ``value``; unchanged when ``opening`` isn't in it."""
    head, found, rest = document.partition(opening)
    if not found:
        return document
    _, _, tail = rest.partition(closing)
    return f"{head}{opening}{escape(value)}{closing}{tail}"


def _document(index: str, address: str, page: dict[str, str]) -> bytes:
    markup = page["markup"]
    if settings.BILLING_URL:
        markup = markup.replace(
            PORTAL_PLACEHOLDER, escape(settings.BILLING_URL.rstrip("/"))
        )
    # The shell's own title and description ride along, for the app to put
    # back when it starts (``frontend/src/main.tsx``): its screens begin from
    # them, not from the page it came in on.
    shell = (
        f'data-title="{escape(_between(index, *_TITLE))}" '
        f'data-description="{escape(_between(index, *_DESCRIPTION))}"'
    )
    document = index.replace(
        _ROOT, f'<div id="root"><div data-prerendered {shell}>{markup}</div></div>', 1
    )
    for opening, closing, value in (
        (*_TITLE, page["title"]),
        (*_DESCRIPTION, page["description"]),
        ('<meta property="og:title" content="', '"', page["title"]),
        ('<meta property="og:description" content="', '"', page["description"]),
    ):
        document = _replace_between(document, opening, closing, value)
    canonical = f'<link rel="canonical" href="{escape(address)}" />'
    return document.replace("</head>", f"{canonical}\n  </head>", 1).encode()


@cache
def answers(index: Path) -> dict[str, tuple[bytes, str]]:
    """What the front door answers, with its media type, by the path
    ``serve_spa`` gets (no leading slash). Without a build there are no pages
    and no sitemap, and robots.txt still answers."""
    base = settings.APP_URL.rstrip("/")
    found: dict[str, tuple[bytes, str]] = {}
    shell = index.read_text(encoding="utf-8") if index.is_file() else ""
    if _ROOT in shell and PRERENDERED_PAGES.is_file():
        built = json.loads(PRERENDERED_PAGES.read_text(encoding="utf-8"))
        pages: dict[str, dict[str, str]] = built[
            "plans" if settings.BILLING_URL else "plain"
        ]
        for path, page in pages.items():
            found[path.lstrip("/")] = (_document(shell, base + path, page), _HTML)
        # The app's own address is the front page for anybody not signed in.
        if "welcome" in found:
            found[""] = found["welcome"]
        urls = "".join(f"<url><loc>{escape(base + path)}</loc></url>" for path in pages)
        sitemap = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>\n'
        )
        found["sitemap.xml"] = (sitemap.encode(), "application/xml")
    robots = "User-agent: *\nAllow: /\n"
    if "sitemap.xml" in found:
        robots += f"Sitemap: {base}/sitemap.xml\n"
    found["robots.txt"] = (robots.encode(), "text/plain; charset=utf-8")
    return found
