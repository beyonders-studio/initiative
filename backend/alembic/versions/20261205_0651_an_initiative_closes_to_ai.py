"""An initiative closes to AI

In ``guild_template`` and every ``guild_<id>``,
``ix_initiative_rules_closed_to_ai``: the initiatives that closed themselves
to AI (``initiative_rules`` rows keyed ``closed_to_ai``), which the standing
reads.

Revision ID: 20261205_0651
Revises: 20261205_0650
Create Date: 2026-12-05
"""

import sqlalchemy as sa
from alembic import op

from app.db.guild_migrations import run_for_each_guild_schema

revision = "20261205_0651"
down_revision = "20261205_0650"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _apply_upgrade)


def _apply_upgrade() -> None:
    op.create_index(
        "ix_initiative_rules_closed_to_ai",
        "initiative_rules",
        ["initiative_id"],
        postgresql_where=sa.text("key = 'closed_to_ai'"),
    )


def downgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _apply_downgrade)


def _apply_downgrade() -> None:
    op.drop_index("ix_initiative_rules_closed_to_ai", table_name="initiative_rules")
