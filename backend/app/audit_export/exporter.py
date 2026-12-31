"""Making one community's file at a time, and telling people about it."""

from __future__ import annotations

import asyncio
import csv
import json
import logging
import secrets
import sys
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any, TextIO
from uuid import uuid4

import httpx2 as httpx

from app.audit_export import mail, store
from app.audit_export.config import ExporterSettings
from app.audit_export.database import Database, People, Request
from app.audit_export.lines import entry, readable
from app.audit_export.record import Record, Seat, StoredFile, digest
from app.core.audit_events import SCHEMA_VERSION, SERVICE, AuditEventType
from app.services.platform.csv_export import neutralize_cell

logger = logging.getLogger(__name__)

#: How long a file, and the link to it, are kept.
KEPT_FOR = timedelta(days=7)

#: How often new requests are looked for, and superadmins taken note of.
POLL_SECONDS = 15
SEATS_EVERY = timedelta(minutes=5)

#: Where the exporter serves its files, under the address people open.
PATH = "/audit-exports"

FIELDS = (
    "id",
    "occurred_at",
    "event",
    "category",
    "is_write",
    "actor_id",
    "actor",
    "person_id",
    "person",
    "target_type",
    "target_id",
    "source_ip",
    "detail",
)


def say(at: datetime) -> str:
    return at.astimezone(UTC).strftime("%Y-%m-%d %H:%M")


def audit(
    event: AuditEventType,
    *,
    guild_id: int,
    user_id: int,
    detail: Mapping[str, Any],
    source_ip: str | None = None,
) -> None:
    """One line on the audit stream, in the shape the app writes
    (``app.services.audit``)."""
    context: dict[str, Any] = {"request_id": uuid4().hex}
    if source_ip:
        context["source_ip"] = source_ip
    line = {
        "stream": "audit",
        "service": SERVICE,
        "schema_version": SCHEMA_VERSION,
        "event_uuid": str(uuid4()),
        "event_type": event.value,
        "occurred_at": datetime.now(UTC).isoformat(),
        "actor_user_id": user_id,
        "target_user_id": None,
        "guild_id": guild_id,
        "target": None,
        "tier": event.tier,
        "category": event.category.value,
        "is_write": event.is_write,
        "context": context,
        "detail": dict(detail),
    }
    print(json.dumps(line, separators=(",", ":")), file=sys.stdout, flush=True)


class _Csv:
    def __init__(self, out: TextIO) -> None:
        self._writer = csv.writer(out)
        self._writer.writerow(FIELDS)

    def write(self, row: Mapping[str, Any]) -> None:
        cells = {**row, "detail": json.dumps(row["detail"])}
        self._writer.writerow(neutralize_cell(cells[name]) for name in FIELDS)


class _JsonLines:
    def __init__(self, out: TextIO) -> None:
        self._out = out

    def write(self, row: Mapping[str, Any]) -> None:
        self._out.write(json.dumps(row, ensure_ascii=False) + "\n")


