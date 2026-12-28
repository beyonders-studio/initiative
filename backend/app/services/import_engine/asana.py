"""Talking to Asana: its API at ``app.asana.com``, read with a personal
access token.

Like :mod:`.atlassian`, this runs in the **fetch** half of an import and
never opens a routed content session. The call itself is
:mod:`.source_api`'s: egress through ``request_public_target``, throttling
waited out, every failure a code and the body dropped.

The token goes to :data:`API_URL` and nowhere else. An attachment stored in
Asana is downloaded from the address Asana hands out for it, which carries a
short-lived grant of its own and is fetched without the token. The fields
asked for are named in every call (``opt_fields``), and a person's email
address is never among them: people are matched in the people step.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, BinaryIO, TypeIs
from urllib.parse import urlencode

from app.core.messages import ImportEngineMessages
from app.schemas.tenant.asana import (
    AsanaPortfolio,
    AsanaPortfolioProbe,
    AsanaProject,
    AsanaWorkspace,
)
from app.services.import_engine import source_api
from app.services.import_engine.contract import ImportEngineError
from app.services.import_engine.source_api import (
    BACKGROUND,
    INTERACTIVE,
    MAX_COUNTED_ENTRIES,
    MAX_PROBE_ENTRIES,
    RetryPolicy,
    Walk,
    gather_bounded,
)

#: Where every call goes.
API_URL = "https://app.asana.com/api/1.0"

#: How this module's calls are named in the log.
_SOURCE = "asana"

#: Items per page: the most Asana hands out at once.
PAGE_LIMIT = 100


@dataclass(frozen=True)
class AsanaCredential:
    """A personal access token, decrypted and held for the length of a
    call."""

    token: str

    @property
    def auth_header(self) -> str:
        return f"Bearer {self.token}"


async def get_json(
    credential: AsanaCredential,
    path: str,
    params: dict[str, Any] | None = None,
    *,
    retry: RetryPolicy = BACKGROUND,
) -> Any:
    """One call's answer — its ``data`` and, for a listing, its
    ``next_page`` — or the code for what went wrong. ``path`` is under
    :data:`API_URL` (``/projects/123``) and is what the log names."""
    query = f"?{urlencode(params)}" if params else ""
    payload = await source_api.get_json(
        f"{API_URL}{path}{query}",
        auth=credential.auth_header,
        source=_SOURCE,
        path=path,
        retry=retry,
    )
    if not isinstance(payload, dict) or "data" not in payload:
        raise ImportEngineError(ImportEngineMessages.IMPORT_SOURCE_UNREACHABLE)
    return payload


async def get_one(
    credential: AsanaCredential,
    path: str,
    params: dict[str, Any] | None = None,
    *,
    retry: RetryPolicy = BACKGROUND,
) -> dict[str, Any]:
    """One record."""
    data = (await get_json(credential, path, params, retry=retry))["data"]
    if not isinstance(data, dict):
        raise ImportEngineError(ImportEngineMessages.IMPORT_SOURCE_UNREACHABLE)
    return data


async def pages(
    credential: AsanaCredential,
    path: str,
    params: dict[str, Any],
    *,
    max_items: int,
    walk: Walk | None = None,
    retry: RetryPolicy = BACKGROUND,
) -> AsyncIterator[list[dict[str, Any]]]:
    """A listing a page at a time, following ``next_page`` until Asana has no
    more or ``max_items`` have come. ``walk`` says which of the two it was."""
    offset: str | None = None
    seen = 0
    while seen < max_items:
        query = {**params, "limit": min(PAGE_LIMIT, max_items - seen)}
        if offset is not None:
            query["offset"] = offset
        payload = await get_json(credential, path, query, retry=retry)
        data = payload["data"]
        if not isinstance(data, list):
            raise ImportEngineError(ImportEngineMessages.IMPORT_SOURCE_UNREACHABLE)
        items = [item for item in data if isinstance(item, dict)]
        seen += len(items)
        yield items
        following = payload.get("next_page")
        offset = following.get("offset") if isinstance(following, dict) else None
        if not isinstance(offset, str) or not offset or not data:
            if walk is not None:
                walk.complete = True
            return


async def listing(
    credential: AsanaCredential,
    path: str,
    params: dict[str, Any],
    *,
    max_items: int,
    walk: Walk | None = None,
    retry: RetryPolicy = BACKGROUND,
) -> list[dict[str, Any]]:
    """Every page of a listing, up to ``max_items``."""
    found: list[dict[str, Any]] = []
    async for page in pages(
        credential, path, params, max_items=max_items, walk=walk, retry=retry
    ):
        found.extend(page)
    return found


async def download(
    credential: AsanaCredential, attachment_gid: str, max_bytes: int, target: BinaryIO
) -> int:
    """An attachment stored in Asana, written to ``target``; answers its size.

    The address it is served from is asked for now, since it stops working
    minutes after Asana hands it out, and fetched without the token. An
    attachment Asana does not store itself is not fetched at all.
    """
    found = await get_one(
        credential,
        f"/attachments/{attachment_gid}",
        {"opt_fields": "host,download_url"},
    )
    address = found.get("download_url")
    if found.get("host") != "asana" or not isinstance(address, str) or not address:
        raise ImportEngineError(ImportEngineMessages.IMPORT_SOURCE_UNREACHABLE)
    return await source_api.get_file(
        address,
        target,
        auth=None,
        source=_SOURCE,
        path=f"/attachments/{attachment_gid}/download",
        max_bytes=max_bytes,
    )


def is_gid(value: Any) -> TypeIs[str]:
    """Whether ``value`` is an Asana id: digits only, as Asana writes them."""
    return (
        isinstance(value, str)
        and 0 < len(value) <= 32
        and value.isascii()
        and value.isdigit()
    )


def _named(items: list[dict[str, Any]]) -> list[tuple[str, str]]:
    return [
        (item["gid"], str(item.get("name") or ""))
        for item in items
        if is_gid(item.get("gid"))
    ]


async def _task_count(credential: AsanaCredential, project_gid: str) -> int | None:
    """How many tasks one project holds, or ``None`` when Asana will not
    say: one unreadable count is not a reason to refuse the listing."""
    try:
        found = await get_one(
            credential,
            f"/projects/{project_gid}/task_counts",
            {"opt_fields": "num_tasks"},
            retry=INTERACTIVE,
        )
    except ImportEngineError:
        return None
    count = found.get("num_tasks")
    return count if isinstance(count, int) and not isinstance(count, bool) else None


async def _portfolio_items(
    credential: AsanaCredential, portfolio_gid: str
) -> tuple[list[str], list[str]]:
    """The projects and the portfolios one portfolio holds, by gid."""
    items = await listing(
        credential,
        f"/portfolios/{portfolio_gid}/items",
        {"opt_fields": "resource_type"},
        max_items=MAX_PROBE_ENTRIES,
        retry=INTERACTIVE,
    )

    def of(kind: str) -> list[str]:
        return [
            item["gid"]
            for item in items
            if is_gid(item.get("gid")) and item.get("resource_type") == kind
        ]

    return of("project"), of("portfolio")


async def probe(
    credential: AsanaCredential, workspace_gid: str | None = None
) -> tuple[list[AsanaWorkspace], str, list[AsanaProject], AsanaPortfolioProbe]:
    """The workspaces the token reaches, and in one of them — ``workspace_gid``,
    else the first — its projects with their task counts and the portfolios
    the token's account owns, with what each holds.

    An auth failure is raised: a token Asana rejects is the person's to fix.
    Portfolios that cannot be listed (a workspace without them) come back as
    ``available=False`` with the reason, so its projects still can.
    """
    workspaces = _named(
        await listing(
            credential,
            "/workspaces",
            {"opt_fields": "name"},
            max_items=MAX_PROBE_ENTRIES,
            retry=INTERACTIVE,
        )
    )
    if not workspaces:
        raise ImportEngineError(ImportEngineMessages.IMPORT_SOURCE_UNREACHABLE)
    chosen = next(
        (gid for gid, _ in workspaces if gid == workspace_gid), workspaces[0][0]
    )
    listed = await listing(
        credential,
        "/projects",
        {"workspace": chosen, "opt_fields": "name,archived"},
        max_items=MAX_PROBE_ENTRIES,
        retry=INTERACTIVE,
    )
    projects = [
        AsanaProject(
            gid=item["gid"],
            name=str(item.get("name") or ""),
            archived=item.get("archived") is True,
        )
        for item in listed
        if is_gid(item.get("gid"))
    ]
    counted = projects[:MAX_COUNTED_ENTRIES]
    counts = await gather_bounded(
        [_task_count(credential, project.gid) for project in counted]
    )
    for project, count in zip(counted, counts):
        project.task_count = count if isinstance(count, int) else None

    try:
        owned = _named(
            await listing(
                credential,
                "/portfolios",
                {"workspace": chosen, "owner": "me", "opt_fields": "name"},
                max_items=MAX_PROBE_ENTRIES,
                retry=INTERACTIVE,
            )
        )
    except ImportEngineError as exc:
        if exc.code == ImportEngineMessages.IMPORT_SOURCE_AUTH:
            raise
        portfolios = AsanaPortfolioProbe(available=False, reason=exc.code)
    else:
        held = await gather_bounded(
            [_portfolio_items(credential, gid) for gid, _ in owned]
        )
        portfolios = AsanaPortfolioProbe(
            available=True,
            portfolios=[
                AsanaPortfolio(
                    gid=gid,
                    name=name,
                    project_gids=items[0] if isinstance(items, tuple) else [],
                    portfolio_gids=items[1] if isinstance(items, tuple) else [],
                )
                for (gid, name), items in zip(owned, held)
            ],
        )
    return (
        [AsanaWorkspace(gid=gid, name=name) for gid, name in workspaces],
        chosen,
        projects,
        portfolios,
    )
