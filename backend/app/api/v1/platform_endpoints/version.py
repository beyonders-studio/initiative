"""Version endpoint."""

import asyncio
import functools
import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path

import httpx2
from fastapi import APIRouter, Query

from app.core.version import __version__
from app.db.query import build_paginated_response
from app.schemas.platform.version import ChangelogEntry, ChangelogResponse

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get("/version")
def get_version() -> dict[str, str]:
    """Get application version."""
    return {"version": __version__}


#: How long an answer from GitHub is reused. Releases are days apart, and
#: every visitor's sidebar asks, so one fetch serves everybody for a while.
_LATEST_TTL_SECONDS = 6 * 60 * 60

#: How long "no answer" is reused. Short enough that a deployment which comes
#: back online notices soon, long enough that an offline one stops asking.
_LATEST_RETRY_SECONDS = 15 * 60

#: The project's releases. Each one is published only once its image is on
#: ``ghcr.io/beyonders-studio/initiative`` under the release's version.
_RELEASES_URL = "https://api.github.com/repos/beyonders-studio/initiative/releases"
_SEMVER = re.compile(r"^\d+\.\d+\.\d+$")


@dataclass
class _LatestVersion:
    version: str | None = None
    expires_at: float = 0.0
    #: Whether the last fetch failed, so an outage is logged once rather than
    #: on every retry.
    unreachable: bool = False


_latest = _LatestVersion()
_latest_lock = asyncio.Lock()


async def _fetch_latest_version() -> str | None:
    """The highest version among the project's published releases.

    The highest, not GitHub's "latest": a fix released on an older line is
    newer by date but not the version to update to."""
    async with httpx2.AsyncClient(timeout=5.0) as client:
        response = await client.get(
            _RELEASES_URL,
            params={"per_page": 100},
            headers={"Accept": "application/vnd.github+json"},
        )
        response.raise_for_status()
        data = response.json()
    tags = [
        release["tag_name"].removeprefix("v")
        for release in data
        if isinstance(release, dict)
        and not release.get("draft")
        and not release.get("prerelease")
        and isinstance(release.get("tag_name"), str)
        and _SEMVER.match(release["tag_name"].removeprefix("v"))
    ]
    if not tags:
        return None
    return max(tags, key=lambda tag: tuple(int(part) for part in tag.split(".")))


@router.get("/version/latest")
async def get_latest_release_version() -> dict[str, str | None]:
    """
    The latest released version (e.g. "0.3.1"), read from the project's
    GitHub releases. When GitHub cannot be reached this is the last version it
    named, or ``None`` if it has named none since the process started.

    The answer is fetched once and reused for every caller until it expires,
    so a request never waits on GitHub unless the answer has run out.
    """
    if time.monotonic() < _latest.expires_at:
        return {"version": _latest.version}
    async with _latest_lock:
        # Whoever held the lock may have just fetched it.
        if time.monotonic() < _latest.expires_at:
            return {"version": _latest.version}
        try:
            _latest.version = await _fetch_latest_version()
        except Exception as exc:
            if not _latest.unreachable:
                logger.warning(
                    "Could not read the latest version from GitHub; "
                    "the update notice stays hidden until it can: %s",
                    exc,
                )
            _latest.unreachable = True
            _latest.expires_at = time.monotonic() + _LATEST_RETRY_SECONDS
        else:
            _latest.unreachable = False
            _latest.expires_at = time.monotonic() + _LATEST_TTL_SECONDS
        return {"version": _latest.version}


#: The most changelog entries one page holds.
MAX_CHANGELOG_PAGE_SIZE = 50

#: One released section: ``## [version] - date`` and everything up to the next
#: ``## `` heading or the end of the file. ``[Unreleased]`` has no date, so it
#: is not one.
_RELEASE_SECTION = re.compile(
    r"## \[([^\]]+)\] - ([^\n]+)\n(.*?)(?=\n## |\Z)", re.DOTALL
)


def _changelog_path() -> Path | None:
    """CHANGELOG.md beside the app: ``/app`` in the image, the repository root
    in development."""
    here = Path(__file__)
    for root in (here.parents[4], here.parents[5]):
        path = root / "CHANGELOG.md"
        if path.exists():
            return path
    return None


@functools.cache
def _releases() -> tuple[ChangelogEntry, ...]:
    """Every released section of CHANGELOG.md, newest first.

    Read and parsed once per process: the file ships with the code and does
    not change while it runs.
    """
    path = _changelog_path()
    if path is None:
        return ()
    try:
        content = path.read_text(encoding="utf-8")
    except OSError as exc:
        logger.warning("Could not read the changelog: %s", exc)
        return ()
    return tuple(
        ChangelogEntry(version=version, date=date, changes=changes.strip())
        for version, date, changes in _RELEASE_SECTION.findall(content)
    )


@router.get("/changelog")
def get_changelog(
    version: str | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=1, ge=1, le=MAX_CHANGELOG_PAGE_SIZE),
) -> ChangelogResponse:
    """
    Get changelog entries.

    A page of ``page_size`` entries, newest first. With ``version``, the entry
    for that version.
    """
    releases = [entry for entry in _releases() if version in (None, entry.version)]
    start = (page - 1) * page_size
    return ChangelogResponse(
        **build_paginated_response(
            releases[start : start + page_size], len(releases), page, page_size
        )
    )
