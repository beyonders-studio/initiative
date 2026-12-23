"""A file's versions follow the file

In ``guild_template`` and every ``guild_<id>``, ``uploads.file_id``: the
uploaded file a stored file is a version or thumbnail of, read only by
whoever reads that file. A file purged while something else still shows the
stored file leaves it to its initiative.

Every version's stored file and thumbnail already there is kept for its file.
A stored file two files' versions name stays with the older file.

Revision ID: 20261218_0670
Revises: 20261217_0669
Create Date: 2026-12-18
"""

from alembic import op

from app.db.guild_migrations import apply_to_all_guild_schemas

revision = "20261218_0670"
down_revision = "20261217_0669"
branch_labels = None
depends_on = None

#: Each version's stored file and thumbnail, kept for its file. The policies
#: of both tables bind this revision's own role, and none admits it: the read
#: of one is held to them as much as the write of the other.
KEEP_FOR_FILES = (
    "ALTER TABLE uploads NO FORCE ROW LEVEL SECURITY",
    "ALTER TABLE file_versions NO FORCE ROW LEVEL SECURITY",
    """
UPDATE uploads SET file_id = kept.file_id
FROM (
  SELECT DISTINCT ON (stored_name) split_part(url, '/', -1) AS stored_name, file_id
  FROM file_versions
  CROSS JOIN LATERAL (VALUES (file_url), (thumbnail_url)) AS named (url)
  WHERE url IS NOT NULL
  ORDER BY stored_name, file_id
) AS kept
WHERE uploads.filename = kept.stored_name
""",
    "ALTER TABLE file_versions FORCE ROW LEVEL SECURITY",
    "ALTER TABLE uploads FORCE ROW LEVEL SECURITY",
)


def upgrade() -> None:
    apply_to_all_guild_schemas(
        op.get_bind(),
        "ALTER TABLE uploads ADD COLUMN file_id integer"
        " REFERENCES files(id) ON DELETE SET NULL",
        "CREATE INDEX ix_uploads_file_id ON uploads (file_id)",
        *KEEP_FOR_FILES,
    )


def downgrade() -> None:
    # The rendered policies read the column; the next boot renders them again
    # from the registry as it then stands.
    apply_to_all_guild_schemas(
        op.get_bind(),
        *(
            f"DROP POLICY IF EXISTS initiative_member_{command} ON uploads"
            for command in ("select", "insert", "update", "delete")
        ),
        "ALTER TABLE uploads DROP COLUMN file_id",
    )
