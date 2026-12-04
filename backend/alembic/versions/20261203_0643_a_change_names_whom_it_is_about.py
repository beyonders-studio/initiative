"""A change names whom it is about

``event_outbox.person_user_id``, in every guild schema: the user a change is
about, where its table names one (a member joining or leaving an initiative),
stamped by the capture trigger. Changes already in the log name nobody, as
they did when they were written.

The downgrade drops the column; the next boot renders the capture function the
older revision expects.

Revision ID: 20261203_0643
Revises: 20261202_0642
Create Date: 2026-12-03
"""

import sqlalchemy as sa
from alembic import op

from app.db.guild_migrations import run_for_each_guild_schema

revision = "20261203_0643"
down_revision = "20261202_0642"
branch_labels = None
depends_on = None


def _add() -> None:
    op.add_column(
        "event_outbox", sa.Column("person_user_id", sa.Integer(), nullable=True)
    )


def _drop() -> None:
    op.execute("ALTER TABLE event_outbox DROP COLUMN IF EXISTS person_user_id")


def upgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _add)


def downgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _drop)
