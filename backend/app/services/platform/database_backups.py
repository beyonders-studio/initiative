"""The daily database dump.

Once a day ``pg_dumpall`` runs as the backup login, gzipped into BACKUPS_DIR,
where the newest DATABASE_BACKUPS_KEPT are kept. What is left to the operator
is copying that folder off the machine.

A dump that fails, or a folder that is not there, is told to the platform's
owners once, and not again until a dump has succeeded since.
"""

from __future__ import annotations

import asyncio
import gzip
import logging
import os
import shutil
import subprocess
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

from sqlalchemy import make_url
from sqlmodel import select

from app.core.capabilities import Capability, roles_with_capability
from app.core.clock import utcnow
from app.core.config import settings
from app.db import session as db_session
from app.db.advisory_locks import LockNamespace, advisory_lock, advisory_unlock
from app.models.platform.notification import Notification, NotificationType
from app.models.platform.user import User, UserStatus
from app.services.platform import notice_outbox

logger = logging.getLogger(__name__)

PREFIX = "initiative-"
SUFFIX = ".sql.gz"
#: Touched as each attempt starts, so an attempt that failed waits a day too.
MARKER = ".last-attempt"
#: A little under a day, so the hourly pass that finds a dump due does not
#: drift an hour later each day.
DUE_AFTER = timedelta(hours=23, minutes=30)
#: The longest a pass may run before the loop counts as wedged.
BUSY_SECONDS = 6 * 3600
#: How much of Postgres's error a notice carries: its last lines say why.
_ERROR_CHARS = 1000
#: libpq's own ``sslmode`` values, which asyncpg's ``ssl`` shares.
_SSL_MODES = frozenset(
    {"disable", "allow", "prefer", "require", "verify-ca", "verify-full"}
)


class DumpFailed(Exception):
    """``pg_dumpall`` stopped; the message is what it said."""


def _libpq_env(url: str) -> dict[str, str]:
    """The backup login's URL as the environment ``pg_dumpall`` reads, and
    nothing of the app's own: the child sees no other secret."""
    login = make_url(url)
    query = {key: str(value) for key, value in login.query.items()}
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "PGAPPNAME": "initiative-backup",
        "PGUSER": login.username or "",
        "PGPASSWORD": login.password or "",
        "PGHOST": login.host or query.get("host", ""),
        "PGPORT": str(login.port or query.get("port", "")),
    }
    mode = query.get("sslmode") or query.get("ssl")
    if mode in _SSL_MODES:
        env["PGSSLMODE"] = mode
    return {key: value for key, value in env.items() if value}


def _dump(folder: Path, url: str, now: datetime) -> Path:
    """Write one dump through gzip to a hidden name, readable by its owner
    only, and give it its real name once ``pg_dumpall`` has finished."""
    final = folder / f"{PREFIX}{now:%Y-%m-%dT%H%M%SZ}{SUFFIX}"
    partial = folder / f".{final.name}.partial"
    descriptor = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with (
            tempfile.TemporaryFile() as errors,
            os.fdopen(descriptor, "wb") as raw,
            gzip.GzipFile(fileobj=raw, mode="wb", compresslevel=6) as out,
            subprocess.Popen(
                [
                    "pg_dumpall",
                    # Rather than wait behind a migration holding a table.
                    "--lock-wait-timeout=600s",
                    f"--database={make_url(url).database}",
                ],
                stdout=subprocess.PIPE,
                stderr=errors,
                env=_libpq_env(url),
            ) as process,
        ):
            assert process.stdout is not None
            shutil.copyfileobj(process.stdout, out)
            if process.wait():
                errors.seek(0)
                said = errors.read().decode(errors="replace").strip()
                raise DumpFailed(said[-_ERROR_CHARS:] or f"exit {process.returncode}")
        partial.rename(final)
    finally:
        partial.unlink(missing_ok=True)
    return final


def _mtime(path: Path) -> datetime:
    return datetime.fromtimestamp(path.stat().st_mtime, UTC)


def _dumps(folder: Path) -> list[Path]:
    """The finished dumps, oldest first: the names sort as the times do."""
    return sorted(folder.glob(f"{PREFIX}*{SUFFIX}"))


def _prune(folder: Path, kept: int) -> None:
    for old in _dumps(folder)[:-kept]:
        old.unlink(missing_ok=True)


async def _tell_owners(data: dict[str, str], since: datetime | None) -> None:
    """One bell line to each platform owner, unless one already went out
    after the newest dump: a run of failures is told once."""
    async with db_session.SystemSessionLocal() as session:
        owners = (
            await session.exec(
                select(User.id).where(
                    User.role.in_(roles_with_capability(Capability.CONFIG_MANAGE)),
                    User.status == UserStatus.active,
                )
            )
        ).all()
        told = select(Notification.id).where(
            Notification.user_id.in_(owners),
            Notification.type == NotificationType.database_backup_failed,
        )
        if since is not None:
            told = told.where(Notification.created_at > since)
        if not owners or (await session.exec(told.limit(1))).first() is not None:
            return
        await notice_outbox.enqueue(
            session,
            [
                notice_outbox.row(
                    cast(int, owner),
                    None,
                    NotificationType.database_backup_failed,
                    data,
                )
                for owner in owners
            ],
        )
        await session.commit()


async def run_database_backup() -> None:
    """One pass: take the day's dump if it is due. Copies of the app sharing
    a database take turns, so they dump once between them."""
    url = settings.DATABASE_URL_BACKUP
    folder = Path(settings.BACKUPS_DIR).resolve()
    async with db_session.system_engine.connect() as conn:
        if not await advisory_lock(
            conn, LockNamespace.DATABASE_BACKUP, wait=False, xact=False
        ):
            return
        try:
            await conn.rollback()
            if not folder.is_dir():
                await _tell_owners({"reason": "no_folder", "folder": str(folder)}, None)
                return
            marker = folder / MARKER
            now = utcnow()
            if marker.exists() and now - _mtime(marker) < DUE_AFTER:
                return
            try:
                marker.touch()
                # Under the lock no dump is being written, so these were cut short.
                for stale in folder.glob(f".{PREFIX}*.partial"):
                    stale.unlink()
                written = await asyncio.to_thread(_dump, folder, url, now)
            except (DumpFailed, OSError) as exc:
                logger.warning("database backup failed: %s", exc)
                dumps = _dumps(folder)
                await _tell_owners(
                    {"reason": "failed", "error": str(exc)},
                    _mtime(dumps[-1]) if dumps else None,
                )
                return
            _prune(folder, settings.DATABASE_BACKUPS_KEPT)
            logger.info("database backup written: %s", written.name)
        finally:
            await advisory_unlock(conn, LockNamespace.DATABASE_BACKUP)
