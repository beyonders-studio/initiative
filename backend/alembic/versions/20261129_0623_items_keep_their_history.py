"""items keep their history

``revisions``, in ``guild_template`` and every ``guild_<id>``: what each
change to an item held before and after, written by the change-capture trigger
beside its change log row. Its CHECK, its policies and the trigger's second
write are rendered at start, as always.

``history_days`` joins the community rules: how long a community's plan keeps
history. Only the deployment writes one, so ``rule_key_writers`` gains a
``deployment`` row for it.

Revision ID: 20261129_0623
Revises: 20261129_0622
Create Date: 2026-11-29
"""

from collections.abc import Iterator
from contextlib import contextmanager

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.guild_migrations import run_for_each_guild_schema

revision = "20261129_0623"
down_revision = "20261129_0622"
branch_labels = None
depends_on = None

RULE = "history_days"


def _create() -> None:
    op.create_table(
        "revisions",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("txn_id", sa.BigInteger(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "editors",
            postgresql.ARRAY(sa.Integer()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("install_id", sa.Integer(), nullable=True),
        sa.Column("item_kind", sa.Text(), nullable=False),
        sa.Column("item_id", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(length=63), nullable=False),
        sa.Column("source_id", sa.BigInteger(), nullable=True),
        sa.Column("action", sa.String(length=16), nullable=False),
        sa.Column("changes", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("other_kind", sa.String(length=32), nullable=True),
        sa.Column("other_id", sa.Integer(), nullable=True),
        sa.Column("initiative_id", sa.Integer(), nullable=True),
        sa.Column("dac_tool", sa.Text(), nullable=True),
        sa.Column("dac_id", sa.Integer(), nullable=True),
        sa.Column("name", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_revisions_item", "revisions", ["item_kind", "item_id", "id"])
    op.create_index("ix_revisions_occurred_at", "revisions", ["occurred_at"])


def _drop() -> None:
    bind = op.get_bind()
    for (name,) in bind.execute(
        sa.text("SELECT polname FROM pg_policy WHERE polrelid = to_regclass(:t)"),
        {"t": "revisions"},
    ).all():
        op.execute(f'DROP POLICY IF EXISTS "{name}" ON revisions')
    op.execute("ALTER TABLE revisions DISABLE ROW LEVEL SECURITY")
    op.drop_table("revisions")


@contextmanager
def _unforced(table: str) -> Iterator[sa.engine.Connection]:
    """``table`` unforced for this revision's role, forced again after."""
    bind = op.get_bind()
    bind.exec_driver_sql(f"ALTER TABLE public.{table} NO FORCE ROW LEVEL SECURITY")
    try:
        yield bind
    finally:
        bind.exec_driver_sql(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")


def upgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _create)
    with _unforced("rule_key_writers") as bind:
        bind.exec_driver_sql(
            "INSERT INTO public.rule_key_writers (key, set_by)"
            f" VALUES ('{RULE}', 'deployment')"
        )


def downgrade() -> None:
    with _unforced("community_rules") as bind:
        bind.exec_driver_sql(f"DELETE FROM public.community_rules WHERE key = '{RULE}'")
    with _unforced("platform_rules") as bind:
        bind.exec_driver_sql(f"DELETE FROM public.platform_rules WHERE key = '{RULE}'")
    with _unforced("rule_key_writers") as bind:
        bind.exec_driver_sql(
            f"DELETE FROM public.rule_key_writers WHERE key = '{RULE}'"
        )
    run_for_each_guild_schema(op.get_bind(), _drop)
