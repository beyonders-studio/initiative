"""A container plug-in's own part of a backup, and of its restore.

A container plug-in keeps its data in a database of its own, so a community's
backup can carry that data only if the plug-in hands it over. Only a plug-in
this project publishes is asked (``definitions.published_by_us``); any other
publisher backs up its own data on its own platform, and is told nothing.

* **Backup.** :func:`ask_backup` sends the ``backup`` hook at once
  (``community_hooks.call_now``) while the backup job runs. The plug-in answers
  202 and uploads its part, 204 when it has nothing to keep, or 404 when it
  does not take the hook.
* **Restore.** :func:`queue_restore` stores the part beside the restore and
  queues the ``restore`` hook on the community's hook queue, behind whatever
  the plug-in already has waiting there, so it goes once the install's
  ``installed`` has. Its body is built when it is sent (:func:`restore_body`).
  The plug-in reads the part and the id map, and reports how writing it ended.

**A part** is one install, one job (the backup's or the restore's
``data_jobs`` row), and one direction. Its record is an entry in the job's
``plugin_parts``, keyed by its id, which leads with the job's id so the routes
find the row. The entry holds the part's state, its deadline, and the SHA-256
of the token the hook handed the plug-in; the token itself is kept nowhere. An
entry is only ever changed by one statement that merges into it, conditional
on its state, so a part moves on once whoever races for it, and the job's own
columns (``updated_at``, which its render watches) are left alone.

**The routes** (``tenant_endpoints/plugin_parts.py``) take that token as their
whole credential. It is checked against the part's hash before anything else
about the part is read, and is accepted only for its own part, in its own
direction, before its deadline, while its install is live in the community;
every other request is answered as a part that does not exist. Each runs on
the system engine routed into the community with ``guild_id`` alone, in short
transactions, and holds no connection while bytes move.

A part's bytes are stored in the community's storage beside the job's own
file: a backup's under ``exports/``, a restore's and its id map under
``imports/``.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import secrets
import tempfile
from collections.abc import AsyncGenerator, AsyncIterator, Iterable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal, NoReturn

from sqlalchemy import func, literal, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import API_V1_STR, settings
from app.core.errors import CodedError
from app.core.messages import PluginPartMessages
from app.db import cohorts
from app.db.query import ids_in
from app.db.request_context import SystemGuild, Unattributed
from app.db.session import set_rls_context
from app.models.platform.guild import Guild
from app.models.platform.marketplace import MarketplaceListing
from app.models.tenant.data_job import DataJob, DataJobDirection
from app.models.tenant.guild_plugin import GuildPlugin
from app.schemas.tenant.backup_export import PluginPartState
from app.services.export.limits import EXPORT_MAX_BACKUP_UPLOAD_BYTES
from app.services.marketplace import community_hooks, registration_lookup
from app.services.marketplace.definitions import published_by_us
from app.services.marketplace.registration_lookup import RegistrationSnapshot
from app.services.storage import ReadableBlob, get_guild_storage
from app.services.tenant import plugin_connection_flows as flows

logger = logging.getLogger(__name__)

__all__ = [
    "BACKUP_DEADLINE",
    "RESTORE_DEADLINE",
    "Asked",
    "Part",
    "PartDirection",
    "PartRefused",
    "ask_backup",
    "close_parts",
    "fail_overdue",
    "id_map",
    "parts_of",
    "queue_restore",
    "receive",
    "report",
    "restore_body",
    "restore_unanswered",
    "restoring",
]

#: How long a plug-in has to upload its part once it is asked.
BACKUP_DEADLINE = timedelta(minutes=30)
#: How long a plug-in has to read a restored part and report.
RESTORE_DEADLINE = timedelta(hours=24)
#: The longest format name a part is uploaded with.
FORMAT_MAX_LENGTH = 64
#: The longest detail a restore's report keeps.
DETAIL_MAX_LENGTH = 500
#: How much of an upload is held before it is written to disk.
_SPOOL_BYTES = 1024 * 1024

#: Where the routes answer, under a community.
PARTS_PATH = "plugin-parts"


class PartDirection(StrEnum):
    backup = "backup"
    restore = "restore"


class PartRefused(CodedError):
    """A route's refusal of a request for a part."""

    status_code = 404


