"""Thumbnails of uploaded pictures, drawn by the ``thumbnails`` sweep.

A new version of a picture the app draws smaller (a type with a
``picture_format``) is stored at once and marked ``pending``
(``file_versions._new_version``). The sweep, armed by that write, takes
pending versions one at a time and asks an image worker
(:mod:`app.services.image_worker`) for a thumbnail: decoding happens in that
process, never in the server's. The thumbnail is stored as an upload of its
own, under :data:`attachments.THUMBNAIL_PREFIX`, which no storage limit counts
and no backup carries. A picture already small enough is its own thumbnail,
and bytes the worker cannot draw leave the version ``failed``. A version
drawn either way keeps the picture's size, turned upright, which a wall lays
it out by.

A thumbnail goes with its version, as its file does: it is one of the columns
an upload is shown from, and it is read by whoever reads the file.

A picture uploaded into a page asks the same worker, as it is uploaded, for
the copies it is kept with (:func:`keep_copies`): one turned upright, for
exports, where its camera only recorded which way is up, and one no longer
than :data:`DISPLAY_EDGE`, for pages. Both are stored beside it under the
names ``attachments.picture_copies`` derives, and go wherever it goes.
"""

from __future__ import annotations

import asyncio
import atexit
import base64
import logging
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from sqlalchemy import exists, func
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.file_types import spec_of, type_of_media
from app.core.image_headers import MAX_IMAGE_PIXELS
from app.models.tenant._mixins import ActorKind
from app.models.tenant.file import File, FileVersion
from app.services.storage import get_guild_storage
from app.services.tenant import attachments, file_versions
from app.services.worker_pool import Pool, PoolError

logger = logging.getLogger(__name__)

#: The longest side of a thumbnail: a card's width at 2x.
EDGE = 640
#: The longest side of the copy a page draws of a larger uploaded picture: a
#: page's width on a large screen, at 2x.
DISPLAY_EDGE = 2048
#: How long one picture may take.
TIME_MS = 20_000
#: How long a visit keeps drawing before it leaves the rest to the next one.
VISIT_SECONDS = 30

_HANDLER = Path(__file__).parent.parent / "image_worker.py"
_IDLE_SECONDS = 300
_ADDRESS_SPACE_BYTES = 1536 * 1024 * 1024

_pool: Pool | None = None
_pool_lock = threading.Lock()


def _the_pool() -> Pool:
    global _pool
    with _pool_lock:
        if _pool is None:
            # The app's lifespan stops it; a process that has none stops it
            # on its way out.
            atexit.register(shutdown)
            _pool = Pool(
                handler=_HANDLER,
                arguments=[str(EDGE), str(MAX_IMAGE_PIXELS), str(_ADDRESS_SPACE_BYTES)],
                size=1,
                time_ms=TIME_MS,
                idle_seconds=_IDLE_SECONDS,
            )
        return _pool


def shutdown() -> None:
    """Stop the pool's worker; the next thumbnail starts a new pool."""
    global _pool
    with _pool_lock:
        pool, _pool = _pool, None
    if pool is not None:
        pool.shutdown()


def _draw(guild_id: int, key: str, picture_format: str) -> dict[str, Any]:
    """The worker's answer for the stored picture ``key``. Blocks; the worker
    reads the picture from disk, so one kept elsewhere is copied there first,
    within the time drawing it may take."""
    blob = get_guild_storage(guild_id).open_readable(key)
    if blob is None:
        return {"error": "the picture is not stored"}
    request = {"format": picture_format}
    if blob.path is not None:
        return _the_pool().ask({**request, "path": str(blob.path)})
    deadline = time.monotonic() + TIME_MS / 1000
    with tempfile.NamedTemporaryFile() as copy:
        for chunk in blob.stream or ():
            if time.monotonic() > deadline:
                return {"error": "the picture took too long to fetch"}
            copy.write(chunk)
        copy.flush()
        return _the_pool().ask({**request, "path": copy.name})


def _ask(data: bytes, request: dict[str, Any]) -> dict[str, Any]:
    """The worker's answer about the picture ``data``, written to disk for it
    to read; ``{"error"}`` where it gave none in time. Blocks."""
    with tempfile.NamedTemporaryFile() as picture:
        picture.write(data)
        picture.flush()
        try:
            return _the_pool().ask({**request, "path": picture.name})
        except PoolError as exc:
            return {"error": str(exc)}


def for_word(data: bytes, filename: str) -> bytes:
    """The WebP ``data``, kept as ``filename``, as a picture Word can show, no larger than a page
    draws one. Raises ``ValueError`` where the worker can't draw it. Blocks."""
    reply = _ask(data, {"format": "WEBP", "word": DISPLAY_EDGE})
    if "error" in reply:
        logger.warning("picture_not_drawn_for_word %s: %s", filename, reply["error"])
        raise ValueError(reply["error"])
    return base64.b64decode(reply["word"])


