"""Statement timing on the engines, how their pools hand out connections, and
the tools a commit created."""

from __future__ import annotations

import logging

import pytest
from prometheus_client import REGISTRY
from sqlalchemy import text

from app.core import audit_context, metrics
from app.core.config import settings
from app.db import cohorts
from app.db import session as db_session
from app.testing import create_guild, create_initiative, create_project, create_user

#: The pooled engines this module built when it was imported. The test harness
#: swaps each for the worker's own once a test starts, so they are read here,
#: while the suite is collected.
_ENGINES_BUILT_ON_IMPORT = (
    db_session.engine,
    db_session.system_engine,
    db_session.provisioning_engine,
    db_session.query_engine,
)


@pytest.fixture
def every_statement_is_slow(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(db_session, "SLOW_STATEMENT_SECONDS", 0.0)
    # The test engine is disposed at teardown; keep it out of the pool report.
    monkeypatch.setattr(metrics, "_watched_engines", {})


def _statements_timed(label: str) -> float:
    return (
        REGISTRY.get_sample_value(
            "initiative_db_statement_duration_seconds_count", {"engine": label}
        )
        or 0.0
    )


async def test_a_slow_statement_is_logged_with_its_request_and_never_its_values(
    engine, every_statement_is_slow, caplog: pytest.LogCaptureFixture
):
    db_session.instrument_engine(engine, "timed")
    before = _statements_timed("timed")

    _, token = audit_context.begin(request_id="req-slow-1")
    try:
        with caplog.at_level(logging.WARNING, logger=db_session.logger.name):
            async with engine.connect() as connection:
                await connection.execute(
                    text("SELECT :word AS said"), {"word": "hunter2"}
                )
    finally:
        audit_context.end(token)

    assert _statements_timed("timed") == before + 1
    assert REGISTRY.get_sample_value(
        "initiative_db_slow_statements_total", {"engine": "timed"}
    )
    [record] = [r for r in caplog.records if "timed" in r.getMessage()]
    line = record.getMessage()
    assert record.log_context["request_id"] == "req-slow-1"
    assert "SELECT" in line
    assert "hunter2" not in line


async def test_a_statement_whose_text_is_a_readers_keeps_it_out_of_the_log(
    engine, every_statement_is_slow, caplog: pytest.LogCaptureFixture
):
    db_session.instrument_engine(engine, "reader", log_text=False)

    with caplog.at_level(logging.WARNING, logger=db_session.logger.name):
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 'only mine' AS note"))

    [line] = [r.getMessage() for r in caplog.records if "reader" in r.getMessage()]
    assert "only mine" not in line
    assert "SELECT" not in line


async def test_ddl_is_timed_but_never_flagged(
    engine, every_statement_is_slow, caplog: pytest.LogCaptureFixture
):
    db_session.instrument_engine(engine, "ddl", flag_slow=False)
    before = _statements_timed("ddl")

    with caplog.at_level(logging.WARNING, logger=db_session.logger.name):
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))

    assert _statements_timed("ddl") == before + 1
    assert not [r for r in caplog.records if "ddl" in r.getMessage()]


def _tools_created(tool: str) -> float:
    return (
        REGISTRY.get_sample_value("initiative_tools_created_total", {"tool": tool})
        or 0.0
    )


async def test_a_tool_is_counted_once_its_creation_commits(session):
    user = await create_user(session)
    guild = await create_guild(session, creator=user)
    initiative = await create_initiative(session, guild, user)
    before = _tools_created("project")

    # Committed: counted.
    await create_project(session, initiative, user)
    # Flushed in a savepoint that rolls back, inside a transaction that
    # commits: not counted.
    savepoint = await session.begin_nested()
    await create_project(session, initiative, user, commit=False)
    await session.flush()
    await savepoint.rollback()
    await session.commit()
    # Flushed in a savepoint that is released, inside a transaction that rolls
    # back: not counted.
    async with session.begin_nested():
        await create_project(session, initiative, user, commit=False)
        await session.flush()
    await session.rollback()

    assert _tools_created("project") == before + 1


@pytest.fixture
def unwatched_pools(monkeypatch: pytest.MonkeyPatch) -> None:
    # Engines built here are disposed at teardown; keep them out of the pool
    # report, which would otherwise read them under the app's own labels.
    monkeypatch.setattr(metrics, "_watched_engines", {})


@pytest.mark.usefixtures("unwatched_pools")
async def test_a_pool_hands_out_the_connection_returned_last() -> None:
    """The connection that just served has its communities' catalog read; the
    one idle longest usually has not (``session.pool_options``)."""
    url = db_session.engine.url.render_as_string(hide_password=False)
    engines = [m.kw["bind"] for m in cohorts._build_makers(url, "request")]
    backend = text("SELECT pg_backend_pid()")
    try:
        async with engines[0].connect() as earlier, engines[0].connect() as later:
            first = (await earlier.execute(backend)).scalar_one()
            second = (await later.execute(backend)).scalar_one()
        # ``later`` went back to the pool first, ``earlier`` last.
        async with engines[0].connect() as following:
            assert (await following.execute(backend)).scalar_one() == first
        assert first != second
    finally:
        for engine in engines:
            await engine.dispose()


@pytest.mark.usefixtures("unwatched_pools")
async def test_every_pool_hands_out_last_returned_and_retires_by_age() -> None:
    # SQLAlchemy has no public reader for either setting, so this reads the
    # pool's own; the test above shows what the first one does.
    url = "postgresql+asyncpg://app_user:pw@db:5432/initiative"
    built = [
        m.kw["bind"]
        for m in (
            *cohorts._build_makers(url, "request"),
            *cohorts._build_makers(
                url, "query", pool_size=db_session.QUERY_POOL_SIZE, max_overflow=0
            ),
        )
    ]
    try:
        for engine in (*_ENGINES_BUILT_ON_IMPORT, *built):
            assert engine.pool._pool.use_lifo, engine.url
            assert engine.pool._recycle == settings.DB_POOL_RECYCLE_SECONDS, engine.url
    finally:
        for engine in built:
            await engine.dispose()
