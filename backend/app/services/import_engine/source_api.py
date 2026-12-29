"""Calling an import source's API: the transport every connected import uses.

Everything here runs in the **fetch** half of an import, which never opens a
routed content session. It speaks to somebody else's server and hands back
what it answered. Each source's own module (``atlassian``, ``asana``) says
where its API lives and how a call is authenticated; this module makes the
call.

**Egress is bounded the way the app's other outbound calls are.** Every
request goes through :func:`app.services.safe_http.request_public_target`:
https only, the host resolved once to a public address, the connection pinned
to it, and no redirect followed automatically.

**Failures are codes, never prose.** Somebody else's server can say anything,
and an import job records what went wrong for a reader who is not the person
who typed the token. Every failure here becomes one of the
``IMPORT_SOURCE_*`` constants, and the body that caused it is dropped. Calls
are logged by ``path``, which the caller chooses: never a full address, since
some carry a short-lived grant of their own.
"""

from __future__ import annotations

import asyncio
import logging
import math
import random
import time
from collections.abc import AsyncGenerator, Awaitable, Callable, Coroutine
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any, BinaryIO
from urllib.parse import urlsplit

import httpx2

from app.core.messages import ImportEngineMessages
from app.services.import_engine.contract import ImportEngineError
from app.services.safe_http import ResponseTooLargeError, request_public_target
from app.services.webhook_target_url import (
    WebhookTargetUrlError,
    WebhookTargetUrlPrivateError,
)

logger = logging.getLogger(__name__)

#: How long one step of a call may take: connecting, or waiting for the next
#: part of the answer. A probe makes several calls, so this is deliberately
#: short: the person is sitting in front of a wizard, and a site that cannot
#: answer a listing in ten seconds is not one we can read a thousand issues
#: from either. The call as a whole is bounded separately
#: (``RetryPolicy.call_deadline_seconds``).
REQUEST_TIMEOUT_SECONDS = 10.0

#: The most a JSON answer from the site may decode to. A page of issues with
#: their rendered fields runs to a few megabytes; this is well past that.
MAX_JSON_BYTES = 64 * 1024 * 1024

#: How many listing calls run at once. Counts are one call per project or
#: space, so a site with fifty of each would be a hundred round trips in
#: series. Eight keeps the probe quick without becoming the reason a site
#: starts rate-limiting us.
PROBE_CONCURRENCY = 8

#: How many projects/spaces the probe will list. A site with more than this is
#: not refused — the listing is simply cut, and the wizard says so. It exists
#: so one connect cannot turn into a thousand outbound calls.
MAX_PROBE_ENTRIES = 200

#: How many of those get a count. Counting is the expensive half (one call
#: each), and a checklist is readable long before its two-hundredth row; the
#: rest report ``None``, which the wizard renders as "not counted".
MAX_COUNTED_ENTRIES = 100


@dataclass(frozen=True)
class RetryPolicy:
    """How long one call will wait out a site that says "slow down".

    A source answers a burst with ``429`` and, usually, a ``Retry-After``
    saying when to come back. Honouring it is the difference between a short
    pause and a long block, so a throttled call waits and tries again — up to
    ``attempts`` tries in all, and never for longer than ``max_wait_seconds``
    at a time. A site that asks for a longer wait than that is not asking for
    a retry; the call gives up with ``IMPORT_SOURCE_RATE_LIMITED`` instead of
    sleeping on it.

    ``call_deadline_seconds`` is the most one call may take from start to
    finish, retries and waits included. :data:`REQUEST_TIMEOUT_SECONDS`
    bounds each read of the answer; this bounds the answer as a whole, so a
    site that sends its body a few bytes at a time still ends. A call past it
    is ``IMPORT_SOURCE_UNREACHABLE``. A download gets longer in proportion to
    its size (see :func:`get_file`).
    """

    attempts: int
    max_wait_seconds: float
    call_deadline_seconds: float


