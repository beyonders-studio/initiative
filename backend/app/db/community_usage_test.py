"""What a community stores, kept on its administration row by its own tables'
trigger, counted as the community's storage cap counts it."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

from sqlalchemy import text

from app.models.tenant._mixins import ActorKind
from app.models.tenant.pending_upload import PendingUpload
from app.services.resumable import STORED_PURPOSES
from app.services.tenant.attachments import THUMBNAIL_PREFIX, get_guild_storage_usage
from app.testing import create_guild, create_upload, create_user


async def test_the_count_follows_every_upload_and_every_file_arriving(session):
    """Uploads count but the app's thumbnails, files arriving count while they
    arrive to be kept, and each change, size or removal moves the count. The
    trigger tells the two apart as the app does, by the prefix and purposes
    its migration spells."""
    seat = await create_user(session)
    guild = await create_guild(session, creator=seat)
    upload = await create_upload(session, guild, seat, size_bytes=900)
    await create_upload(
        session, guild, seat, filename=f"{THUMBNAIL_PREFIX}a.png", size_bytes=50
    )
    for purpose, length in (("file", 300), ("backup", 4000)):
        session.add(
            PendingUpload(
                id=purpose,
                purpose=purpose,
                filename="f",
                length=length,
                staging_key=purpose,
                expires_at=datetime.now(UTC) + timedelta(days=1),
                created_by=seat.id,
                created_by_kind=ActorKind.member,
            )
        )
    await session.commit()
    assert await get_guild_storage_usage(guild.id) == 1200

    upload.size_bytes = 1000
    session.add(upload)
    await session.commit()
    assert await get_guild_storage_usage(guild.id) == 1300

    await session.delete(upload)
    await session.exec(text(f"DELETE FROM guild_{guild.id}.pending_uploads"))
    await session.commit()
    assert await get_guild_storage_usage(guild.id) == 0

    definition = (
        await session.exec(
            text(
                "SELECT pg_get_functiondef('public.fn_community_usage()'::regprocedure)"
            )
        )
    ).one()[0]
    spelled = re.findall(r"purpose IN \(([^)]*)\)", definition)
    assert spelled
    for purposes in spelled:
        assert {p.strip(" '") for p in purposes.split(",")} == STORED_PURPOSES
    assert f"NOT LIKE '{THUMBNAIL_PREFIX}%'" in definition
