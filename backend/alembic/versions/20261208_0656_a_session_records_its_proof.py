"""A session records the proof made on it

``auth_sessions.proved_at`` is when the person last proved it was them at the
prompt (a step-up), ``proved_with`` what they proved it with, and
``proof_spent_at`` when an action that takes a proof once spent it. A sign-in
sets none of them.

Revision ID: 20261208_0656
Revises: 20261208_0655
Create Date: 2026-12-08
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20261208_0656"
down_revision = "20261208_0655"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "auth_sessions",
        sa.Column("proved_at", sa.DateTime(timezone=True), nullable=True),
        schema="public",
    )
    op.add_column(
        "auth_sessions",
        sa.Column("proved_with", postgresql.ARRAY(sa.Text()), nullable=True),
        schema="public",
    )
    op.add_column(
        "auth_sessions",
        sa.Column("proof_spent_at", sa.DateTime(timezone=True), nullable=True),
        schema="public",
    )


def downgrade() -> None:
    op.drop_column("auth_sessions", "proof_spent_at", schema="public")
    op.drop_column("auth_sessions", "proved_with", schema="public")
    op.drop_column("auth_sessions", "proved_at", schema="public")