#: The worker's fetch. Nobody is watching the clock, and a fetch that fails on
#: its first 429 would fail on every site big enough to be worth importing.
#: The deadline leaves room for every wait the retries allow.
BACKGROUND = RetryPolicy(attempts=4, max_wait_seconds=60.0, call_deadline_seconds=300.0)

#: The connect probe. A person is sitting in the wizard waiting for a listing,
#: so the waits are kept short enough that the request still answers.
INTERACTIVE = RetryPolicy(attempts=2, max_wait_seconds=5.0, call_deadline_seconds=20.0)

#: Called from inside a long step of a fetch; see :func:`throttled`.
Heartbeat = Callable[[], Awaitable[None]]

#: The slowest a download is allowed to arrive, beyond the call's own
#: deadline: a 50 MiB file gets about seven more minutes.
DOWNLOAD_FLOOR_BYTES_PER_SECOND = 128 * 1024

#: The first wait when the site gives no ``Retry-After``; each retry doubles it.
BACKOFF_BASE_SECONDS = 1.0

#: Added on top of every wait, as a fraction of it, so the probe's concurrent
#: calls do not all come back at the same instant and get throttled again.
#: Only ever added: a call never returns earlier than the site asked.
JITTER_FRACTION = 0.25


def _retry_after_seconds(response: httpx2.Response) -> float | None:
    """The wait a ``Retry-After`` header asks for, or ``None`` without one.

    The header is either a number of seconds or an HTTP date. Anything that
    parses as neither is treated as absent — the backoff takes over — rather
    than trusted.
    """
    raw = response.headers.get("Retry-After")
    if not raw:
        return None
    raw = raw.strip()
    try:
        seconds = float(raw)
    except ValueError:
        try:
            when = parsedate_to_datetime(raw)
        except TypeError, ValueError:
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=UTC)
        seconds = (when - datetime.now(UTC)).total_seconds()
    if math.isnan(seconds):
        return None
    return max(0.0, seconds)


def _retry_delay(attempt: int, retry_after: float | None) -> float:
    """How long to wait before retry number ``attempt`` (counting from 0),
    before jitter."""
    if retry_after is not None:
        return retry_after
    return BACKOFF_BASE_SECONDS * (2**attempt)


async def _sleep(seconds: float) -> None:
    """Looked up at call time, so a test can wait without waiting."""
    await asyncio.sleep(seconds)


#: How often a fetch reports from inside a long step — a page of issues, a
#: page's attachments — rather than only between projects and spaces. The
#: report is how the job shows it is still alive, and how a cancel reaches it.
HEARTBEAT_SECONDS = 10.0


def throttled(beat: Callable[[], Awaitable[None]] | None) -> Heartbeat:
    """``beat``, called at most once every :data:`HEARTBEAT_SECONDS` however
    often the result is. ``None`` gives a heartbeat that does nothing."""
    last = time.monotonic()

    async def tick() -> None:
        nonlocal last
        if beat is None:
            return
        now = time.monotonic()
        if now - last < HEARTBEAT_SECONDS:
            return
        last = now
        await beat()

    return tick


@dataclass
class Walk:
    """Whether a paged read reached the end of what the site had, rather than
    stopping at a bound of ours. Set by the read; ``False`` until it is."""

    complete: bool = False


@asynccontextmanager
async def _deadline(seconds: float, source: str, path: str) -> AsyncGenerator[None]:
    """Run the block within ``seconds``, or end it as the site being
    unreachable."""
    try:
        async with asyncio.timeout(seconds):
            yield
    except TimeoutError:
        logger.info("%s call past its deadline path=%s", source, path)
        raise ImportEngineError(
            ImportEngineMessages.IMPORT_SOURCE_UNREACHABLE
        ) from None


