"""A request answered end to end: the checks, the file, the emails, the page."""

import asyncio
import csv
import io
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import httpx2 as httpx
import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import select

from app.audit_export import exporter as exporter_module
from app.audit_export import store
from app.audit_export.config import (
    DATABASE,
    EMAIL_KEY,
    EMAIL_SALT,
    environment_without_the_secret_key,
    read_settings,
)
from app.audit_export.database import Database
from app.audit_export.exporter import PATH, Exporter
from app.audit_export.record import SETTLED_AFTER, Record, Seat
from app.audit_export.server import SESSION_COOKIE, build_app
from app.core.audit_events import AuditEventType
from app.core.config import settings as app_settings
from app.core.key_derivation import derive_database_password, derive_fernet_key
from app.core.rules import SetBy
from app.models.platform.audit_export import AuditExport
from app.models.platform.guild import CommunityRole
from app.services.platform import rules
from app.testing import create_audit_export
from app.testing.audit import emitted

NOW = datetime.now(UTC)
#: Long enough ago for the store to hold every line.
ENDED = NOW - timedelta(minutes=11)
OPENED = {"sec-fetch-mode": "navigate", "sec-fetch-dest": "document"}


def _line(at: datetime, uuid: str, **over) -> str:
    event = AuditEventType.GUILD_INVITE_CREATED
    return json.dumps(
        {
            "stream": "audit",
            "service": "initiative",
            "event_uuid": uuid,
            "event_type": event.value,
            "occurred_at": at.isoformat(),
            "actor_user_id": None,
            "target_user_id": None,
            "guild_id": 1,
            "target": None,
            "category": event.category.value,
            "is_write": True,
            "context": {"request_id": "r"},
            "detail": {},
            **over,
        },
        separators=(",", ":"),
    )


class LogStore:
    """Loki's ``query_range``, over lines held here."""

    def __init__(self) -> None:
        self.lines: list[tuple[int, str]] = []
        self.queries: list[str] = []
        self.broken = False

    def add(self, at: datetime, uuid: str, **over) -> None:
        self.lines.append((store._nanoseconds(at), _line(at, uuid, **over)))

    def answer(self, request: httpx.Request) -> httpx.Response:
        if self.broken:
            return httpx.Response(500)
        asked = request.url.params
        self.queries.append(asked["query"])
        start, end, limit = (int(asked[key]) for key in ("start", "end", "limit"))
        found = sorted(line for line in self.lines if start <= line[0] < end)[:limit]
        values = [[str(at), line] for at, line in found]
        return httpx.Response(
            200,
            json={
                "status": "success",
                "data": {
                    "resultType": "streams",
                    "result": [{"stream": {}, "values": values}],
                },
            },
        )

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.MockTransport(self.answer), base_url="http://loki"
        )


async def _read(log: LogStore, start: datetime, end: datetime) -> list[str]:
    async with log.client() as client:
        return [
            line["event_uuid"]
            async for line in store.lines(
                client, selector="{a}", guild_id=1, starts_at=start, ends_at=end
            )
        ]


async def test_every_line_is_read_once_across_pages_and_days(monkeypatch):
    monkeypatch.setattr(store, "PAGE", 3)
    log, start = LogStore(), NOW - timedelta(days=3)
    moments = [
        start,
        # A page ends inside this moment.
        *[start + timedelta(hours=1)] * 2,
        *[start + timedelta(hours=2)] * 2,
        start + timedelta(days=1),
        start + timedelta(days=2, hours=3),
    ]
    for index, at in enumerate(moments):
        log.add(at, str(index))
    log.add(NOW, "at the end, so not before it")
    read = await _read(log, start, NOW)
    assert sorted(read) == [str(index) for index in range(len(moments))]

    # More at one moment than a page holds can't be told apart from all of it.
    for index in range(3):
        log.add(start + timedelta(hours=1), f"more {index}")
    with pytest.raises(store.StoreUnavailable):
        await _read(log, start, NOW)


def test_a_superadmin_and_an_address_have_to_settle(tmp_path: Path):
    record = Record(tmp_path)
    first = Seat(1, 1, "a@example.com", "sealed", "en")
    late = Seat(1, 2, "b@example.com", "sealed-b", "en")
    moved = replace(first, address="new@example.com")

    def settled(seat: Seat, at: datetime) -> bool:
        return record.settled(seat.guild_id, seat.user_id, seat.address, now=at)

    # Their address sealed anew under another key, and nothing else about them.
    record.see([first], now=NOW)
    record.see([replace(first, address_sealed="sealed-again")], now=NOW)
    assert record.told_of(1, besides=9) == [("sealed-again", "en")]

    # Who is there on the first run is taken as always having been.
    record.see([first], now=NOW)
    record.see([first, late], now=NOW)
    assert settled(first, NOW) and not settled(late, NOW)
    after = NOW + SETTLED_AFTER
    assert settled(late, after)

    # A new address starts again, and so does somebody who left and came back.
    record.see([moved], now=after)
    assert not settled(moved, after) and not settled(first, after)
    # Whoever just stopped being one is still told.
    assert ("sealed-b", "en") in record.told_of(1, besides=1)
    record.see([moved, late], now=after)
    assert not settled(late, after)
    record.close()


