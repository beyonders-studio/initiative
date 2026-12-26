"""Recents are read in order

What a picker offers before anything is typed is the search entries changed
last. This index holds them in that order, so the read stops once it has enough
rather than checking and sorting every entry its reader could name.

Revision ID: 20261226_0676
Revises: 20261226_0675
Create Date: 2026-12-26
"""

from alembic import op

from app.db.guild_migrations import apply_to_all_guild_schemas

revision = "20261226_0676"
down_revision = "20261226_0675"
branch_labels = None
depends_on = None

INDEX = "ix_search_entries_recent"


def upgrade() -> None:
    apply_to_all_guild_schemas(
        op.get_bind(),
        f"CREATE INDEX {INDEX} ON search_entries"
        " (updated_at DESC, entity_type, entity_id)",
    )


def downgrade() -> None:
    apply_to_all_guild_schemas(op.get_bind(), f"DROP INDEX {INDEX}")
