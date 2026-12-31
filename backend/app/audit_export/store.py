"""Reading a community's audit lines out of the log store.

The query API is Loki's ``query_range``, which other stores answer too.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from typing import Any

import httpx2 as httpx

#: Entries a query answers at most: Loki's own default ceiling.
PAGE = 5000

#: How much is asked for at once.
STEP = timedelta(days=1)

#: How long after it was written a line may reach the store.
ARRIVAL = timedelta(minutes=10)

_PATH = "/loki/api/v1/query_range"


class StoreUnavailable(RuntimeError):
    """The store did not answer in full, so there is no file."""


def _nanoseconds(at: datetime) -> int:
    return int(at.timestamp() * 1_000_000) * 1000


async def _page(
    client: httpx.AsyncClient, query: str, start: int, end: int
) -> list[tuple[int, str]]:
    try:
        answer = await client.get(
            _PATH,
            params={
                "query": query,
                "start": str(start),
                "end": str(end),
                "limit": str(PAGE),
                "direction": "forward",
            },
        )
        answer.raise_for_status()
        body = answer.json()
        if body["status"] != "success" or body["data"]["resultType"] != "streams":
            raise StoreUnavailable("the log store gave an answer that is not lines")
        found = [
            (int(at), line)
            for stream in body["data"]["result"]
            for at, line, *_ in stream["values"]
        ]
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        raise StoreUnavailable(f"the log store did not answer: {exc}") from exc
    return sorted(found)


async def lines(
    client: httpx.AsyncClient,
    *,
    selector: str,
    guild_id: int,
    starts_at: datetime,
    ends_at: datetime,
) -> AsyncIterator[dict[str, Any]]:
    """Every line naming ``guild_id`` from ``starts_at`` until ``ends_at``, in
    the order the store holds them."""
    # Narrowed as text: the caller reads the line itself before trusting it.
    query = f'{selector} |= `"guild_id":{int(guild_id)},`'
    at, last = _nanoseconds(starts_at), _nanoseconds(ends_at + ARRIVAL)
    step = int(STEP.total_seconds()) * 1_000_000_000
    while at < last:
        until = min(at + step, last)
        # The lines of the last moment read: a page ends inside one, and the
        # next starts by reading it again.
        seen: set[str] = set()
        while True:
            page = await _page(client, query, at, until)
            fresh = [(when, line) for when, line in page if line not in seen]
            for _, line in fresh:
                try:
                    read = json.loads(line)
                    occurred = datetime.fromisoformat(read["occurred_at"])
                except (ValueError, KeyError, TypeError) as exc:
                    raise StoreUnavailable("a line could not be read") from exc
                if starts_at <= occurred < ends_at:
                    yield read
            if len(page) < PAGE:
                break
            if not fresh:
                raise StoreUnavailable("more lines at one moment than a page holds")
            newest = page[-1][0]
            kept = {line for when, line in page if when == newest}
            seen = kept | seen if newest == at else kept
            at = newest
        at = until
