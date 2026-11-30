"""every database keeps plug-in parts

``data_jobs.plugin_parts`` where it is missing, in ``guild_template`` and every
``guild_<id>``. "a body keeps its history" was merged under the id of "a backup
keeps its plug-in parts" (``20261129_0625``), so a database that ran it under
that id never ran the other. Everywhere else the column is there already, and
nothing changes.

Revision ID: 20261129_0627
Revises: 20261129_0626
Create Date: 2026-11-29
"""

from alembic import op

from app.db.guild_migrations import run_for_each_guild_schema

revision = "20261129_0627"
down_revision = "20261129_0626"
branch_labels = None
depends_on = None


def _add() -> None:
    op.execute(
        "ALTER TABLE data_jobs"
        " ADD COLUMN IF NOT EXISTS plugin_parts jsonb DEFAULT '{}' NOT NULL"
    )


def upgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _add)


def downgrade() -> None:
    """Nothing: ``20261129_0625``'s downgrade takes the column away."""
