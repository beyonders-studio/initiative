"""The daily dump: written whole and owner-only, the newest kept, and a run of
failures told to the platform's owners once."""

import gzip
import shutil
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
        for client in ("pg_dumpall", "pg_dump"):
            (tools / client).write_text(f"#!/bin/sh\n{script}\n")
            (tools / client).chmod(0o755)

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

    # A run of failures is told once, whatever fails.
    folder.mkdir()
    answers("echo 'connection refused' >&2; exit 1")
    await a_day_passes()
    assert await a_day_passes() == [{"reason": "failed", "error": "connection refused"}]
    assert list(folder.iterdir()) == [folder / database_backups.MARKER]
    shutil.rmtree(folder)
    assert len(await a_day_passes()) == 1

    # A dump that works takes the notice back. It holds the roles, without
    # their passwords, and then the app's own database.
    folder.mkdir()
    answers('echo "-- $(basename "$0") as $PGUSER $*"')
    for _ in range(3):
        assert await a_day_passes() == []
    dumps = database_backups._dumps(folder)
    assert len(dumps) == 2
    assert stat.S_IMODE(dumps[-1].stat().st_mode) == 0o600
    assert gzip.decompress(dumps[-1].read_bytes()).decode() == (
        "-- pg_dumpall as app_backup --roles-only --no-role-passwords"
        " --database=initiative\n"
        "-- pg_dump as app_backup --create --lock-wait-timeout=600s"
        " --dbname=initiative\n"
    )

    # So a mount lost after that is told again.
    shutil.rmtree(folder)
    assert await a_day_passes() == [{"reason": "no_folder", "folder": str(folder)}]
