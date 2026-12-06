"""A plug-in follows every initiative

In ``guild_template`` and every ``guild_<id>``, ``guild_plugins.every_initiative``:
placed in every initiative, new ones included, which a trigger rendered at
start places. Off for every install: nothing records which were placed
everywhere, so each shows its initiatives as chosen until the seat chooses
Every initiative.

Revision ID: 20261205_0649
Revises: 20261205_0648
Create Date: 2026-12-05
"""

import sqlalchemy as sa
from alembic import op

from app.db.guild_migrations import run_for_each_guild_schema

revision = "20261205_0649"
down_revision = "20261205_0648"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _apply_upgrade)


def _apply_upgrade() -> None:
    op.add_column(
        "guild_plugins",
        sa.Column(
            "every_initiative", sa.Boolean(), server_default="false", nullable=False
        ),
    )


def downgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _apply_downgrade)
    op.execute("DROP FUNCTION IF EXISTS public.fn_place_every_initiative()")


def _apply_downgrade() -> None:
    # The trigger provisioning renders reads the column.
    op.execute(
        "DROP TRIGGER IF EXISTS tr_initiatives_place_every_initiative ON initiatives"
    )
    op.drop_column("guild_plugins", "every_initiative")
