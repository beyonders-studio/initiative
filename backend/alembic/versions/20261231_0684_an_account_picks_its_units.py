"""An account picks its units

``users.units`` (``auto``, ``metric`` or ``imperial``) takes the place of
``users.metric_units``. An account that had metric on keeps it. Off was the
default rather than a choice, so every other account follows its time zone.

Revision ID: 20261231_0684
Revises: 20261230_0683
Create Date: 2026-12-31
"""

import sqlalchemy as sa
from alembic import op

from app.core.config import settings

revision = "20261231_0684"
down_revision = "20261230_0683"
branch_labels = None
depends_on = None


def _replace(old: str, new: sa.Column, carry: str) -> None:
    op.add_column("users", new)
    # FORCE binds the owner this runs as, so it is lifted for the backfill.
    op.execute("ALTER TABLE public.users NO FORCE ROW LEVEL SECURITY")
    try:
        op.execute(carry)
    finally:
        op.execute("ALTER TABLE public.users FORCE ROW LEVEL SECURITY")
    op.drop_column("users", old)
    # UPDATE on ``users`` is a column list (0536 says why).
    for role in (f'"{settings.PLATFORM_ROLE_PREFIX}platform_base"', "app_user"):
        op.execute(f"GRANT UPDATE ({new.name}) ON TABLE public.users TO {role}")


def upgrade() -> None:
    _replace(
        "metric_units",
        sa.Column("units", sa.String(16), nullable=False, server_default="auto"),
        "UPDATE public.users SET units = 'metric' WHERE metric_units",
    )


def downgrade() -> None:
    _replace(
        "units",
        sa.Column("metric_units", sa.Boolean(), nullable=False, server_default="false"),
        "UPDATE public.users SET metric_units = true WHERE units = 'metric'",
    )
