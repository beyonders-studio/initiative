"""Every session has an end

``auth_sessions.chain_expires_at`` was NULL where the deployment named no
absolute limit; such a deployment now gets thirty days. A session that had
none ends thirty days from this revision, so nobody is signed out by it, and
the column is made NOT NULL. The table is policy-bound for this revision's own
role, so the write lifts ``FORCE`` and restores it.

Revision ID: 20261210_0660
Revises: 20261209_0659
Create Date: 2026-12-10
"""

from alembic import op

revision = "20261210_0660"
down_revision = "20261209_0659"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    bind.exec_driver_sql("ALTER TABLE public.auth_sessions NO FORCE ROW LEVEL SECURITY")
    try:
        bind.exec_driver_sql(
            "UPDATE public.auth_sessions "
            "SET chain_expires_at = now() + interval '30 days', "
            "expires_at = LEAST(expires_at, now() + interval '30 days') "
            "WHERE chain_expires_at IS NULL"
        )
    finally:
        bind.exec_driver_sql(
            "ALTER TABLE public.auth_sessions FORCE ROW LEVEL SECURITY"
        )
    op.alter_column(
        "auth_sessions", "chain_expires_at", nullable=False, schema="public"
    )


def downgrade() -> None:
    op.alter_column("auth_sessions", "chain_expires_at", nullable=True, schema="public")
