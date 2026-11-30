"""a backup keeps its plug-in parts

``data_jobs.plugin_parts``: the part each container plug-in hands over to a
backup or takes back from a restore, keyed by part id
(``app.services.tenant.plugin_parts``), in ``guild_template`` and every
``guild_<id>``. Existing jobs hold none.

Revision ID: 20261129_0625
Revises: 20261129_0624
Create Date: 2026-11-29
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.guild_migrations import run_for_each_guild_schema

revision = "20261129_0625"
down_revision = "20261129_0624"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _apply_upgrade)


def _apply_upgrade() -> None:
    op.add_column(
        "data_jobs",
        sa.Column(
            "plugin_parts",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
    )


def downgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _apply_downgrade)


def _apply_downgrade() -> None:
    op.drop_column("data_jobs", "plugin_parts")
