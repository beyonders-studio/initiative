"""A community chooses its units

``guilds.units``: ``auto`` leaves each member their own ``users.metric_units``,
``metric`` and ``imperial`` override it for everybody in the community. Its
admins hold the column grant their other profile columns have, and an installed
plug-in reads it for the paper its exports are on.

Revision ID: 20261231_0684
Revises: 20261230_0683
Create Date: 2026-12-31
"""

import sqlalchemy as sa
from alembic import op

revision = "20261231_0684"
down_revision = "20261230_0683"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "guilds",
        sa.Column("units", sa.String(length=16), nullable=False, server_default="auto"),
        schema="public",
    )
    op.create_check_constraint(
        "ck_guilds_units",
        "guilds",
        "units IN ('auto', 'metric', 'imperial')",
        schema="public",
    )
    op.execute("GRANT UPDATE (units) ON TABLE public.guilds TO app_guild_base")
    op.execute("GRANT SELECT (units) ON TABLE public.guilds TO plugin_install_base")


def downgrade() -> None:
    op.drop_column("guilds", "units", schema="public")