@dataclass(frozen=True)
class Part:
    """One part, as its job's ``plugin_parts`` records it."""

    id: str
    install_id: int
    listing_uid: str
    #: The install's name in the community, as a report shows it.
    name: str
    direction: PartDirection
    state: PluginPartState
    expires_at: datetime
    #: The initiative a backup of one initiative holds; ``None`` for the
    #: community's.
    initiative_id: int | None = None
    #: The most a backup part may be.
    upload_limit: int | None = None
    #: The plug-in's own name and version for what the part holds.
    format: str | None = None
    schema_version: int | None = None
    size: int | None = None
    #: Why it failed, or what the plug-in reported.
    detail: str | None = None
    #: Where its bytes are, in the community's storage.
    file_ref: str | None = None
    #: A restore's id map, beside it.
    id_map_ref: str | None = None

    @property
    def job_id(self) -> int:
        return int(self.id.partition("-")[0])


def _part(part_id: str, entry: Any) -> Part | None:
    if not isinstance(entry, dict):
        return None
    return Part(
        id=part_id,
        install_id=int(entry["install_id"]),
        listing_uid=str(entry["listing_uid"]),
        name=str(entry.get("name") or entry["listing_uid"]),
        direction=PartDirection(entry["direction"]),
        state=PluginPartState(entry["state"]),
        expires_at=datetime.fromisoformat(entry["expires_at"]),
        initiative_id=entry.get("initiative_id"),
        upload_limit=entry.get("upload_limit"),
        format=entry.get("format"),
        schema_version=entry.get("schema_version"),
        size=entry.get("size"),
        detail=entry.get("detail"),
        file_ref=entry.get("file_ref"),
        id_map_ref=entry.get("id_map_ref"),
    )


def parts_of(job: DataJob) -> list[Part]:
    """The parts ``job`` records, oldest deadline first."""
    parts = [_part(part_id, entry) for part_id, entry in job.plugin_parts.items()]
    return sorted((p for p in parts if p is not None), key=lambda p: p.expires_at)


async def restoring(session: AsyncSession, install_id: int) -> bool:
    """Whether a restore into the community is still writing the install
    ``install_id``'s part: one of its restore parts waits before its deadline.
    ``session`` is routed into the community."""
    now = datetime.now(UTC)
    imports = await session.exec(
        select(DataJob).where(
            DataJob.direction == DataJobDirection.import_,
            col(DataJob.created_at) > now - RESTORE_DEADLINE,
        )
    )
    return any(
        part.install_id == install_id
        and part.direction is PartDirection.restore
        and part.state is PluginPartState.pending
        and part.expires_at > now
        for job in imports
        for part in parts_of(job)
    )


# --- tokens, ids and addresses -------------------------------------------------


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _new_id(job_id: int) -> str:
    return f"{job_id}-{secrets.token_hex(8)}"


def _job_of(part_id: str) -> int | None:
    """The job a part id leads with, or ``None`` when it is not one."""
    job, dash, rest = part_id.partition("-")
    if not dash or not rest or len(part_id) > 64:
        return None
    if not (job.isascii() and job.isdigit()) or len(job) > 18:
        return None
    return int(job)


def _bearer(authorization: str | None) -> str | None:
    scheme, _, token = (authorization or "").partition(" ")
    token = token.strip()
    if scheme.lower() != "bearer" or not token or len(token) > 256:
        return None
    return token


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _url(guild_id: int, part_id: str, leaf: str = "") -> str:
    """The absolute address of one of a part's routes."""
    base = settings.APP_URL.rstrip("/")
    return f"{base}{API_V1_STR}/c/{guild_id}/{PARTS_PATH}/{part_id}{leaf}"


# --- the record ----------------------------------------------------------------

_PARTS: Any = DataJob.__table__.c.plugin_parts  # type: ignore[attr-defined]
_JOBS: Any = DataJob.__table__  # type: ignore[attr-defined]


def _merged(part_id: str, changes: Mapping[str, Any]) -> Any:
    """``plugin_parts`` with ``changes`` merged into one part's entry."""
    entry = _PARTS[part_id].op("||", return_type=JSONB)(
        literal(dict(changes), type_=JSONB)
    )
    return _PARTS.op("||", return_type=JSONB)(
        func.jsonb_build_object(part_id, entry, type_=JSONB)
    )


