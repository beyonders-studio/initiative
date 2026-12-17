"""A wiki has a theme

In ``guild_template`` and every ``guild_<id>``, ``wikis.theme``: the colors
and fonts its pages are drawn in, as ``files.theme`` holds a file's, or
``NULL`` for the community's brand, which every existing wiki stays on.

Revision ID: 20261217_0669
Revises: 20261217_0668
Create Date: 2026-12-17
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

from app.db.guild_migrations import run_for_each_guild_schema

revision = "20261217_0669"
down_revision = "20261217_0668"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _apply_upgrade)


def _apply_upgrade() -> None:
    op.add_column("wikis", sa.Column("theme", JSONB(), nullable=True))


def downgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _apply_downgrade)


def _apply_downgrade() -> None:
    op.drop_column("wikis", "theme")
