"""a collection has an order

Each file in a collection has a place in it, which whoever may change the
collection moves it to. The files already there take the order they were
listed in: the one added most recently first.

Revision ID: 20261217_0666
Revises: 20261215_0665
Create Date: 2026-12-17
"""

from alembic import op

from app.db.guild_migrations import apply_to_all_guild_schemas

revision = "20261217_0666"
down_revision = "20261215_0665"
branch_labels = None
depends_on = None

_LISTED = """
UPDATE collection_files AS entry SET position = listed.place
FROM (
  SELECT collection_id, file_id, row_number() OVER (
    PARTITION BY collection_id ORDER BY added_at DESC, file_id DESC
  ) AS place
  FROM collection_files
) AS listed
WHERE entry.collection_id = listed.collection_id
  AND entry.file_id = listed.file_id
"""


def upgrade() -> None:
    # The policies bind this revision's own role, and none admits it. Its
    # triggers are held: nobody moved these files.
    apply_to_all_guild_schemas(
        op.get_bind(),
        "ALTER TABLE collection_files ADD COLUMN position numeric NOT NULL DEFAULT 0",
        "ALTER TABLE collection_files NO FORCE ROW LEVEL SECURITY",
        "ALTER TABLE collection_files DISABLE TRIGGER USER",
        _LISTED,
        "ALTER TABLE collection_files ENABLE TRIGGER USER",
        "ALTER TABLE collection_files FORCE ROW LEVEL SECURITY",
    )


def downgrade() -> None:
    apply_to_all_guild_schemas(
        op.get_bind(), "ALTER TABLE collection_files DROP COLUMN position"
    )