async def _add(
    session: AsyncSession,
    job_id: int,
    part_id: str,
    entry: Mapping[str, Any],
    *,
    replacing: Iterable[str] = (),
) -> None:
    """Record a new part on its job, dropping ``replacing``."""
    kept = _PARTS
    for old in replacing:
        kept = kept.op("-", return_type=JSONB)(literal(old))
    await session.exec(
        update(_JOBS)
        .where(_JOBS.c.id == job_id)
        .values(
            plugin_parts=kept.op("||", return_type=JSONB)(
                func.jsonb_build_object(
                    part_id, literal(dict(entry), type_=JSONB), type_=JSONB
                )
            )
        )
    )


async def _move(
    session: AsyncSession,
    part_id: str,
    changes: Mapping[str, Any],
    *,
    from_states: Iterable[PluginPartState] = (PluginPartState.pending,),
    token_hash: str | None = None,
) -> bool:
    """Merge ``changes`` into the part if it is in one of ``from_states`` (and
    still holds ``token_hash``, when given). Whether it was."""
    job_id = _job_of(part_id)
    if job_id is None:
        return False
    conditions = [
        _JOBS.c.id == job_id,
        ids_in(_PARTS[part_id]["state"].astext, [state.value for state in from_states]),
    ]
    if token_hash is not None:
        conditions.append(_PARTS[part_id]["token_hash"].astext == token_hash)
    moved = await session.exec(
        update(_JOBS).where(*conditions).values(plugin_parts=_merged(part_id, changes))
    )
    return bool(moved.rowcount)


async def _entry(session: AsyncSession, part_id: str) -> tuple[Part | None, str]:
    """The part and its token's hash (empty when it holds none)."""
    job_id = _job_of(part_id)
    if job_id is None:
        return None, ""
    entry = (
        await session.exec(select(_PARTS[part_id]).where(_JOBS.c.id == job_id))
    ).first()
    if not isinstance(entry, dict):
        return None, ""
    return _part(part_id, entry), str(entry.get("token_hash") or "")


async def fail_overdue(session: AsyncSession, job: DataJob) -> list[str]:
    """Mark each of the job's parts still waiting past its deadline
    ``failed``, on ``session``'s transaction. Returns their ids."""
    now = datetime.now(UTC)
    overdue = [
        part.id
        for part in parts_of(job)
        if part.state is PluginPartState.pending and part.expires_at <= now
    ]
    return [
        part_id
        for part_id in overdue
        if await _move(session, part_id, _closed(PluginPartState.failed, "deadline"))
    ]


async def close_parts(
    session: AsyncSession, *, guild_id: int, job: DataJob, every: bool = False
) -> None:
    """Close the job's parts past their deadline (every one, with ``every``),
    on ``session``'s transaction: one still waiting is ``failed``, and what
    each holds in storage is deleted."""
    now = datetime.now(UTC)
    closing = [
        part
        for part in parts_of(job)
        if (every or part.expires_at <= now)
        and (
            part.state is PluginPartState.pending
            or part.file_ref is not None
            or part.id_map_ref is not None
        )
    ]
    for part in closing:
        changes: dict[str, Any] = {"file_ref": None, "id_map_ref": None}
        if part.state is PluginPartState.pending:
            changes |= _closed(PluginPartState.failed, "deadline")
        await _move(session, part.id, changes, from_states=tuple(PluginPartState))
    await _drop_files(guild_id, closing)


def _closed(state: PluginPartState, detail: str | None = None) -> dict[str, Any]:
    """A part's final state. Its token still opens it until its deadline, so
    a second upload is told the part is closed rather than not there."""
    return {"state": state.value, "detail": detail}


# --- who is asked --------------------------------------------------------------


async def _registration(
    session: AsyncSession, install: GuildPlugin
) -> RegistrationSnapshot | None:
    """Where ``install``'s part hooks go: a container's registration, when the
    install's listing is one this project publishes. ``None`` for every
    other install, which is sent nothing."""
    public_id = registration_lookup.service_public_id(install.definition)
    if public_id is None or registration_lookup.is_declarative(install.definition):
        return None
    registration = (await registration_lookup.load_registrations()).get(public_id)
    if registration is None or registration.declarative or not registration.base_url:
        return None
    listing = (
        await session.exec(
            select(MarketplaceListing.source, MarketplaceListing.public_id).where(
                MarketplaceListing.uid == install.listing_uid
            )
        )
    ).first()
    if listing is None or not published_by_us(*listing):
        return None
    return registration