async def get_json(
    url: str,
    *,
    auth: str,
    source: str,
    path: str,
    method: str = "GET",
    json: object | None = None,
    retry: RetryPolicy = BACKGROUND,
) -> object:
    """One call to ``url``, with every way it can go wrong turned into a code.

    ``auth`` is the ``Authorization`` header; ``source`` and ``path`` name the
    call in the log. The response body is returned parsed; a body that is not
    JSON is treated as the site being unreachable, because a proxy's error
    page is not an answer from the source.

    A ``429`` is waited out under ``retry`` (see :class:`RetryPolicy`) before
    it becomes ``IMPORT_SOURCE_RATE_LIMITED``. Nothing else is retried: every
    other failure is an answer, and asking again would get the same one.
    """
    async with _deadline(retry.call_deadline_seconds, source, path):
        response = await _send(
            url,
            auth=auth,
            source=source,
            path=path,
            method=method,
            json=json,
            retry=retry,
            max_bytes=MAX_JSON_BYTES,
        )
    return _parse(response, source, path)


async def get_file(
    url: str,
    target: BinaryIO,
    *,
    auth: str | None,
    source: str,
    path: str,
    max_bytes: int,
    retry: RetryPolicy = BACKGROUND,
    follow_redirect: bool = False,
) -> int:
    """A file from ``url`` — an attachment's content — written to ``target``
    as it arrives, never held whole; answers its size.

    ``auth`` is ``None`` for an address that carries its own grant. Throttling
    is waited out exactly as for :func:`get_json`. A body over ``max_bytes``
    raises ``IMPORT_TOO_LARGE``: the caller checked the size the site declared
    before asking, and this is the same bound held against what actually
    arrived, since a declaration is somebody else's to get wrong.

    ``follow_redirect`` is for Confluence, whose download answers with one
    hop to Atlassian's media host, the address carrying its own short-lived
    grant. That hop is followed once, to a public https address, and without
    ``auth``: the token is for the site, and goes nowhere else.

    The whole download, the hop included, has the retry policy's deadline
    plus the time ``max_bytes`` takes at
    :data:`DOWNLOAD_FLOOR_BYTES_PER_SECOND`.
    """
    deadline = retry.call_deadline_seconds + max_bytes / DOWNLOAD_FLOOR_BYTES_PER_SECOND
    async with _deadline(deadline, source, path):
        response = await _send(
            url,
            auth=auth,
            source=source,
            path=path,
            method="GET",
            json=None,
            retry=retry,
            accept="*/*",
            max_bytes=max_bytes,
            sink=target,
        )
        if response.status_code in (401, 403):
            raise ImportEngineError(ImportEngineMessages.IMPORT_SOURCE_AUTH)
        if follow_redirect and response.status_code in (301, 302, 303, 307, 308):
            response = await _follow(
                response, source, path, max_bytes=max_bytes, sink=target
            )
    if response.status_code >= 300:
        # A redirect is not followed: the attachment endpoint is asked for its
        # content directly, and anything else is not an answer.
        logger.info(
            "%s download failed status=%s path=%s",
            source,
            response.status_code,
            path,
        )
        raise ImportEngineError(ImportEngineMessages.IMPORT_SOURCE_UNREACHABLE)
    return target.tell()


async def _follow(
    response: httpx2.Response,
    source: str,
    path: str,
    *,
    max_bytes: int,
    sink: BinaryIO,
) -> httpx2.Response:
    """The one redirect a download is allowed, fetched without credentials."""
    location = response.headers.get("location") or ""
    if urlsplit(location).scheme != "https":
        logger.info("%s download redirect refused path=%s", source, path)
        raise ImportEngineError(ImportEngineMessages.IMPORT_SOURCE_UNREACHABLE)
    try:
        return await request_public_target(
            "GET",
            location,
            headers={"Accept": "*/*"},
            timeout=REQUEST_TIMEOUT_SECONDS,
            max_bytes=max_bytes,
            sink=sink,
        )
    except ResponseTooLargeError:
        raise ImportEngineError(ImportEngineMessages.IMPORT_TOO_LARGE)
    except WebhookTargetUrlPrivateError:
        raise ImportEngineError(ImportEngineMessages.IMPORT_SOURCE_PRIVATE_HOST)
    except WebhookTargetUrlError, httpx2.TimeoutException, httpx2.TransportError:
        raise ImportEngineError(ImportEngineMessages.IMPORT_SOURCE_UNREACHABLE)