def test_it_starts_again_without_the_secret_key():
    owner = "postgresql+asyncpg://owner:pw@db:5432/initiative"
    kept = environment_without_the_secret_key(
        {"SECRET_KEY": "k" * 64, "DATABASE_URL": owner, "APP_URL": "https://i.example"}
    )
    assert kept is not None
    assert set(kept) == {"APP_URL", EMAIL_KEY, DATABASE}
    password = derive_database_password("k" * 64, "app_audit_exporter")
    assert kept[DATABASE] == (
        f"postgresql+asyncpg://app_audit_exporter:{password}@db:5432/initiative"
    )
    assert environment_without_the_secret_key(kept) is None


@pytest.fixture
async def made(engine, session, acting_user, tmp_path, monkeypatch):
    """An exporter, its log store, the emails it sends, and a community with a
    superadmin who asked for an export."""
    seat = await acting_user(guild_role=CommunityRole.superadmin)
    other = await acting_user(guild_role=CommunityRole.superadmin, guild=seat.guild)
    await rules.put(
        session,
        "audit_export",
        True,
        guild_id=seat.guild.id,
        set_by=SetBy.deployment,
    )
    await session.commit()
    sent: list[tuple[str, str, dict]] = []
    monkeypatch.setattr(
        exporter_module.mail,
        "send",
        lambda _mail, to, kind, **values: sent.append((to, kind, values)),
    )
    key = derive_fernet_key(EMAIL_SALT, app_settings.SECRET_KEY).decode()
    url = engine.url.render_as_string(hide_password=False)
    settings = read_settings(
        {
            DATABASE: url,
            EMAIL_KEY: key,
            "APP_URL": "https://initiative.example",
            "AUDIT_LOG_QUERY_URL": "http://loki",
            "AUDIT_EXPORT_DIR": str(tmp_path),
            "SMTP_HOST": "mail",
            "SMTP_FROM_ADDRESS": "initiative@example.com",
        }
    )
    # The suite's own login, held to what the exporter's holds.
    own = create_async_engine(
        url, connect_args={"server_settings": {"role": "app_audit_exporter"}}
    )
    log = LogStore()
    async with log.client() as client:
        exporter = Exporter(settings, Database(own, key), Record(tmp_path), client)

        async def ask(format: str = "jsonl", ends_at: datetime = ENDED) -> UUID:
            export = await create_audit_export(
                session, seat.guild, seat.user, ends_at=ends_at, format=format
            )
            return export.id

        exporter.ask, exporter.log, exporter.sent = ask, log, sent
        exporter.seat, exporter.other = seat, other
        yield exporter
        exporter.record.close()
    await own.dispose()


async def _status(session, export_id) -> str:
    session.expire_all()
    return (
        await session.exec(
            select(AuditExport.status).where(AuditExport.id == export_id)
        )
    ).one()