async def keep_copies(
    session: AsyncSession, guild_id: int, data: bytes, content_type: str, filename: str
) -> None:
    """Store and commit the copies of a picture kept as ``filename``, under
    the names ``attachments.picture_copies`` derives: upright where its camera
    only recorded which way is up, and no longer than :data:`DISPLAY_EDGE`
    where it is longer. Best effort, since the picture is already kept: where
    the worker cannot draw them or they cannot be stored, pages and exports
    use the picture as sent."""
    picture_format = spec_of(type_of_media(content_type)).picture_format
    if picture_format is None:
        return
    reply = await asyncio.to_thread(
        _ask, data, {"format": picture_format, "display": DISPLAY_EDGE}
    )
    if "error" in reply:
        logger.warning("picture_copies_not_drawn %s: %s", filename, reply["error"])
        return
    upright, display = attachments.picture_copies(filename)
    copies = [
        (name, base64.b64decode(reply[kind]), stored_type)
        for name, kind, stored_type in (
            (upright, "upright", content_type),
            (display, "display", "image/webp"),
        )
        if kind in reply
    ]
    urls: list[str | None] = []
    try:
        for name, copy, stored_type in copies:
            urls.append(
                await attachments.store_upload(
                    session,
                    guild_id=guild_id,
                    filename=name,
                    data=copy,
                    content_type=stored_type,
                )
            )
    except Exception:
        await session.rollback()
        # Nothing has committed, so whatever of the copies was written is nobody's.
        attachments.delete_blobs(guild_id, (name for name, _, _ in copies))
        logger.warning("picture_copies_not_kept %s", filename, exc_info=True)
        return
    try:
        await session.commit()
    except Exception as failed:
        await session.rollback()
        file_versions.discard_orphans(guild_id, urls, failed)
        logger.warning("picture_copies_not_kept %s: %r", filename, failed)


async def _keep(
    session: AsyncSession,
    guild_id: int,
    version: FileVersion,
    reply: dict[str, Any],
    initiative_id: int,
) -> None:
    """Store the worker's thumbnail as ``version``'s."""
    version.thumbnail_url = await attachments.store_upload(
        session,
        guild_id=guild_id,
        filename=attachments.new_upload_filename(
            ".webp", prefix=attachments.THUMBNAIL_PREFIX
        ),
        data=base64.b64decode(reply["thumbnail"]),
        content_type="image/webp",
        created_by=None,
        created_by_kind=ActorKind.system,
        initiative_id=initiative_id,
    )
    await attachments.keep_for_file(session, version.file_id, [version.thumbnail_url])
    version.thumbnail_state = "ready"


async def take_frame(
    session: AsyncSession,
    guild_id: int,
    version: FileVersion,
    initiative_id: int,
    data: bytes,
    picture_format: str,
) -> bool:
    """Make a frame a browser drew of a video ``version``'s thumbnail, drawn
    again by the worker whatever it is, as an upload would be. ``False`` for
    bytes the worker will not draw; the caller commits."""
    reply = await asyncio.to_thread(
        _ask, data, {"format": picture_format, "always": True}
    )
    if "thumbnail" not in reply:
        logger.info("frame_refused version=%s: %s", version.id, reply.get("error"))
        return False
    await _keep(session, guild_id, version, reply, initiative_id)
    session.add(version)
    return True


async def _draw_one(session: AsyncSession, guild_id: int) -> bool:
    """Draw the next pending thumbnail and commit it; ``False`` when none is
    pending."""
    row = (
        await session.exec(
            select(FileVersion, File.initiative_id)
            .join(File, col(File.id) == FileVersion.file_id)
            .where(FileVersion.thumbnail_state == "pending")
            .order_by(col(FileVersion.id).asc())
            .limit(1)
            .with_for_update(of=FileVersion, skip_locked=True)
        )
    ).first()
    if row is None:
        return False
    version, initiative_id = row
    picture_format = spec_of(type_of_media(version.file_content_type)).picture_format
    key = next(iter(attachments.upload_names([version.file_url])), None)
    reply: dict[str, Any]
    try:
        if picture_format is None or key is None:
            raise PoolError("not a picture the app draws")
        reply = await asyncio.to_thread(_draw, guild_id, key, picture_format)
    except Exception as exc:  # a picture that cannot be drawn fails
        reply = {"error": str(exc) or type(exc).__name__}
    if "thumbnail" in reply:
        await _keep(session, guild_id, version, reply, initiative_id)
    elif reply.get("original"):
        version.thumbnail_url = version.file_url
        version.thumbnail_state = "ready"
    else:
        logger.info("thumbnail_failed version=%s: %s", version.id, reply.get("error"))
        version.thumbnail_state = "failed"
    if version.thumbnail_state == "ready":
        version.width, version.height = reply["width"], reply["height"]
    session.add(version)
    await session.commit()
    return True


async def draw_pending(session: AsyncSession, guild_id: int) -> None:
    """The sweep's visit: draw pending thumbnails, one commit each, for up to
    :data:`VISIT_SECONDS`; the next visit takes the rest."""
    deadline = time.monotonic() + VISIT_SECONDS
    while time.monotonic() < deadline and await _draw_one(session, guild_id):
        pass


def next_due(_now: Any) -> Any:
    """Now, while a thumbnail is pending."""
    return select(func.now()).where(
        exists().where(FileVersion.thumbnail_state == "pending")
    )
