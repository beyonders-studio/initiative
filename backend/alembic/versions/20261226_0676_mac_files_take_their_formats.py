"""Mac files take their formats

Pages, Numbers and Keynote files are zips inside, and were kept as ``zip``.
In ``guild_template`` and every ``guild_<id>``, a version stored as a zip and
named as one of them takes the format's media type, and a file whose current
version is one takes it as its type, as an upload of it does now. Nothing
about the bytes changes.

The downgrade makes them zips again.

Revision ID: 20261226_0676
Revises: 20261226_0675
Create Date: 2026-12-26
"""

from alembic import op

from app.db.guild_migrations import run_for_each_guild_schema

revision = "20261226_0676"
down_revision = "20261226_0675"
branch_labels = None
depends_on = None

_MEDIA = {
    "pages": "application/vnd.apple.pages",
    "numbers": "application/vnd.apple.numbers",
    "key": "application/vnd.apple.keynote",
}


def _write(table: str, *statements: str) -> None:
    """Run ``statements`` on ``table``, whose policies bind this revision's own
    role, with its user triggers held: nobody edited these files."""
    op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} DISABLE TRIGGER USER")
    for statement in statements:
        op.execute(statement)
    op.execute(f"ALTER TABLE {table} ENABLE TRIGGER USER")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def _upgrade_schema() -> None:
    _write(
        "file_versions",
        *(
            f"UPDATE file_versions SET file_content_type = '{media}' "
            "WHERE file_content_type = 'application/zip' "
            f"AND lower(original_filename) LIKE '%.{extension}'"
            for extension, media in _MEDIA.items()
        ),
    )
    _write(
        "files",
        *(
            f"UPDATE files f SET file_type = '{file_type}' FROM file_versions v "
            "WHERE v.id = f.current_version_id "
            f"AND v.file_content_type = '{media}'"
            for file_type, media in _MEDIA.items()
        ),
    )


def _downgrade_schema() -> None:
    types = ", ".join(f"'{file_type}'" for file_type in _MEDIA)
    media = ", ".join(f"'{media}'" for media in _MEDIA.values())
    _write("files", f"UPDATE files SET file_type = 'zip' WHERE file_type IN ({types})")
    _write(
        "file_versions",
        "UPDATE file_versions SET file_content_type = 'application/zip' "
        f"WHERE file_content_type IN ({media})",
    )


def upgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _upgrade_schema)


def downgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _downgrade_schema)
