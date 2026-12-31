"""What a saved email or web page shows, read in a worker process
(:mod:`app.services.message_worker`)."""

from __future__ import annotations

import atexit
import functools
import tempfile
from pathlib import Path
from typing import Any

from fastapi import HTTPException, status

from app.core.file_types import FileType
from app.core.messages import FileMessages
from app.models.tenant.file import FileVersion
from app.schemas.tenant.file import FilePreviewRead
from app.services.import_engine.engine import read_payload
from app.services.tenant import attachments
from app.services.worker_pool import Pool, PoolError

#: The types the worker reads.
PREVIEWED = frozenset(
    {
        FileType.eml,
        FileType.emlx,
        FileType.msg,
        FileType.mhtml,
        FileType.webarchive,
    }
)

_HANDLER = Path(__file__).parent.parent / "message_worker.py"
#: The most a page may come to, its pictures written into it.
_PAGE_BYTES = 20 * 1024 * 1024
_ADDRESS_SPACE_BYTES = 1024 * 1024 * 1024


@functools.cache
def _pool() -> Pool:
    # The app's lifespan stops it; a process that has none stops it on its way
    # out.
    atexit.register(shutdown)
    return Pool(
        handler=_HANDLER,
        arguments=[str(_PAGE_BYTES), str(_ADDRESS_SPACE_BYTES)],
        size=2,
        time_ms=10_000,
        idle_seconds=300,
    )


def shutdown() -> None:
    """Stop the pool's workers; the next preview starts a new pool."""
    if _pool.cache_info().currsize:
        _pool().shutdown()
        _pool.cache_clear()


def _refuse(code: int, detail: str) -> HTTPException:
    return HTTPException(status_code=code, detail=detail)


def read(
    guild_id: int, user_id: int | None, file_type: FileType, version: FileVersion
) -> FilePreviewRead:
    """What ``version`` shows. Refused where it can't be read, or is larger
    than is read at once. Blocks: call it from a thread."""
    too_large = _refuse(status.HTTP_413_CONTENT_TOO_LARGE, FileMessages.FILE_TOO_LARGE)
    if (version.file_size or 0) > attachments.MAX_FILE_SIZE:
        raise too_large
    (key,) = attachments.upload_names([version.file_url])
    data = read_payload(guild_id, key)
    if data is None:
        raise _refuse(status.HTTP_400_BAD_REQUEST, FileMessages.INVALID_FILE)
    with tempfile.NamedTemporaryFile() as copy:
        copy.write(data)
        copy.flush()
        try:
            shown: dict[str, Any] = _pool().ask(
                {"path": copy.name, "type": file_type.value},
                frozenset({(guild_id, user_id)}),
            )
        except PoolError as exc:
            raise too_large from exc
    if shown.get("too_large"):
        raise too_large
    if "html" not in shown:
        raise _refuse(status.HTTP_400_BAD_REQUEST, FileMessages.INVALID_FILE)
    return FilePreviewRead(**shown)
