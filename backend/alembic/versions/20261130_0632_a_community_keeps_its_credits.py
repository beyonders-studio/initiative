"""a community keeps its credits

In ``guild_template`` and every ``guild_<id>``:

* ``credits`` — one row: the period, what this period drew from the
  allowance, what has been drawn from the extras, and this period's totals by
  spender. Created empty, with nothing used: nobody is billable yet, so
  nothing carries over.
* ``credit_spends`` — each spend, by its spender's key.

Their row security, and the trigger on ``credit_spends`` that is the only
writer of ``credits``, are rendered at start (``app.db.credits``).

Revision ID: 20261130_0632
Revises: 20261130_0631
Create Date: 2026-11-30
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.guild_migrations import run_for_each_guild_schema

revision = "20261130_0632"
down_revision = "20261130_0631"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _apply_upgrade)


def _apply_upgrade() -> None:
    op.create_table(
        "credit_spends",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("key", sa.String(length=128), nullable=False),
        sa.Column("spender", sa.String(length=14), nullable=False),
        sa.Column("units", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("credits", sa.BigInteger(), nullable=False),
        sa.Column(
            "from_allowance", sa.BigInteger(), server_default="0", nullable=False
        ),
        sa.Column("from_extras", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("uncovered", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("period", sa.String(length=7), nullable=False),
        sa.Column("settled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "jsonb_typeof(units) = 'object'", name="ck_credit_spends_units"
        ),
        sa.CheckConstraint(
            "period ~ '^[0-9]{4}-(0[1-9]|1[0-2])$'", name="ck_credit_spends_period"
        ),
        sa.CheckConstraint(
            "credits >= 0 AND from_allowance >= 0 AND from_extras >= 0 AND uncovered >= 0",
            name="ck_credit_spends_credits",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("spender", "key", name="uq_credit_spends_spender_key"),
    )
    with op.batch_alter_table("credit_spends", schema=None) as batch_op:
        batch_op.create_index(
            "ix_credit_spends_period_spender", ["period", "spender"], unique=False
        )

    op.create_table(
        "credits",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("period", sa.String(length=7), nullable=False),
        sa.Column(
            "allowance_used", sa.BigInteger(), server_default="0", nullable=False
        ),
        sa.Column("extras_used", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column(
            "spent",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.CheckConstraint("jsonb_typeof(spent) = 'object'", name="ck_credits_spent"),
        sa.CheckConstraint(
            "period ~ '^[0-9]{4}-(0[1-9]|1[0-2])$'", name="ck_credits_period"
        ),
        sa.CheckConstraint(
            "allowance_used >= 0 AND extras_used >= 0", name="ck_credits_used"
        ),
        sa.CheckConstraint("id = 1", name="ck_credits_one"),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _apply_downgrade)


def _apply_downgrade() -> None:
    op.drop_table("credits")
    with op.batch_alter_table("credit_spends", schema=None) as batch_op:
        batch_op.drop_index("ix_credit_spends_period_spender")

    op.drop_table("credit_spends")
