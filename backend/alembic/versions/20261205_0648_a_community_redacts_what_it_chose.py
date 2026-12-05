"""A community redacts what it chose

A community may redact its notifications everywhere, as before, or only what
it chose: some of its initiatives, its own notices, its community-wide
plug-ins.

* ``community_rules.initiative_id`` — the initiative a row of
  ``redact_notification_content`` says the rule of, NULL for the whole
  community. An id in the community's own schema, so no foreign key. Only the
  community's own rows of that rule name one
  (``ck_community_rules_per_initiative``), and the subject constraint counts
  it.
* ``rule_key_writers`` gains the community as the writer of the two other
  choices, ``redact_community_notices`` and ``redact_community_plugins``,
  admitted by a policy for this revision's role and those rows alone,
  dropped before it commits. A downgrade leaves the rows, and any rule rows
  naming them, which a release without the rules passes over and an upgrade
  after it keeps.
* ``email_outbox.initiative_id`` and ``email_outbox.tool`` — where a
  notification email's notice happened, as its bell line places it, so it is
  redacted where it happened when it is sent.

In ``guild_template`` and every ``guild_<id>``, ``batched_notices.initiative_id``
and ``batched_notices.tool``, the same for a line waiting for its digest.

An email still waiting that names its bell line takes that line's place, read
through a policy for this revision's role and those lines alone, dropped
before it commits. A line waiting for its digest is left unplaced: its batch
is due within half an hour of it, so it goes at the first sweep after the
upgrade. A downgrade deletes the rows that name an initiative first, since the
narrower subject would otherwise collide.

Revision ID: 20261205_0648
Revises: 20261204_0647
Create Date: 2026-12-05
"""

import sqlalchemy as sa
from alembic import op

from app.db.guild_migrations import run_for_each_guild_schema

revision = "20261205_0648"
down_revision = "20261204_0647"
branch_labels = None
depends_on = None

_PARTS = ("redact_community_notices", "redact_community_plugins")


def _replace_subject(*columns: str) -> None:
    op.drop_constraint("uq_community_rules_subject", "community_rules", schema="public")
    op.create_unique_constraint(
        "uq_community_rules_subject",
        "community_rules",
        list(columns),
        schema="public",
        postgresql_nulls_not_distinct=True,
    )


def upgrade() -> None:
    op.add_column(
        "community_rules",
        sa.Column("initiative_id", sa.Integer(), nullable=True),
        schema="public",
    )
    _replace_subject("guild_id", "key", "user_id", "initiative_id", "set_by")
    op.create_check_constraint(
        "ck_community_rules_per_initiative",
        "community_rules",
        "initiative_id IS NULL OR (user_id IS NULL AND set_by = 'community'"
        " AND key IN ('redact_notification_content'))",
        schema="public",
    )
    keys = ", ".join(f"'{key}'" for key in _PARTS)
    for statement in (
        "CREATE POLICY rule_key_writers_0648 ON public.rule_key_writers"
        " FOR INSERT TO CURRENT_USER"
        f" WITH CHECK (key IN ({keys}) AND set_by = 'community')",
        "INSERT INTO public.rule_key_writers (key, set_by) VALUES "
        + ", ".join(f"('{key}', 'community')" for key in _PARTS)
        + " ON CONFLICT DO NOTHING",
        "DROP POLICY rule_key_writers_0648 ON public.rule_key_writers",
    ):
        op.execute(statement)
    op.add_column(
        "email_outbox",
        sa.Column("initiative_id", sa.Integer(), nullable=True),
        schema="public",
    )
    op.add_column(
        "email_outbox",
        sa.Column("tool", sa.String(length=32), nullable=True),
        schema="public",
    )
    waiting = "SELECT notification_id FROM public.email_outbox WHERE sent_at IS NULL"
    for statement in (
        "CREATE POLICY notifications_0648 ON public.notifications"
        f" FOR SELECT TO CURRENT_USER USING (id IN ({waiting}))",
        "UPDATE public.email_outbox AS e"
        " SET initiative_id = n.initiative_id, tool = n.tool"
        " FROM public.notifications AS n"
        " WHERE n.id = e.notification_id AND e.sent_at IS NULL",
        "DROP POLICY notifications_0648 ON public.notifications",
    ):
        op.execute(statement)
    run_for_each_guild_schema(op.get_bind(), _apply_upgrade)


def _apply_upgrade() -> None:
    op.add_column(
        "batched_notices", sa.Column("initiative_id", sa.Integer(), nullable=True)
    )
    op.add_column("batched_notices", sa.Column("tool", sa.String(32), nullable=True))


def downgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _apply_downgrade)
    op.drop_column("email_outbox", "tool", schema="public")
    op.drop_column("email_outbox", "initiative_id", schema="public")
    bind = op.get_bind()
    bind.exec_driver_sql(
        "ALTER TABLE public.community_rules NO FORCE ROW LEVEL SECURITY"
    )
    try:
        bind.exec_driver_sql(
            "DELETE FROM public.community_rules WHERE initiative_id IS NOT NULL"
        )
    finally:
        bind.exec_driver_sql(
            "ALTER TABLE public.community_rules FORCE ROW LEVEL SECURITY"
        )
    op.drop_constraint(
        "ck_community_rules_per_initiative", "community_rules", schema="public"
    )
    _replace_subject("guild_id", "key", "user_id", "set_by")
    op.drop_column("community_rules", "initiative_id", schema="public")


def _apply_downgrade() -> None:
    op.drop_column("batched_notices", "tool")
    op.drop_column("batched_notices", "initiative_id")
