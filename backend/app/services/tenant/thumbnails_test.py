"""The ``thumbnails`` sweep's visit, drawing through the real image worker."""

from __future__ import annotations

import io
from datetime import UTC, datetime

import pytest
from PIL import Image
from sqlalchemy import func
from sqlalchemy.orm import undefer
from sqlmodel import select

from app.core.config import settings
from app.models.tenant.event_outbox import EventOutbox
from app.models.tenant.file import File, FileVersion
from app.models.tenant.upload import Upload
from app.services.storage import get_guild_storage
from app.services.tenant import attachments, thumbnails
from app.testing import (
    create_file,
    create_guild,
    create_initiative,
    create_user,
    route_session_to_guild,
)


def _png(size: tuple[int, int]) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, (30, 90, 160)).save(out, format="PNG")
    return out.getvalue()


@pytest.fixture
def stored(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "UPLOADS_DIR", str(tmp_path))
    yield
    thumbnails.shutdown()


async def _pictures(session, *pictures: bytes):
    """A community holding these uploaded pictures, stored and pending."""
    user = await create_user(session)
    guild = await create_guild(session, creator=user)
    initiative = await create_initiative(session, guild, user)
    files = []
    for data in pictures:
        key = attachments.new_upload_filename(".png")
        get_guild_storage(guild.id).write(key, data, content_type="image/png")
        files.append(
            await create_file(
                session,
                initiative,
                user,
                file_url=f"/uploads/{guild.id}/{key}",
                file_content_type="image/png",
            )
        )
    await route_session_to_guild(session, guild.id)
    return guild, files


async def _version(session, file) -> FileVersion:
    return (
        await session.exec(
            select(FileVersion)
            .where(FileVersion.file_id == file.id)
            .execution_options(populate_existing=True)
        )
    ).one()


async def _changes(session) -> int:
    return (await session.exec(select(func.count()).select_from(EventOutbox))).one()


async def test_each_pending_picture_is_drawn_once_and_counts_toward_no_limit(
    session, stored
):
    """A large picture gets a thumbnail, an archived one too (a thumbnail of
    what is already there is not a write), a small one is its own thumbnail, one
    that cannot be drawn fails, and a purged file takes its thumbnail."""
    large = _png((1600, 1200))
    guild, (file, archived, small, broken) = await _pictures(
        session, large, large, _png((200, 120)), b"\x89PNG\r\n\x1a\n" + b"broken" * 20
    )
    row = (await session.exec(select(File).where(File.id == archived.id))).one()
    row.archived_at = datetime.now(UTC)
    session.add(row)
    await session.commit()
    await route_session_to_guild(session, guild.id)
    assert (await _version(session, file)).thumbnail_state == "pending"
    assert await session.scalar(thumbnails.next_due(None)) is not None
    usage = await attachments.get_guild_storage_usage(guild.id)
    changes = await _changes(session)

    await thumbnails.draw_pending(session, guild.id)

    version = await _version(session, file)
    assert version.thumbnail_state == "ready"
    assert (version.width, version.height) == (1600, 1200)
    name = version.thumbnail_url.rsplit("/", 1)[-1]
    assert name.startswith(attachments.THUMBNAIL_PREFIX)
    upload = (await session.exec(select(Upload).where(Upload.filename == name))).one()
    assert upload.content_type == "image/webp"
    assert (upload.initiative_id, upload.file_id) == (file.initiative_id, file.id)
    with Image.open(get_guild_storage(guild.id).open_readable(name).path) as drawn:
        assert max(drawn.size) == thumbnails.EDGE
    # Stored, but counted toward no limit, and news to nobody.
    assert await attachments.get_guild_storage_usage(guild.id) == usage
    assert await _changes(session) == changes
    assert await session.scalar(thumbnails.next_due(None)) is None

    assert (await _version(session, archived)).thumbnail_state == "ready"

    own = await _version(session, small)
    assert (own.thumbnail_state, own.thumbnail_url) == ("ready", own.file_url)
    assert (own.width, own.height) == (200, 120)

    failed = await _version(session, broken)
    assert (failed.thumbnail_state, failed.thumbnail_url) == ("failed", None)

    thumbnail = attachments.upload_names([version.thumbnail_url])
    doomed = (
        await session.exec(
            select(File).where(File.id == file.id).options(undefer(File.content))
        )
    ).one()
    released = await attachments.purge_file_uploads(session, [doomed])
    assert thumbnail <= released