# --- a backup ------------------------------------------------------------------

#: What a plug-in answered ``backup`` with.
BackupAnswer = Literal["upload", "empty", "not_taken", "failed"]


@dataclass(frozen=True)
class Asked:
    """A plug-in asked for its part of a backup: the part, and its answer.
    ``upload`` leaves the part ``pending`` until its upload or deadline."""

    part_id: str
    answer: BackupAnswer


async def ask_backup(
    session: AsyncSession,
    *,
    guild_id: int,
    job: DataJob,
    install: GuildPlugin,
    initiative_id: int | None,
    upload_limit: int = EXPORT_MAX_BACKUP_UPLOAD_BYTES,
) -> Asked | None:
    """Ask ``install``'s plug-in for its part of the backup ``job`` holds,
    now. ``initiative_id`` is the initiative a backup of one holds, ``None``
    for the community's; ``upload_limit`` is what the part may take of the
    backup's upload limit.

    ``None``, with nothing recorded or sent, for an install that is not a
    container this project publishes. Otherwise the part is recorded, in
    place of any earlier one of the install's on the job, and ``session`` is
    committed before the hook is sent, since the plug-in may upload before it
    answers; it is committed again with the answer. A plug-in that is not
    live in the community is sent nothing, and its part is ``failed``.
    ``session`` is routed into the community, and anything it holds
    uncommitted is committed with the part."""
    registration = await _registration(session, install)
    if registration is None or install.id is None or job.id is None:
        return None
    part_id = _new_id(job.id)
    token = secrets.token_urlsafe(32)
    now = datetime.now(UTC)
    expires_at = now + BACKUP_DEADLINE
    live = registration.live_in(guild_id)
    replacing = await _earlier(session, job.id, install.id)
    await _add(
        session,
        job.id,
        part_id,
        {
            "install_id": install.id,
            "listing_uid": install.listing_uid,
            "name": install.name,
            "direction": PartDirection.backup.value,
            "state": (
                PluginPartState.pending if live else PluginPartState.failed
            ).value,
            "detail": None if live else "not_live",
            "token_hash": _hash(token) if live else None,
            "expires_at": expires_at.isoformat(),
            "initiative_id": initiative_id,
            "upload_limit": upload_limit,
        },
        replacing=[part.id for part in replacing],
    )
    await session.commit()
    await _drop_files(guild_id, replacing)
    if not live:
        return Asked(part_id, "failed")

    answer, detail = await _send_backup(
        registration,
        guild_id=guild_id,
        install_id=install.id,
        body={
            "backup": {
                "part_id": part_id,
                "scope": {"initiative_id": initiative_id},
                "deadline": _iso(expires_at),
                "upload": {"url": _url(guild_id, part_id), "token": token},
            }
        },
    )
    if answer != "upload":
        await _move(session, part_id, _closed(PluginPartState(answer), detail))
        await session.commit()
    return Asked(part_id, answer)


async def _earlier(session: AsyncSession, job_id: int, install_id: int) -> list[Part]:
    """The install's parts the job already records."""
    entries = (
        await session.exec(select(_PARTS).where(_JOBS.c.id == job_id))
    ).first() or {}
    parts = (_part(part_id, entry) for part_id, entry in entries.items())
    return [p for p in parts if p is not None and p.install_id == install_id]


async def _send_backup(
    registration: RegistrationSnapshot,
    *,
    guild_id: int,
    install_id: int,
    body: Mapping[str, Any],
) -> tuple[BackupAnswer, str | None]:
    """Send ``backup`` and read its answer: 202 is an upload to come, 204
    nothing to keep, 404 a hook the plug-in does not take, and anything else,
    or no answer, a failure, with why."""
    try:
        answered = await community_hooks.call_now(
            "backup",
            public_id=registration.public_id,
            base_url=registration.base_url,
            guild_id=guild_id,
            install_id=install_id,
            body=body,
        )
    except flows.HookError as exc:
        if exc.status == 404:
            return "not_taken", None
        return "failed", "no_answer" if exc.status is None else f"answered_{exc.status}"
    except TimeoutError:
        return "failed", "no_answer"
    if answered.status == 202:
        return "upload", None
    if answered.status == 204:
        return "empty", None
    return "failed", f"answered_{answered.status}"


