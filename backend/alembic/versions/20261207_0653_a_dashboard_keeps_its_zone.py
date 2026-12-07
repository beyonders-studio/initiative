"""A dashboard keeps its zone

In ``guild_template`` and every ``guild_<id>``, ``dashboards.time_zone``: the
zone a dashboard run as its initiative answers in, saved when Initiative is
chosen. Empty for every dashboard until then, which reads as UTC.

Revision ID: 20261207_0653
Revises: 20261206_0652
Create Date: 2026-12-07
"""

import sqlalchemy as sa
from alembic import op

from app.db.guild_migrations import run_for_each_guild_schema

revision = "20261207_0653"
down_revision = "20261206_0652"
branch_labels = None
depends_on = None


def _add() -> None:
    op.add_column(
        "dashboards", sa.Column("time_zone", sa.String(length=64), nullable=True)
    )


def _drop() -> None:
    op.execute("ALTER TABLE dashboards DROP COLUMN IF EXISTS time_zone")


def upgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _add)


def downgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _drop)
