"""An account measures in metric

``users.metric_units``: centimeters and A4 paper rather than inches and US
Letter, off for every account, written by its holder through ``PATCH /me``.

Revision ID: 20261217_0667
Revises: 20261217_0666
Create Date: 2026-12-17
"""

import sqlalchemy as sa
from alembic import op

from app.core.config import settings

revision = "20261217_0667"
down_revision = "20261217_0666"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("metric_units", sa.Boolean(), nullable=False, server_default="false"),
    )
    # UPDATE on ``users`` is a column list (0536 says why).
    for role in (f'"{settings.PLATFORM_ROLE_PREFIX}platform_base"', "app_user"):
        op.execute(f"GRANT UPDATE (metric_units) ON TABLE public.users TO {role}")


def downgrade() -> None:
    op.drop_column("users", "metric_units")