async def test_the_person_who_asked_gets_the_file_and_nobody_else(made, session, capfd):
    seat, guild_id = made.seat, made.seat.guild.id
    seat_id, other_id = seat.user.id, made.other.user.id
    at = NOW - timedelta(days=1)
    made.log.add(at, "own", guild_id=guild_id, actor_user_id=seat_id)
    made.log.add(at, "another community", guild_id=guild_id + 1)
    made.log.add(
        at,
        "a hold",
        guild_id=guild_id,
        event_type=AuditEventType.HOLD_PLACED.value,
    )
    export = await made.ask()
    export_id = str(export)
    assert await made.answer_next() is True
    assert await made.answer_next() is False
    assert await _status(session, export) == "ready"
    assert made.log.queries
    assert all(f'"guild_id":{guild_id},' in query for query in made.log.queries)

    # The other superadmin hears first, and is not sent the link.
    assert [kind for _, kind, _ in made.sent] == ["made", "ready"]
    assert "link" not in made.sent[0][2]
    link = made.sent[1][2]["link"]
    assert link.startswith(f"https://initiative.example{PATH}/{export_id}?key=")

    who = {"mine": seat_id, "theirs": other_id}

    def whoami(request: httpx.Request) -> httpx.Response:
        # The key stays between the browser and the exporter.
        assert "key" not in str(request.url) + request.headers["cookie"]
        found = who.get(request.headers["cookie"].removeprefix(f"{SESSION_COOKIE}="))
        return httpx.Response(200 if found else 401, json={"id": found})

    app_client = httpx.AsyncClient(
        transport=httpx.MockTransport(whoami), base_url="http://app"
    )
    capfd.readouterr()
    async with (
        app_client,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=build_app(made, app_client)),
            base_url="https://initiative.example",
        ) as browser,
    ):
        page, file = f"{PATH}/{export_id}", f"{PATH}/{export_id}/download"
        # No key, or a wrong one: nothing here.
        assert (await browser.get(page)).status_code == 404
        assert (await browser.get(f"{page}?key=guess")).status_code == 404

        opened = await browser.get(link)
        assert (opened.status_code, opened.headers["location"]) == (303, page)
        cookie = opened.headers["set-cookie"].lower()
        assert f"path={page}" in cookie and "httponly" in cookie and "secure" in cookie

        signed_out = await browser.get(page)
        assert signed_out.status_code == 401
        assert "/login?next=" in signed_out.text and "key=" not in signed_out.text

        browser.cookies.set(SESSION_COOKIE, "theirs")
        assert (await browser.get(page)).status_code == 403
        assert (await browser.get(file, headers=OPENED)).status_code == 403

        browser.cookies.set(SESSION_COOKIE, "mine")
        shown = await browser.get(page)
        assert shown.status_code == 200
        assert "sandbox" in shown.headers["content-security-policy"]
        # A script's request is not a person's.
        for headers in ({}, {"sec-fetch-mode": "cors", "sec-fetch-dest": "empty"}):
            assert (await browser.get(file, headers=headers)).status_code == 403
        for _ in range(2):
            answer = await browser.get(file, headers=OPENED)
            assert answer.status_code == 200
            (row,) = [json.loads(line) for line in answer.text.splitlines()]
            assert (row["id"], row["actor_id"]) == ("own", seat_id)
        assert len(emitted(capfd, AuditEventType.AUDIT_EXPORT_DOWNLOADED)) == 2

        # Past its time, the file goes and the page says so.
        kept = made.record.file(export_id)
        made.record.keep(replace(kept, expires_at=NOW - timedelta(minutes=1)))
        await made.clear_expired()
        assert not made.path(export_id).exists()
        assert (await browser.get(page)).status_code == 404
    assert await _status(session, export) == "expired"


def test_a_csv_cell_opens_as_text():
    out = io.StringIO()
    row = dict.fromkeys(exporter_module.FIELDS, 7) | {"actor": "=1+1", "detail": {}}
    exporter_module._Csv(out).write(row)
    (read,) = csv.DictReader(io.StringIO(out.getvalue()))
    assert (read["actor"], read["actor_id"], read["detail"]) == ("'=1+1", "7", "{}")


async def test_one_that_ends_now_waits_for_its_last_lines(made, session):
    export_id = await made.ask(ends_at=datetime.now(UTC))

    assert not await made.answer_next()
    assert await _status(session, export_id) == "pending"


async def test_a_broken_store_leaves_no_file(made, session):
    made.log.broken = True
    export = await made.ask("csv")
    await made.answer_next()
    assert await _status(session, export) == "failed"
    assert [kind for _, kind, _ in made.sent] == ["failed"]
    assert not list(made.settings.directory.glob(f"{export}*"))


@pytest.mark.parametrize("lost", ["failed", "ready"])
async def test_the_database_going_away_leaves_nothing_stuck(
    made, session, monkeypatch, lost
):
    """An outcome that could not be written down: the request is answered on the
    next round, and no link has gone out to a file that is deleted."""
    made.log.broken = lost == "failed"
    export = await made.ask()
    finish = made.database.finish

    async def gone(*_, **__):
        raise ConnectionError("the database went away")

    async def round_over(_seconds):
        if made.database.finish is not gone:
            raise asyncio.CancelledError
        assert not [kind for _, kind, _ in made.sent if kind == "ready"]
        made.log.broken = False
        monkeypatch.setattr(made.database, "finish", finish)

    monkeypatch.setattr(made.database, "finish", gone)
    monkeypatch.setattr(exporter_module.asyncio, "sleep", round_over)
    with pytest.raises(asyncio.CancelledError):
        await made.run()
    assert await _status(session, export) == "ready"
    assert [kind for _, kind, _ in made.sent][-1] == "ready"
    assert made.path(str(export)).exists()


@pytest.mark.parametrize("why", ["too new", "not in the plan", "not a superadmin"])
async def test_who_is_refused(made, session, why):
    seat = made.seat
    if why == "too new":
        made.record.see([], now=NOW)
    elif why == "not in the plan":
        await rules.put(
            session,
            "audit_export",
            False,
            guild_id=seat.guild.id,
            set_by=SetBy.deployment,
        )
    else:
        seat.membership.role = CommunityRole.admin
        session.add(seat.membership)
    export = await made.ask()
    await made.answer_next()
    assert await _status(session, export) == "refused"
    assert made.log.queries == []
    kinds = [kind for _, kind, _ in made.sent]
    assert kinds == ([] if why == "not a superadmin" else ["refused"])
