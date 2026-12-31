"""What the exporter remembers, on storage only it can reach.

The app's own logins can rewrite any date in the database, so since when
somebody has been a superadmin, and since when an address has been theirs, is
what the exporter saw for itself. The first time it runs it takes what it finds
as having always been so. Beside that, the files it holds: a link is kept only
as a digest.
"""

from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

#: How long a superadmin, and their address, must have been seen before an
#: export is made for them. Also how long one who is gone is still told.
SETTLED_AFTER = timedelta(hours=72)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS seats (
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    address TEXT NOT NULL,
    address_sealed TEXT NOT NULL,
    locale TEXT NOT NULL,
    since REAL NOT NULL,
    gone_at REAL,
    PRIMARY KEY (guild_id, user_id, address)
);
CREATE TABLE IF NOT EXISTS files (
    export_id TEXT PRIMARY KEY,
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    token TEXT NOT NULL,
    format TEXT NOT NULL,
    expires_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS started (at REAL NOT NULL);
"""


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


@dataclass(frozen=True)
class Seat:
    """A superadmin of a community and the address they are mailed at."""

    guild_id: int
    user_id: int
    address: str
    address_sealed: str
    locale: str


@dataclass(frozen=True)
class StoredFile:
    export_id: str
    guild_id: int
    user_id: int
    token: str
    format: str
    expires_at: datetime


def _stored(rows: Iterable[tuple]) -> Iterator[StoredFile]:
    for row in rows:
        yield StoredFile(*row[:5], expires_at=datetime.fromtimestamp(row[5], UTC))


class Record:
    def __init__(self, directory: Path) -> None:
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._db = sqlite3.connect(directory / "exporter.db", isolation_level=None)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(_SCHEMA)

    def close(self) -> None:
        self._db.close()

    def see(self, seats: Iterable[Seat], *, now: datetime) -> None:
        """Take note of who holds a seat now. One who no longer does starts
        again if they come back."""
        at = now.timestamp()
        current = {(s.guild_id, s.user_id, digest(s.address)): s for s in seats}
        self._db.execute("BEGIN IMMEDIATE")
        try:
            first = self._db.execute("SELECT 1 FROM started").fetchone() is None
            if first:
                self._db.execute("INSERT INTO started VALUES (?)", (at,))
            known = {
                (guild_id, user_id, address): gone_at
                for guild_id, user_id, address, gone_at in self._db.execute(
                    "SELECT guild_id, user_id, address, gone_at FROM seats"
                )
            }
            for key, seat in current.items():
                if key in known and known[key] is None:
                    # Sealed again when the server's secret key changes.
                    self._db.execute(
                        "UPDATE seats SET address_sealed = ?, locale = ?"
                        " WHERE guild_id = ? AND user_id = ? AND address = ?",
                        (seat.address_sealed, seat.locale, *key),
                    )
                    continue
                self._db.execute(
                    "INSERT OR REPLACE INTO seats VALUES (?, ?, ?, ?, ?, ?, NULL)",
                    (*key, seat.address_sealed, seat.locale, 0.0 if first else at),
                )
            self._db.executemany(
                "UPDATE seats SET gone_at = ?"
                " WHERE guild_id = ? AND user_id = ? AND address = ?",
                [
                    (at, *key)
                    for key, gone_at in known.items()
                    if key not in current and gone_at is None
                ],
            )
            self._db.execute(
                "DELETE FROM seats WHERE gone_at < ?",
                (at - SETTLED_AFTER.total_seconds(),),
            )
            self._db.execute("COMMIT")
        except BaseException:
            self._db.execute("ROLLBACK")
            raise

    def settled(
        self, guild_id: int, user_id: int, address: str, *, now: datetime
    ) -> bool:
        """Whether this person has held the seat, at this address, long enough."""
        row = self._db.execute(
            "SELECT since FROM seats WHERE guild_id = ? AND user_id = ?"
            " AND address = ? AND gone_at IS NULL",
            (guild_id, user_id, digest(address)),
        ).fetchone()
        return (
            row is not None
            and row[0] <= now.timestamp() - SETTLED_AFTER.total_seconds()
        )

    def told_of(self, guild_id: int, *, besides: int) -> list[tuple[str, str]]:
        """The sealed address and language of everybody to tell that an export
        was made: each superadmin but the one who asked, and any who stopped
        being one in the last three days."""
        return self._db.execute(
            "SELECT address_sealed, locale FROM seats"
            " WHERE guild_id = ? AND user_id <> ?",
            (guild_id, besides),
        ).fetchall()

    def keep(self, file: StoredFile) -> None:
        self._db.execute(
            "INSERT OR REPLACE INTO files VALUES (?, ?, ?, ?, ?, ?)",
            (
                file.export_id,
                file.guild_id,
                file.user_id,
                file.token,
                file.format,
                file.expires_at.timestamp(),
            ),
        )

    def file(self, export_id: str) -> StoredFile | None:
        return next(
            _stored(
                self._db.execute(
                    "SELECT export_id, guild_id, user_id, token, format, expires_at"
                    " FROM files WHERE export_id = ?",
                    (export_id,),
                )
            ),
            None,
        )

    def past(self, now: datetime) -> list[StoredFile]:
        return list(
            _stored(
                self._db.execute(
                    "SELECT export_id, guild_id, user_id, token, format, expires_at"
                    " FROM files WHERE expires_at <= ?",
                    (now.timestamp(),),
                )
            )
        )

    def forget(self, export_id: str) -> None:
        self._db.execute("DELETE FROM files WHERE export_id = ?", (export_id,))
