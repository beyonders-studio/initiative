"""A community has a brand

In ``guild_template`` and every ``guild_<id>``, ``guild_settings.brand``: the
community's brand colors and fonts, empty until its admins set them.

The paid rule ``banner_image`` becomes ``branding``, which covers the banner
picture, the brand colors and the fonts together: its writer, and every row a
deployment or billing wrote for it, under the new key.

Revision ID: 20261202_0638
Revises: 20261202_0637
Create Date: 2026-12-02
"""

from collections.abc import Iterator
from contextlib import contextmanager

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

from app.db.guild_migrations import run_for_each_guild_schema

revision = "20261202_0638"
down_revision = "20261202_0637"
branch_labels = None
depends_on = None

#: Policy-bound for this revision's role, so unforced while the rows move.
TABLES = ("rule_key_writers", "community_rules", "platform_rules")


@contextmanager
def _unforced() -> Iterator[sa.engine.Connection]:
    bind = op.get_bind()
    for table in TABLES:
        bind.exec_driver_sql(f"ALTER TABLE public.{table} NO FORCE ROW LEVEL SECURITY")
    try:
        yield bind
    finally:
        for table in TABLES:
            bind.exec_driver_sql(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")


def _rename_rule(old: str, new: str) -> None:
    """Move the rule's writer and rows from ``old`` to ``new``: the writer
    first, since every row's ``(key, set_by)`` must name one."""
    with _unforced() as bind:
        bind.exec_driver_sql(
            "INSERT INTO public.rule_key_writers (key, set_by)"
            f" SELECT '{new}', set_by FROM public.rule_key_writers WHERE key = '{old}'"
        )
        bind.exec_driver_sql(
            f"UPDATE public.community_rules SET key = '{new}' WHERE key = '{old}'"
        )
        bind.exec_driver_sql(
            f"UPDATE public.platform_rules SET key = '{new}' WHERE key = '{old}'"
        )
        bind.exec_driver_sql(f"DELETE FROM public.rule_key_writers WHERE key = '{old}'")


def upgrade() -> None:
    _rename_rule("banner_image", "branding")
    run_for_each_guild_schema(op.get_bind(), _apply_upgrade)


def _apply_upgrade() -> None:
    op.add_column(
        "guild_settings",
        sa.Column(
            "brand", JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False
        ),
    )


def downgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _apply_downgrade)
    _rename_rule("branding", "banner_image")


def _apply_downgrade() -> None:
    op.drop_column("guild_settings", "brand")
