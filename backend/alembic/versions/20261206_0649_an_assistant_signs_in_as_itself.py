"""An assistant signs in as itself

``auth_sessions.client`` is the AI assistant a sign-in was made for, through
Sign in with Initiative's OAuth: its name, the host its sign-in returned to,
and a digest of its client id. NULL for a browser's or an app's sign-in. It is
carried across every renewal.

A downgrade ends every assistant's sign-in before it drops the column, so
none is renewed as a browser's.

``auth_sessions`` is read on the system engine alone, so nothing is granted.

Revision ID: 20261206_0649
Revises: 20261205_0648
Create Date: 2026-12-06
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20261206_0649"
down_revision = "20261205_0648"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "auth_sessions",
        sa.Column("client", postgresql.JSONB(), nullable=True),
    )


def downgrade() -> None:
    op.execute("ALTER TABLE public.auth_sessions NO FORCE ROW LEVEL SECURITY")
    try:
        op.execute(
            "UPDATE public.auth_sessions SET revoked_at = now() "
            "WHERE client IS NOT NULL AND revoked_at IS NULL"
        )
    finally:
        op.execute("ALTER TABLE public.auth_sessions FORCE ROW LEVEL SECURITY")
    op.drop_column("auth_sessions", "client")
