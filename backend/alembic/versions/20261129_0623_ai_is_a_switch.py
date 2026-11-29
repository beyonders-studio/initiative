"""AI is a switch

The deployment's ``ai_config_mode`` (``disabled``, ``platform`` or
``community``: one owner of AI for every community) becomes ``ai_enabled``,
on or off, and the operator's connections and each community's own serve side
by side (see ``app.core.rules``):

- ``surface.ai_connections`` is closed until the deployment opens it, where it
  was open until the deployment closed it.
- ``surface.platform_ai``, open until the deployment closes it, says whether
  the operator's connections serve a community. Only the deployment writes it.
- ``use_platform_ai``, on until the community turns it off, says whether its
  requests may go to the operator's connections. The community and the
  deployment both write it.

A deployment keeps what it served. ``platform`` and ``community`` switch AI
on. Under ``community``, every community whose own connections were open
keeps them open, and the operator's connections, which served nobody, are
turned off. Under ``platform``, the communities' own connections stay closed
by the new default.

Revision ID: 20261129_0623
Revises: 20261129_0622
Create Date: 2026-11-29
"""

from collections.abc import Iterator
from contextlib import contextmanager

import sqlalchemy as sa
from alembic import op

revision = "20261129_0623"
down_revision = "20261129_0622"
branch_labels = None
depends_on = None

TABLES = (
    "rule_key_writers",
    "rule_choices",
    "platform_rules",
    "community_rules",
    "platform_ai_connections",
)
WRITERS = (
    ("use_platform_ai", "community"),
    ("use_platform_ai", "deployment"),
    ("surface.platform_ai", "deployment"),
)
MODES = ("disabled", "platform", "community")
OWN = "surface.ai_connections"


@contextmanager
def _unforced() -> Iterator[sa.engine.Connection]:
    """The tables unforced for this revision's role, forced again after."""
    bind = op.get_bind()
    for table in TABLES:
        bind.exec_driver_sql(f"ALTER TABLE public.{table} NO FORCE ROW LEVEL SECURITY")
    try:
        yield bind
    finally:
        for table in TABLES:
            bind.exec_driver_sql(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")


def _fill(bind: sa.engine.Connection, enabled: bool) -> None:
    """Give every community without one a deployment row for its own
    connections saying ``enabled``."""
    bind.exec_driver_sql(
        "INSERT INTO public.community_rules"
        " (guild_id, key, user_id, set_by, enabled, updated_at)"
        f" SELECT g.id, '{OWN}', NULL, 'deployment', {str(enabled).lower()}, now()"
        " FROM public.guilds g"
        " WHERE NOT EXISTS ("
        "   SELECT 1 FROM public.community_rules r"
        f"  WHERE r.guild_id = g.id AND r.key = '{OWN}'"
        "     AND r.user_id IS NULL AND r.set_by = 'deployment')"
    )


def upgrade() -> None:
    with _unforced() as bind:
        for key, set_by in WRITERS:
            bind.exec_driver_sql(
                "INSERT INTO public.rule_key_writers (key, set_by)"
                f" VALUES ('{key}', '{set_by}')"
            )
        mode = (
            bind.exec_driver_sql(
                "SELECT choice FROM public.platform_rules WHERE key = 'ai_config_mode'"
            ).scalar()
            or "disabled"
        )
        bind.exec_driver_sql(
            "DELETE FROM public.platform_rules WHERE key = 'ai_config_mode'"
        )
        bind.exec_driver_sql(
            "DELETE FROM public.rule_choices WHERE key = 'ai_config_mode'"
        )
        if mode != "disabled":
            bind.exec_driver_sql(
                "INSERT INTO public.platform_rules (key, enabled, updated_at)"
                " VALUES ('ai_enabled', true, now())"
            )
        if mode == "community":
            # Open where it was not closed; then no closed row is left.
            _fill(bind, True)
            bind.exec_driver_sql(
                "UPDATE public.platform_ai_connections SET enabled = false"
                " WHERE enabled"
            )
        # A closed row now says what the default says.
        bind.exec_driver_sql(
            f"DELETE FROM public.community_rules WHERE key = '{OWN}' AND NOT enabled"
        )


def downgrade() -> None:
    with _unforced() as bind:
        enabled = bind.exec_driver_sql(
            "SELECT enabled FROM public.platform_rules WHERE key = 'ai_enabled'"
        ).scalar()
        opened = bind.exec_driver_sql(
            "SELECT EXISTS (SELECT 1 FROM public.community_rules"
            f" WHERE key = '{OWN}' AND enabled)"
        ).scalar()
        mode = "disabled" if not enabled else "community" if opened else "platform"
        bind.exec_driver_sql(
            "DELETE FROM public.platform_rules WHERE key = 'ai_enabled'"
        )
        for value in MODES:
            bind.exec_driver_sql(
                "INSERT INTO public.rule_choices (key, value)"
                f" VALUES ('ai_config_mode', '{value}')"
            )
        if mode != "disabled":
            bind.exec_driver_sql(
                "INSERT INTO public.platform_rules (key, choice, updated_at)"
                f" VALUES ('ai_config_mode', '{mode}', now())"
            )
        # Open is the default again: each community closed now gets a row.
        _fill(bind, False)
        bind.exec_driver_sql(
            f"DELETE FROM public.community_rules WHERE key = '{OWN}' AND enabled"
        )
        bind.exec_driver_sql(
            "DELETE FROM public.community_rules"
            " WHERE key IN ('use_platform_ai', 'surface.platform_ai')"
        )
        for key, set_by in WRITERS:
            bind.exec_driver_sql(
                "DELETE FROM public.rule_key_writers"
                f" WHERE key = '{key}' AND set_by = '{set_by}'"
            )
