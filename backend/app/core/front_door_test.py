"""Tests for app.core.front_door."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from app.core import front_door
from app.core.config import settings

INDEX = """<!doctype html>
<html lang="en">
  <head>
    <meta name="description" content="Generic." />
    <meta property="og:title" content="Initiative" />
    <meta property="og:description" content="Generic." />
    <title>Initiative</title>
  </head>
  <body>
    <div id="root"></div>
  </body>
</html>
"""


def _page(title: str, markup: str) -> dict[str, str]:
    return {"title": title, "description": f"About {title} & more.", "markup": markup}


@pytest.fixture
def index(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    built = tmp_path / "index.html"
    built.write_text(INDEX)
    pages = tmp_path / "pages.json"
    pricing = f'<a href="{front_door.PORTAL_PLACEHOLDER}/upgrade">Plans</a>'
    pages.write_text(
        json.dumps(
            {
                "plain": {
                    "/welcome": _page("Welcome", "<h1>Hello</h1>"),
                    "/download": _page("Download", "<p>Get it</p>"),
                },
                "plans": {
                    "/welcome": _page("Welcome", "<h1>Hello</h1>"),
                    "/pricing": _page("Pricing", pricing),
                },
            }
        )
    )
    monkeypatch.setattr(front_door, "PRERENDERED_PAGES", pages)
    monkeypatch.setattr(settings, "APP_URL", "https://initiative.example.org/")
    front_door.answers.cache_clear()
    yield built
    front_door.answers.cache_clear()


def test_a_page_carries_its_words_title_and_address(
    index: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "BILLING_URL", None)
    answers = front_door.answers(index)

    document = answers["download"][0].decode()
    assert (
        '<div id="root"><div data-prerendered data-title="Initiative" '
        'data-description="Generic."><p>Get it</p></div></div>'
    ) in document
    assert "<title>Download</title>" in document
    assert (
        '<meta name="description" content="About Download &amp; more." />' in document
    )
    assert '<meta property="og:title" content="Download" />' in document
    assert (
        '<meta property="og:description" content="About Download &amp; more." />'
        in document
    )
    assert (
        '<link rel="canonical" href="https://initiative.example.org/download" />'
        in document
    )
    # The app's own address is the front page; a server that sells nothing has
    # no pricing page.
    assert answers[""] == answers["welcome"]
    assert "pricing" not in answers

    sitemap = answers["sitemap.xml"][0].decode()
    assert "<loc>https://initiative.example.org/welcome</loc>" in sitemap
    assert "<loc>https://initiative.example.org/download</loc>" in sitemap
    assert (
        answers["robots.txt"][0]
        .decode()
        .endswith("Sitemap: https://initiative.example.org/sitemap.xml\n")
    )


def test_a_server_that_sells_plans_links_its_own_portal(
    index: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "BILLING_URL", "https://billing.example.org/")
    pricing = front_door.answers(index)["pricing"][0].decode()
    assert 'href="https://billing.example.org/upgrade"' in pricing
    assert front_door.PORTAL_PLACEHOLDER not in pricing


def test_without_a_build_only_robots_answers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(front_door, "PRERENDERED_PAGES", tmp_path / "pages.json")
    front_door.answers.cache_clear()
    try:
        answers = front_door.answers(tmp_path / "index.html")
    finally:
        front_door.answers.cache_clear()
    assert answers == {
        "robots.txt": (b"User-agent: *\nAllow: /\n", "text/plain; charset=utf-8")
    }
