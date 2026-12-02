"""A phone keeps a key for its widgets

``user_api_keys.install_id`` names the installed copy of the app a key belongs
to: the key its home-screen widgets read with. Such a key reads only, names no
community and no tool resource, and an install holds one.

``user_api_keys`` is read on the system engine alone, so nothing is granted.

Revision ID: 20261202_0638
Revises: 20261202_0637
Create Date: 2026-12-02
"""

import sqlalchemy as sa
from alembic import op

revision = "20261202_0638"
down_revision = "20261202_0637"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("user_api_keys", sa.Column("install_id", sa.Uuid(), nullable=True))
    op.create_check_constraint(
        "user_api_keys_install_scope",
        "user_api_keys",
        "install_id IS NULL OR "
        "(read_only AND guild_id IS NULL AND resource_type IS NULL)",
    )
    op.create_index(
        "ix_user_api_keys_one_per_install",
        "user_api_keys",
        ["user_id", "install_id"],
        unique=True,
        postgresql_where=sa.text("install_id IS NOT NULL"),
    )


def downgrade() -> None:
    # An install's keys go with the column that names it.
    op.execute("ALTER TABLE public.user_api_keys NO FORCE ROW LEVEL SECURITY")
    try:
        op.execute("DELETE FROM public.user_api_keys WHERE install_id IS NOT NULL")
    finally:
        op.execute("ALTER TABLE public.user_api_keys FORCE ROW LEVEL SECURITY")
    op.drop_index("ix_user_api_keys_one_per_install", table_name="user_api_keys")
    op.drop_constraint("user_api_keys_install_scope", "user_api_keys", type_="check")
    op.drop_column("user_api_keys", "install_id")
