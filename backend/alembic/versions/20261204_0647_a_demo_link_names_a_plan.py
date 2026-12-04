"""A demo link names a plan

``guild_invites.plan_tier``: the billing tier each copy a demo link opens is
asked to be put on. NULL, as on every invite before it, asks for the plan of
the pitch the copy is made from. The table's grants and policies cover the
column as they cover the rest.

The downgrade drops the column.

Revision ID: 20261204_0647
Revises: 20261203_0646
Create Date: 2026-12-03
"""

import sqlalchemy as sa
from alembic import op

revision = "20261204_0647"
down_revision = "20261203_0646"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "guild_invites", sa.Column("plan_tier", sa.String(length=32), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("guild_invites", "plan_tier")
