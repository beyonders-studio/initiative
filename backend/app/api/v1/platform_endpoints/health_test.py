"""Tests for the liveness and readiness probes."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta

import pytest
from httpx2 import AsyncClient
from prometheus_client import REGISTRY
from sqlalchemy import text

from app.api.v1.platform_endpoints import health
from app.core import metrics
from app.core.config import settings
from app.core.notification_categories import NotificationCategory
from app.core.rate_limit import build_limiter
from app.models.platform.email_outbox import EmailOutboxItem
from app.models.platform.notice_outbox import NoticeOutboxItem
from app.models.platform.notification import NotificationType
from app.testing import create_guild, create_user


@pytest.fixture(autouse=True)
def no_held_readiness_answer(monkeypatch: pytest.MonkeyPatch):
    """Each test swaps the checks, so none may be answered from the last."""
    monkeypatch.setattr(health, "_ready_run", None)


async def test_healthz_and_readyz_answer(client: AsyncClient):
    """Liveness is about this process only, so it answers the same whether or
    not its dependencies are reachable. Readiness names each dependency it
    pinged; the three engines are reachable under test, so the verdict is
    never ``unavailable``. Both are infrastructure routes, kept out of the API
    schema with no client generated for them."""
    resp = await client.get("/api/v1/healthz")
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"status": "ok"}

    resp = await client.get("/api/v1/readyz")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert set(body["checks"]) == set(health.CHECKS)
    for name in health.REQUIRED:
        assert body["checks"][name] == "ok", body
    assert body["status"] in {"ok", "degraded"}

    resp = await client.get("/api/v1/openapi.json")
    assert resp.status_code == 200, resp.text
    paths = resp.json()["paths"]
    assert "/api/v1/healthz" not in paths
    assert "/api/v1/readyz" not in paths


async def test_what_is_reported_and_what_decides(monkeypatch: pytest.MonkeyPatch):
    """A read replica is reported once configured and does not decide. A rate
    limit store that cannot be reached is reported while the limiter counts in
    memory."""
    assert "database_query" not in health.declared_checks()
    monkeypatch.setattr(
        health.settings, "DATABASE_URL_QUERY", "postgresql+asyncpg://r/initiative"
    )
    assert "database_query" in health.declared_checks()
    assert "database_query" not in health.REQUIRED

    counting_in_memory = build_limiter("redis://127.0.0.1:1/0")
    counting_in_memory._storage_dead = True
    monkeypatch.setattr(health, "limiter", counting_in_memory)
    with pytest.raises(RuntimeError):
        await health._rate_limit_store()


async def test_readyz_votes_only_on_the_required_checks(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
):
    """A pod that cannot reach Postgres can serve nothing, so it is 503 and
    leaves the Service's endpoints. Object storage, the bus and the rate-limit
    counters are reported, not voted on: losing one leaves most of the app
    serving, and removing every pod over it would leave none. A check that
    never returns is bounded, so the probe answers inside its own timeout
    instead of being killed by it."""
    import asyncio

    async def unreachable() -> None:
        raise RuntimeError("down")

    async def never() -> None:
        await asyncio.sleep(60)

    async def immediately() -> None:
        return None

    with monkeypatch.context() as patched:
        patched.setitem(health.CHECKS, "database", unreachable)
        resp = await client.get("/api/v1/readyz")
    assert resp.status_code == 503, resp.text
    body = resp.json()
    assert body["status"] == "unavailable"
    assert body["checks"]["database"] == "error"

    monkeypatch.setattr(health, "_ready_run", None)
    with monkeypatch.context() as patched:
        for name in set(health.CHECKS) - health.REQUIRED:
            patched.setitem(health.CHECKS, name, unreachable)
        resp = await client.get("/api/v1/readyz")
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "degraded"

    monkeypatch.setattr(health, "_ready_run", None)
    for name in health.CHECKS:
        monkeypatch.setitem(health.CHECKS, name, immediately)
    monkeypatch.setattr(health, "CHECK_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setitem(health.CHECKS, "storage", never)
    resp = await client.get("/api/v1/readyz")
    assert resp.status_code == 200, resp.text
    assert resp.json()["checks"]["storage"] == "error"


async def test_readyz_checks_once_per_window_however_often_it_is_called(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
):
    """Callers share one run of the checks while it is running, even past the
    window, and reuse its answer until the window since it started has
    passed."""
    import asyncio
    from types import SimpleNamespace

    clock = 0.0
    monkeypatch.setattr(health, "time", SimpleNamespace(monotonic=lambda: clock))
    runs = 0
    release = asyncio.Event()

    async def counted() -> None:
        nonlocal runs
        runs += 1
        await release.wait()

    for name in health.CHECKS:
        monkeypatch.setitem(health.CHECKS, name, lambda: asyncio.sleep(0))
    monkeypatch.setitem(health.CHECKS, "database", counted)

    async def readyz() -> int:
        return (await client.get("/api/v1/readyz")).status_code

    waiting = [asyncio.create_task(readyz()) for _ in range(3)]
    while runs == 0:
        await asyncio.sleep(0)
    clock = health.READY_CACHE_SECONDS + 1
    waiting.append(asyncio.create_task(readyz()))
    await asyncio.sleep(0.01)
    release.set()
    assert await asyncio.gather(*waiting) == [200] * 4
    assert runs == 1

    # The finished run started at 0, so its answer has expired.
    assert await readyz() == 200
    assert runs == 2
    clock += health.READY_CACHE_SECONDS - 0.1
    assert await readyz() == 200
    assert runs == 2
    clock += 0.1
    assert await readyz() == 200
    assert runs == 3


async def test_probes_are_not_rate_limited(
    client: AsyncClient, rate_limit_of_one_per_minute
):
    """A cluster calls these on a fixed interval, so they must never be
    answered with a 429 — and the marker slowapi offers for that does not
    reach the middleware in an app with a catch-all route, so this asks the
    running limiter rather than the decorator."""
    for path in ("/api/v1/healthz", "/api/v1/readyz"):
        first = await client.get(path)
        second = await client.get(path)
        assert first.status_code == 200 and second.status_code == 200, (
            path,
            second.text,
        )


METRICS = "/api/v1/metrics"


async def test_metrics_answers_only_a_scrape_presenting_the_token(
    client: AsyncClient, session, monkeypatch: pytest.MonkeyPatch
):
    """The route is not there until a token is set, and then wants it as a
    bearer, compared with the space around it trimmed. A scrape reads the
    request counts, the build, the pools, the sessions, the process and the
    accounts active in each window."""
    monkeypatch.setattr(settings, "METRICS_TOKEN", None)
    resp = await client.get(METRICS, headers={"Authorization": "Bearer anything"})
    assert resp.status_code == 404

    monkeypatch.setattr(settings, "METRICS_TOKEN", "s3cret-token")
    for authorization in (None, "Bearer wrong", "Basic c2NyYXBlOnM=", "s3cret-token"):
        headers = {"Authorization": authorization} if authorization else {}
        resp = await client.get(METRICS, headers=headers)
        assert resp.status_code == 401, authorization
        assert resp.headers["www-authenticate"] == "Bearer"

    now = datetime.now(UTC)
    await create_user(session, last_active_at=now - timedelta(hours=2))
    await create_user(session, last_active_at=now - timedelta(days=3))
    await create_user(session, last_active_at=now - timedelta(days=40))
    await create_user(session)
    await client.get("/api/v1/version")

    resp = await client.get(METRICS, headers={"Authorization": "Bearer  s3cret-token"})

    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"].startswith("text/plain")
    body = resp.text
    assert (
        'initiative_http_requests_total{method="GET",route="/api/v1/version",status="200"}'
        in body
    )
    assert "initiative_build_info{version=" in body
    assert 'initiative_db_pool_connections{engine="request",state="idle"}' in body
    assert "initiative_sessions_active " in body
    assert "process_cpu_seconds_total" in body or "python_gc_objects" in body
    assert 'initiative_active_users{window="1d"} 1.0' in body
    assert 'initiative_active_users{window="7d"} 2.0' in body
    assert 'initiative_active_users{window="30d"} 2.0' in body
    assert 'initiative_queue_oldest_due_seconds{queue="email_outbox"} 0.0' in body
    assert 'initiative_email_outbox_sends_total{outcome="dead_lettered"}' in body
    assert "# TYPE initiative_runner_seconds_since_pass gauge" in body
    assert "# TYPE initiative_runner_stale_after_seconds gauge" in body


def _queue_age(queue: str) -> float | None:
    return REGISTRY.get_sample_value(
        "initiative_queue_oldest_due_seconds", {"queue": queue}
    )


async def test_a_scrape_ages_the_oldest_item_due_in_each_platform_queue(
    client: AsyncClient, session, monkeypatch: pytest.MonkeyPatch
):
    """From when it came due: mail sent, given up or waiting to be tried
    again is not due, and a queue with nothing due reads 0."""
    monkeypatch.setattr(settings, "METRICS_TOKEN", "s3cret-token")
    user = await create_user(session)
    community = await create_guild(session, creator=user)
    now = datetime.now(UTC)

    def mail(**fields) -> EmailOutboxItem:
        return EmailOutboxItem(
            user_id=user.id,
            category=NotificationCategory.mentions.value,
            subject="s",
            headline="h",
            body="b",
            **fields,
        )

    session.add_all(
        [
            mail(deliver_after=now - timedelta(minutes=20)),
            mail(deliver_after=now - timedelta(hours=2), sent_at=now),
            mail(deliver_after=now - timedelta(hours=3), failed_at=now),
            mail(deliver_after=now + timedelta(minutes=10), attempts=1),
            NoticeOutboxItem(
                user_id=user.id,
                type=NotificationType.task_assignment.value,
                data={},
                deliver_after=now + timedelta(minutes=5),
            ),
        ]
    )
    await session.exec(
        text(
            "INSERT INTO public.community_timers (community_id, kind, due_at)"
            " VALUES (:community, 'posts', now() - interval '5 minutes')"
        ).bindparams(community=community.id)
    )
    await session.commit()

    resp = await client.get(METRICS, headers={"Authorization": "Bearer s3cret-token"})

    assert resp.status_code == 200, resp.text
    assert 20 * 60 <= (_queue_age("email_outbox") or 0) < 21 * 60
    assert _queue_age("notice_outbox") == 0
    assert 5 * 60 <= (_queue_age("community_timers") or 0) < 6 * 60


async def test_a_queue_reading_that_hangs_is_abandoned_and_the_last_kept(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    """A slow database costs the scrape its timeout, never the scrape."""
    from app.db import session as db_session

    class Stuck:
        def connect(self) -> Stuck:
            return self

        async def __aenter__(self) -> None:
            await asyncio.Event().wait()

        async def __aexit__(self, *_exc: object) -> None:
            return None

    metrics.record_queue_ages({"email_outbox": 42.0})
    monkeypatch.setattr(db_session, "system_engine", Stuck())
    monkeypatch.setattr(health, "CHECK_TIMEOUT_SECONDS", 0.05)

    with caplog.at_level(logging.WARNING, logger=health.logger.name):
        await health._measure_queues()

    assert _queue_age("email_outbox") == 42
    assert "metrics: queue ages not measured" in caplog.text


async def test_page_views_are_counted_by_route_template(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
):
    def views(route: str) -> float:
        return (
            REGISTRY.get_sample_value("initiative_page_views_total", {"route": route})
            or 0.0
        )

    known = "/c/$communityId/i/$initiativeId/projects/$projectId/"
    before_known, before_other = views(known), views("other")

    monkeypatch.setattr(settings, "METRICS_TOKEN", None)
    resp = await client.post("/api/v1/page-views", json={"route": known})
    assert resp.status_code == 204, resp.text
    assert views(known) == before_known

    monkeypatch.setattr(settings, "METRICS_TOKEN", "s3cret-token")
    for route in (known, "/c/42/projects/913"):
        resp = await client.post("/api/v1/page-views", json={"route": route})
        assert resp.status_code == 204, resp.text

    assert views(known) == before_known + 1
    assert views("other") == before_other + 1
