"""A guest leaves as themselves

``guest_base`` may delete from ``public.guild_memberships``, as the guild floor
may: a guest's own role removes their own row in the routed community when
they leave (``guild_memberships_delete``).

Revision ID: 20261219_0671
Revises: 20261218_0670
Create Date: 2026-12-19
"""

from alembic import op

revision = "20261219_0671"
down_revision = "20261218_0670"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("GRANT DELETE ON TABLE public.guild_memberships TO guest_base")


def downgrade() -> None:
    op.execute("REVOKE DELETE ON TABLE public.guild_memberships FROM guest_base")
