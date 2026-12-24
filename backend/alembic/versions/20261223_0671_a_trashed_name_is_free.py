"""A trashed tag or initiative lets go of its name

In ``guild_template`` and every ``guild_<id>``, the indexes holding tags' and
initiatives' names unique leave out the rows in the trash, so a new one may
take the name of one in the trash (``app.db.frozen.RELEASED_NAMES``).

Revision ID: 20261223_0671
Revises: 20261218_0670
Create Date: 2026-12-23
"""

from alembic import op

from app.db.guild_migrations import apply_to_all_guild_schemas

revision = "20261223_0671"
down_revision = "20261218_0670"
branch_labels = None
depends_on = None

#: Each table's index on its names, by name.
_INDEXES = {"tags": "ix_tags_name_unique", "initiatives": "uq_initiatives_name"}


def _rebuild(where: str) -> list[str]:
    return [
        statement
        for table, index in _INDEXES.items()
        for statement in (
            f"DROP INDEX {index}",
            f"CREATE UNIQUE INDEX {index} ON {table} (lower((name)::text)){where}",
        )
    ]


def upgrade() -> None:
    apply_to_all_guild_schemas(op.get_bind(), *_rebuild(" WHERE deleted_at IS NULL"))


def downgrade() -> None:
    # Refused while a trashed row shares a live row's name, which the old
    # indexes did not allow.
    apply_to_all_guild_schemas(op.get_bind(), *_rebuild(""))
