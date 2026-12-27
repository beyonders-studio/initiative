"""Recents are read in order

What a picker offers before anything is typed is the search entries changed
last. This index holds them in that order, so the read stops once it has enough
rather than checking and sorting every entry its reader could name.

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

INDEX = "ix_search_entries_recent"


def _in_each_schema(statement: str) -> None:
    # Committed a community at a time, so building one's index holds up writes
    # to that one alone. A run that stops part way runs again from the start.
    run_for_each_guild_schema(
        op.get_bind(), lambda: op.execute(statement), commit_each=op.get_context()
    )


def upgrade() -> None:
    _in_each_schema(
        f"CREATE INDEX IF NOT EXISTS {INDEX} ON search_entries"
        " (updated_at DESC, entity_type, entity_id)"
    )


def downgrade() -> None:
    _in_each_schema(f"DROP INDEX IF EXISTS {INDEX}")
