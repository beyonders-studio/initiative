"""Migration 20261218_0670 keeps each version's stored file and thumbnail
already there for its file. Run as the provisioning login, which owns the
tables as deployed and is held to their row security until the migration
lifts it."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.testing import (
    create_file,
    create_guild,
    create_initiative,
    create_upload,
    create_user,
)
from app.testing.later_revisions import load_revision


async def test_versions_already_stored_are_kept_for_their_file(
    session: AsyncSession,
) -> None:
    owner = await create_user(session)
    guild = await create_guild(session, creator=owner)
    initiative = await create_initiative(session, guild, owner)
    for name in ("dawn.png", "thumbnail-dawn.webp", "in-a-page.png"):
        await create_upload(
            session,
            guild,
            owner,
            filename=name,
            initiative_id=initiative.id,
            claimed_at=datetime.now(UTC),
        )
    file = await create_file(
        session,
        initiative,
        owner,
        file_url=f"/uploads/{guild.id}/dawn.png",
        thumbnail_url=f"/uploads/{guild.id}/thumbnail-dawn.webp",
        file_content_type="image/png",
    )
    from conftest import TEST_DB_NAME

    schema = f"guild_{guild.id}"
    login = make_url(settings.DATABASE_URL).set(database=TEST_DB_NAME)
    migrator = login.username
    setup = await session.connection()
    # As before the revision, with the tables the migration login's.
    await setup.execute(text(f"UPDATE {schema}.uploads SET file_id = NULL"))
    for table in ("uploads", "file_versions"):
        await setup.execute(text(f'ALTER TABLE {schema}.{table} OWNER TO "{migrator}"'))
    await session.commit()

    engine = create_async_engine(login, poolclass=NullPool)
    try:
        async with engine.begin() as migrating:
            await migrating.execute(text(f"SET LOCAL search_path TO {schema}, public"))
            # The policies hold the login to nothing until they are lifted.
            assert (
                await migrating.scalar(text("SELECT count(*) FROM file_versions")) == 0
            )
            for statement in load_revision(
                "20261218_0670_a_files_versions_follow_the_file"
            ).KEEP_FOR_FILES:
                await migrating.execute(text(statement))
    finally:
        await engine.dispose()

    kept = await (await session.connection()).execute(
        text(f"SELECT filename, file_id FROM {schema}.uploads")
    )
    assert dict(kept.all()) == {
        "dawn.png": file.id,
        "thumbnail-dawn.webp": file.id,
        "in-a-page.png": None,
    }