# --- a restore -----------------------------------------------------------------


async def queue_restore(
    session: AsyncSession,
    *,
    guild_id: int,
    job: DataJob,
    install: GuildPlugin,
    data: Path,
    format: str,
    schema_version: int,
    id_map: Mapping[str, Any],
    initiative_id: int | None,
) -> str | None:
    """Hand ``install``'s plug-in back its part of a restored backup: store
    ``data`` (the part's bytes, on disk) and ``id_map`` beside the restore
    ``job``, record the part, and queue the ``restore`` hook, in ``session``'s
    transaction, so nothing is sent if it rolls back. Returns the part's id.

    ``format`` and ``schema_version`` are what the part was uploaded with,
    ``initiative_id`` the initiative the backup held (``None`` for a
    community's). ``None``, with nothing stored or queued, for an install that
    is not a container this project publishes. The hook goes behind whatever
    the plug-in has waiting in the community, an install's ``installed``
    among it, and its token is minted as it is sent (:func:`restore_body`)."""
    registration = await _registration(session, install)
    if registration is None or install.id is None or job.id is None:
        return None
    part_id = _new_id(job.id)
    file_ref = f"imports/{part_id}-part"
    id_map_ref = f"imports/{part_id}-ids.json"
    storage = get_guild_storage(guild_id)
    await asyncio.to_thread(
        storage.write_file, file_ref, data, content_type="application/octet-stream"
    )
    await asyncio.to_thread(
        storage.write,
        id_map_ref,
        json.dumps(dict(id_map)).encode(),
        content_type="application/json",
    )
    await _add(
        session,
        job.id,
        part_id,
        {
            "install_id": install.id,
            "listing_uid": install.listing_uid,
            "name": install.name,
            "direction": PartDirection.restore.value,
            "state": PluginPartState.pending.value,
            "token_hash": None,
            "expires_at": (datetime.now(UTC) + RESTORE_DEADLINE).isoformat(),
            "initiative_id": initiative_id,
            "format": format,
            "schema_version": schema_version,
            "size": data.stat().st_size,
            "file_ref": file_ref,
            "id_map_ref": id_map_ref,
        },
    )
    await community_hooks.queue_community_hooks(
        session,
        guild_id=guild_id,
        public_id=registration.public_id,
        hooks=("restore",),
        install_id=install.id,
        body={"part_id": part_id},
    )
    return part_id


async def restore_body(guild_id: int, stored: Mapping[str, Any]) -> dict | None:
    """The ``restore`` hook's body as it is sent: a new token for the part,
    whose hash replaces any an earlier attempt minted, so only the token the
    plug-in last received reads it. ``None``, and nothing sent, once the part
    is no longer waiting; one past its deadline is marked ``failed``."""
    part_id = str(stored.get("part_id") or "")
    token = secrets.token_urlsafe(32)
    try:
        async with _routed(guild_id) as session:
            part, _ = await _entry(session, part_id)
            if (
                part is None
                or part.direction is not PartDirection.restore
                or part.state is not PluginPartState.pending
            ):
                return None
            if part.expires_at <= datetime.now(UTC):
                await _move(
                    session, part_id, _closed(PluginPartState.failed, "deadline")
                )
                await session.commit()
                return None
            if not await _move(session, part_id, {"token_hash": _hash(token)}):
                return None
            await session.commit()
    except PartRefused:
        return None
    return {
        "restore": {
            "part_id": part_id,
            "deadline": _iso(part.expires_at),
            "format": part.format,
            "schema_version": part.schema_version,
            "scope": {"initiative_id": part.initiative_id},
            "download": {"url": _url(guild_id, part_id, "/data"), "token": token},
            "id_map": {"url": _url(guild_id, part_id, "/id-map")},
            "report": {"url": _url(guild_id, part_id, "/report")},
        }
    }