class Exporter:
    def __init__(
        self,
        settings: ExporterSettings,
        database: Database,
        record: Record,
        client: httpx.AsyncClient,
    ) -> None:
        self.settings = settings
        self.database = database
        self.record = record
        self._client = client

    def path(self, export_id: str) -> Path:
        return self.settings.directory / f"{export_id}.export"

    async def take_note(self) -> list[Seat]:
        """Remember who the superadmins are now."""
        seats = await self.database.seats()
        self.record.see(seats, now=datetime.now(UTC))
        return seats

    async def clear_expired(self) -> None:
        now = datetime.now(UTC)
        for file in self.record.past(now):
            self.path(file.export_id).unlink(missing_ok=True)
            await self.database.finish(file.export_id, "expired", now=now)
            self.record.forget(file.export_id)

    async def answer_next(self) -> bool:
        """Answer the oldest request there is, if there is one."""
        request = await self.database.claim(arrived=datetime.now(UTC) - store.ARRIVAL)
        if request is None:
            return False
        try:
            await self._answer(request)
        except Exception:
            logger.exception("audit export %s failed", request.id)
            self.path(str(request.id)).unlink(missing_ok=True)
            self.record.forget(str(request.id))
            await self._end(request, "failed")
        return True

    async def _answer(self, request: Request) -> None:
        seat = next(
            (
                seat
                for seat in await self.take_note()
                if (seat.guild_id, seat.user_id) == (request.guild_id, request.user_id)
            ),
            None,
        )
        if (
            seat is None
            or not await self.database.included(request.guild_id)
            or not self.record.settled(
                seat.guild_id, seat.user_id, seat.address, now=datetime.now(UTC)
            )
        ):
            await self._end(request, "refused")
            return

        people = await self.database.people(request.guild_id)
        count = await self._write(request, people)
        now = datetime.now(UTC)
        expires_at = now + KEPT_FOR
        token = secrets.token_urlsafe(32)
        export_id = str(request.id)
        self.record.keep(
            StoredFile(
                export_id,
                request.guild_id,
                request.user_id,
                digest(token),
                request.format,
                expires_at,
            )
        )
        # The others hear of it before the link goes out.
        await self._tell_the_others(request, people)
        # Written before the link goes out: nothing after a sent link may fail
        # and take the file with it.
        await self.database.finish(export_id, "ready", now=now, expires_at=expires_at)
        await self._send(
            seat.address,
            "ready",
            locale=seat.locale,
            link=f"{self.settings.public_url}{PATH}/{export_id}?key={token}",
            community=people.community,
            expires=say(expires_at),
        )
        self._audit_end(request, "ready", entries=count)

    async def _write(self, request: Request, people: People) -> int:
        """The whole file, or none: it takes its name once it is complete."""
        final = self.path(str(request.id))
        partial_file = final.with_suffix(".partial")
        count = 0
        try:
            with partial_file.open("w", encoding="utf-8", newline="") as out:
                partial_file.chmod(0o600)
                rows = _Csv(out) if request.format == "csv" else _JsonLines(out)
                async for line in store.lines(
                    self._client,
                    selector=self.settings.query_selector,
                    guild_id=request.guild_id,
                    starts_at=request.starts_at,
                    ends_at=request.ends_at,
                ):
                    if readable(line, guild_id=request.guild_id):
                        rows.write(
                            entry(line, handles=people.handles, staff=people.staff)
                        )
                        count += 1
            partial_file.rename(final)
        finally:
            partial_file.unlink(missing_ok=True)
        return count

    async def _tell_the_others(self, request: Request, people: People) -> None:
        who = people.handles.get(request.user_id, "")
        told = set()
        for sealed, locale in self.record.told_of(
            request.guild_id, besides=request.user_id
        ):
            address = self.database.open_address(sealed)
            if address is None or address in told:
                continue
            told.add(address)
            try:
                await self._send(
                    address,
                    "made",
                    locale=locale,
                    community=people.community,
                    who=who,
                    starts=say(request.starts_at),
                    ends=say(request.ends_at),
                )
            except OSError:
                logger.exception("could not tell a superadmin of an audit export")

    async def _send(self, to: str, kind: str, **values: Any) -> None:
        await asyncio.to_thread(
            partial(mail.send, self.settings.mail, to, kind, **values)
        )

    async def _end(self, request: Request, status: str) -> None:
        """A request that came to nothing, said to whoever made it."""
        await self.database.finish(request.id, status, now=datetime.now(UTC))
        self._audit_end(request, status)
        try:
            seats = await self.database.seats()
            people = await self.database.people(request.guild_id)
            for seat in seats:
                if (seat.guild_id, seat.user_id) == (request.guild_id, request.user_id):
                    await self._send(
                        seat.address,
                        status,
                        locale=seat.locale,
                        community=people.community,
                    )
        except Exception:
            logger.exception("could not say how audit export %s went", request.id)

    @staticmethod
    def _audit_end(request: Request, outcome: str, **more: Any) -> None:
        audit(
            AuditEventType.AUDIT_EXPORT_FINISHED,
            guild_id=request.guild_id,
            user_id=request.user_id,
            detail={"export_id": str(request.id), "outcome": outcome, **more},
        )

    async def run(self) -> None:
        """Answer requests until cancelled."""
        noted = datetime.min.replace(tzinfo=UTC)
        while True:
            try:
                # Requests are answered one at a time, so one still running here
                # was cut short, by a restart or by the database going away.
                await self.database.release_interrupted()
                if datetime.now(UTC) - noted >= SEATS_EVERY:
                    await self.take_note()
                    noted = datetime.now(UTC)
                await self.clear_expired()
                while await self.answer_next():
                    pass
            except Exception:
                logger.exception("the audit exporter could not do its rounds")
            await asyncio.sleep(POLL_SECONDS)
