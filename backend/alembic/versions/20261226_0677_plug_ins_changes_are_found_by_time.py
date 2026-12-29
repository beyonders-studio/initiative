"""Plug-ins' changes are found by time

The activity feed reads the newest changes plug-ins made. They are few of the
log's in most communities, so this index holds them alone, in time order.

Revision ID: 20261226_0677
Revises: 20261226_0676
Create Date: 2026-12-26
"""

from alembic import op

from app.db.guild_migrations import run_for_each_guild_schema

revision = "20261226_0677"
down_revision = "20261226_0676"
branch_labels = None
depends_on = None

INDEX = "ix_event_outbox_by_plugins"


def _in_each_schema(statement: str) -> None:
    # Committed a community at a time, so building one's index holds up writes
    # to that one alone. A run that stops part way runs again from the start.
    run_for_each_guild_schema(
        op.get_bind(), lambda: op.execute(statement), commit_each=op.get_context()
    )


def upgrade() -> None:
    _in_each_schema(
        f"CREATE INDEX IF NOT EXISTS {INDEX} ON event_outbox (occurred_at)"
        " WHERE actor_install_id IS NOT NULL"
    )


def downgrade() -> None:
    _in_each_schema(f"DROP INDEX IF EXISTS {INDEX}")