async def restore_unanswered(
    guild_id: int, stored: Mapping[str, Any], outcome: str
) -> None:
    """A ``restore`` hook that will never reach its plug-in: its part is
    ``not_taken`` when the plug-in does not take the hook, else ``failed``."""
    part_id = str(stored.get("part_id") or "")
    state = (
        PluginPartState.not_taken if outcome == "not_taken" else PluginPartState.failed
    )
    detail = outcome if state is PluginPartState.failed else None
    try:
        async with _routed(guild_id) as session:
            await _move(session, part_id, _closed(state, detail))
            await session.commit()
    except PartRefused:
        return


# --- the routes ----------------------------------------------------------------


@asynccontextmanager
async def _routed(guild_id: int) -> AsyncGenerator[AsyncSession]:
    """A system session routed into the community with ``guild_id`` alone;
    refused as a part that does not exist when there is no such community,
    or it is being purged."""
    async with cohorts.system_session(guild_id) as session:
        await set_rls_context(session, Unattributed())
        there = (
            await session.exec(
                select(Guild.id).where(
                    Guild.id == guild_id, col(Guild.purge_started_at).is_(None)
                )
            )
        ).first()
        if there is None:
            raise PartRefused(PluginPartMessages.NOT_FOUND)
        await set_rls_context(session, SystemGuild(guild_id))
        yield session


async def _admit(
    guild_id: int, part_id: str, authorization: str | None, direction: PartDirection
) -> tuple[Part, str]:
    """The part a route was called for, and its token's hash, if the token
    is the part's, for ``direction``, before its deadline, while its install
    is live in the community. Raises :class:`PartRefused` otherwise, the same
    for every reason."""
    token = _bearer(authorization)
    if token is None or _job_of(part_id) is None:
        raise PartRefused(PluginPartMessages.NOT_FOUND)
    presented = _hash(token)
    async with _routed(guild_id) as session:
        part, held = await _entry(session, part_id)
        if part is None or not hmac.compare_digest(held.encode(), presented.encode()):
            raise PartRefused(PluginPartMessages.NOT_FOUND)
        if part.direction is not direction or part.expires_at <= datetime.now(UTC):
            raise PartRefused(PluginPartMessages.NOT_FOUND)
        install = await session.get(GuildPlugin, part.install_id)
        registration = (
            None if install is None else await _registration(session, install)
        )
        if registration is None or not registration.live_in(guild_id):
            raise PartRefused(PluginPartMessages.NOT_FOUND)
    return part, presented


def _format_of(value: str | None) -> str:
    if (
        not value
        or len(value) > FORMAT_MAX_LENGTH
        or not value.isascii()
        or not value.isprintable()
    ):
        raise PartRefused(PluginPartMessages.INVALID_HEADERS, 422)
    return value


def _schema_version_of(value: str | None) -> int:
    if not value or not value.isascii() or not value.isdigit() or len(value) > 9:
        raise PartRefused(PluginPartMessages.INVALID_HEADERS, 422)
    return int(value)


def _length_of(value: str | None) -> int | None:
    if value and value.isascii() and value.isdigit():
        return int(value)
    return None


async def receive(
    guild_id: int,
    part_id: str,
    authorization: str | None,
    *,
    format: str | None,
    schema_version: str | None,
    content_length: str | None,
    chunks: AsyncIterator[bytes],
) -> None:
    """Store a backup part's upload, as the plug-in streams it. Accepted
    once: a part that is not waiting for one is refused (409), as is a second
    upload racing the first to finish. One over the part's limit is refused
    (413), and the part is then ``too_large``."""
    part, token_hash = await _admit(
        guild_id, part_id, authorization, PartDirection.backup
    )
    if part.state is not PluginPartState.pending:
        raise PartRefused(PluginPartMessages.ALREADY_UPLOADED, 409)
    name, version = _format_of(format), _schema_version_of(schema_version)
    limit = (
        EXPORT_MAX_BACKUP_UPLOAD_BYTES
        if part.upload_limit is None
        else part.upload_limit
    )
    declared = _length_of(content_length)
    if declared is not None and declared > limit:
        await _too_large(guild_id, part_id, token_hash)
    key = f"exports/{part_id}-{secrets.token_hex(4)}"
    storage = get_guild_storage(guild_id)
    try:
        size = await _store(storage, key, chunks, limit)
    except _Overflow:
        await _too_large(guild_id, part_id, token_hash)
    async with _routed(guild_id) as session:
        stored = await _move(
            session,
            part_id,
            {
                "state": PluginPartState.included.value,
                "format": name,
                "schema_version": version,
                "size": size,
                "file_ref": key,
            },
            token_hash=token_hash,
        )
        await session.commit()
    if not stored:
        await asyncio.to_thread(storage.delete, key)
        raise PartRefused(PluginPartMessages.ALREADY_UPLOADED, 409)