async def _send(
    url: str,
    *,
    auth: str | None,
    source: str,
    path: str,
    method: str,
    json: object | None,
    retry: RetryPolicy,
    accept: str = "application/json",
    max_bytes: int,
    sink: BinaryIO | None = None,
) -> httpx2.Response:
    """One call, with a ``429`` waited out under ``retry``; ``sink`` is as for
    :func:`request_public_target`.

    Returns whatever the site answered other than "slow down"; the caller
    decides what that answer means.
    """
    for attempt in range(retry.attempts):
        response = await _request(
            url,
            auth=auth,
            method=method,
            json=json,
            accept=accept,
            max_bytes=max_bytes,
            sink=sink,
        )
        if response.status_code != 429:
            return response
        if attempt + 1 >= retry.attempts:
            break
        delay = _retry_delay(attempt, _retry_after_seconds(response))
        if delay > retry.max_wait_seconds:
            # Told to come back later than this call is willing to wait: that
            # is a block, not a pause, and sleeping on it helps nobody.
            break
        delay += random.uniform(0, delay * JITTER_FRACTION)
        logger.info(
            "%s throttled path=%s attempt=%s waiting=%.1fs",
            source,
            path,
            attempt + 1,
            delay,
        )
        await _sleep(delay)
    raise ImportEngineError(ImportEngineMessages.IMPORT_SOURCE_RATE_LIMITED)


async def _request(
    url: str,
    *,
    auth: str | None,
    method: str,
    json: object | None,
    accept: str = "application/json",
    max_bytes: int,
    sink: BinaryIO | None = None,
) -> httpx2.Response:
    """Send one request, with the transport's failures turned into codes."""
    headers = {"Accept": accept}
    if auth is not None:
        headers["Authorization"] = auth
    try:
        response = await request_public_target(
            method,
            url,
            headers=headers,
            json=json,
            timeout=REQUEST_TIMEOUT_SECONDS,
            max_bytes=max_bytes,
            sink=sink,
        )
    except ResponseTooLargeError:
        raise ImportEngineError(ImportEngineMessages.IMPORT_TOO_LARGE)
    except WebhookTargetUrlPrivateError:
        raise ImportEngineError(ImportEngineMessages.IMPORT_SOURCE_PRIVATE_HOST)
    except WebhookTargetUrlError:
        raise ImportEngineError(ImportEngineMessages.IMPORT_SOURCE_UNREACHABLE)
    except httpx2.TimeoutException, httpx2.TransportError:
        raise ImportEngineError(ImportEngineMessages.IMPORT_SOURCE_UNREACHABLE)
    return response


def _parse(response: httpx2.Response, source: str, path: str) -> object:
    """A non-throttled answer as JSON, or the code for what went wrong."""
    if response.status_code in (401, 403):
        raise ImportEngineError(ImportEngineMessages.IMPORT_SOURCE_AUTH)
    if response.status_code >= 400:
        # Logged by status only: the body is somebody else's server talking,
        # and it can hold anything.
        logger.info(
            "%s call failed status=%s path=%s", source, response.status_code, path
        )
        raise ImportEngineError(ImportEngineMessages.IMPORT_SOURCE_UNREACHABLE)
    try:
        return response.json()
    except ValueError:
        raise ImportEngineError(ImportEngineMessages.IMPORT_SOURCE_UNREACHABLE)


async def gather_bounded[T](
    coros: list[Coroutine[Any, Any, T]],
) -> list[T | BaseException]:
    """Run the calls a few at a time, keeping their order. A call that failed
    answers its exception in its place."""
    semaphore = asyncio.Semaphore(PROBE_CONCURRENCY)

    async def run(coro: Coroutine[Any, Any, T]) -> T:
        async with semaphore:
            return await coro

    return await asyncio.gather(*(run(c) for c in coros), return_exceptions=True)
