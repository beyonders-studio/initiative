"""The daily dump: written whole and owner-only, the newest kept, and a run of
failures told to the platform's owners once."""

import gzip
import stat
from datetime import timedelta

from sqlmodel import select

from app.core.clock import utcnow
from app.core.config import settings
from app.models.platform.notification import Notification, NotificationType
from app.models.platform.user import UserRole
from app.services.platform import database_backups, notice_outbox
from app.testing import create_user


def test_the_child_gets_the_backup_login_and_nothing_else(monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "not-for-the-child")
    env = database_backups._libpq_env(
        "postgresql+asyncpg://app_backup:p%40ss@db.internal:5433/initiative?ssl=require"
    )
    assert env.pop("PATH")
    assert env == {
        "PGAPPNAME": "initiative-backup",
        "PGUSER": "app_backup",
        "PGPASSWORD": "p@ss",
        "PGHOST": "db.internal",
        "PGPORT": "5433",
        "PGSSLMODE": "require",
    }


async def test_a_run_of_failures_is_told_once(session, tmp_path, monkeypatch):
    owner = await create_user(session, role=UserRole.owner)
    await session.commit()
    folder = tmp_path / "backups"
    tools = tmp_path / "bin"
    tools.mkdir()
    pg_dumpall = tools / "pg_dumpall"
    monkeypatch.setenv("PATH", f"{tools}:/usr/bin:/bin")
    monkeypatch.setattr(settings, "BACKUPS_DIR", str(folder))
    monkeypatch.setattr(settings, "DATABASE_BACKUPS_KEPT", 2)
    monkeypatch.setattr(
        settings,
        "DATABASE_URL_BACKUP",
        "postgresql+asyncpg://app_backup:pw@localhost:5432/initiative",
    )
    day = [utcnow()]
    monkeypatch.setattr(database_backups, "utcnow", lambda: day[0])

    def answers(script: str) -> None:
        pg_dumpall.write_text(f"#!/bin/sh\n{script}\n")
        pg_dumpall.chmod(0o755)

    async def a_day_passes() -> list[dict]:
        day[0] += timedelta(days=1)
        await database_backups.run_database_backup()
        await notice_outbox.process_notice_outbox()
        told = await session.exec(
            select(Notification.data)
            .where(
                Notification.user_id == owner.id,
                Notification.type == NotificationType.database_backup_failed,
            )
            .order_by(Notification.id)
        )
        return list(told.all())

    # No folder: told once, however many passes find it missing.
    await a_day_passes()
    [missing] = await a_day_passes()
    assert missing == {"reason": "no_folder", "folder": str(folder)}

    # Failing with no dump since: still the same run.
    folder.mkdir()
    answers("echo 'connection refused' >&2; exit 1")
    assert len(await a_day_passes()) == 1
    assert list(folder.iterdir()) == [folder / database_backups.MARKER]

    answers('echo "-- dumped as $PGUSER"')
    for _ in range(3):
        await a_day_passes()
    dumps = database_backups._dumps(folder)
    assert len(dumps) == 2
    assert stat.S_IMODE(dumps[-1].stat().st_mode) == 0o600
    assert gzip.decompress(dumps[-1].read_bytes()) == b"-- dumped as app_backup\n"

    # A failure after a success starts a new run.
    answers("echo 'connection refused' >&2; exit 1")
    told = await a_day_passes()
    assert told[1:] == [{"reason": "failed", "error": "connection refused"}]
    assert len(await a_day_passes()) == 2