class _Overflow(Exception):
    """An upload ran past its part's limit."""


async def _store(
    storage: Any, key: str, chunks: AsyncIterator[bytes], limit: int
) -> int:
    """Write the upload to disk as it arrives, counting it against
    ``limit``, then put it in storage. Returns its size."""
    spool = await asyncio.to_thread(tempfile.NamedTemporaryFile, delete=False)
    path = Path(spool.name)
    try:
        size = 0
        with spool:
            held = bytearray()
            async for chunk in chunks:
                size += len(chunk)
                if size > limit:
                    raise _Overflow
                held += chunk
                if len(held) >= _SPOOL_BYTES:
                    await asyncio.to_thread(spool.write, bytes(held))
                    held.clear()
            await asyncio.to_thread(spool.write, bytes(held))
        await asyncio.to_thread(
            storage.write_file, key, path, content_type="application/octet-stream"
        )
    finally:
        await asyncio.to_thread(path.unlink, missing_ok=True)
    return size


async def _too_large(guild_id: int, part_id: str, token_hash: str) -> NoReturn:
    """Close the part as ``too_large`` and refuse the upload."""
    async with _routed(guild_id) as session:
        await _move(
            session, part_id, _closed(PluginPartState.too_large), token_hash=token_hash
        )
        await session.commit()
    raise PartRefused(PluginPartMessages.TOO_LARGE, 413)


async def download(
    guild_id: int, part_id: str, authorization: str | None
) -> ReadableBlob:
    """A restored part's bytes."""
    part, _ = await _admit(guild_id, part_id, authorization, PartDirection.restore)
    return await _blob(guild_id, part.file_ref)


async def id_map(
    guild_id: int, part_id: str, authorization: str | None
) -> ReadableBlob:
    """A restore's map of old ids to new, as JSON."""
    part, _ = await _admit(guild_id, part_id, authorization, PartDirection.restore)
    return await _blob(guild_id, part.id_map_ref)


async def _blob(guild_id: int, key: str | None) -> ReadableBlob:
    blob = (
        None
        if key is None
        else await asyncio.to_thread(get_guild_storage(guild_id).open_readable, key)
    )
    if blob is None:
        raise PartRefused(PluginPartMessages.NOT_FOUND)
    return blob


async def report(
    guild_id: int, part_id: str, authorization: str | None, body: bytes
) -> None:
    """How writing a restored part ended: ``{"status": "done" | "failed",
    "detail": "<at most 500 characters>"}``. Taken once, while the part is
    waiting for it."""
    _, token_hash = await _admit(
        guild_id, part_id, authorization, PartDirection.restore
    )
    try:
        reported = json.loads(body)
    except ValueError:
        reported = None
    status = reported.get("status") if isinstance(reported, dict) else None
    detail = reported.get("detail") if isinstance(reported, dict) else None
    if status not in (PluginPartState.done, PluginPartState.failed) or not (
        detail is None or (isinstance(detail, str) and len(detail) <= DETAIL_MAX_LENGTH)
    ):
        raise PartRefused(PluginPartMessages.INVALID_REPORT, 422)
    async with _routed(guild_id) as session:
        moved = await _move(
            session,
            part_id,
            {"state": status, "detail": detail},
            token_hash=token_hash,
        )
        await session.commit()
    if not moved:
        raise PartRefused(PluginPartMessages.ALREADY_REPORTED, 409)


async def _drop_files(guild_id: int, parts: Iterable[Part]) -> None:
    """Delete what parts held in storage."""
    keys = [k for p in parts for k in (p.file_ref, p.id_map_ref) if k is not None]
    if not keys:
        return
    storage = get_guild_storage(guild_id)
    for key in keys:
        try:
            await asyncio.to_thread(storage.delete, key)
        except Exception:
            logger.exception(
                "plug-in parts: could not delete %s in guild %s", key, guild_id
            )
