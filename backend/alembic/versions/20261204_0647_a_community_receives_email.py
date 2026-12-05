"""A community receives email

A community whose plan includes email has a mail name, and its projects,
calendars and plug-in installs addresses under it
(``app.services.inbound_email``).

* ``public.mail_names`` — every mail name any community has had, never
  deleted, so none is given to another community. RLS enabled and forced; its
  policies are declared in ``SHARED_TABLE_REGISTRY`` and applied at boot. The
  community's members read its own rows and holders of its profile surface
  insert them (``app_guild_base``, and ``SELECT`` to ``app_guild_base_ro``);
  the system engine reads them. Nothing else holds anything on it.

In ``guild_template`` and every ``guild_<id>``:

* ``guild_settings.mail_name`` — the mail name the community uses now.
* ``email_addresses`` — one row per address, naming one project, calendar or
  install. Its row security, grants and author trigger's policies are rendered
  at start; the author CHECKs and trigger are here.
* ``tasks.email_message_id`` — the Message-ID of the email a task was made
  from, which a reply to it names.
* ``calendar_events.ical_uid`` — the UID of the iCalendar event an event was
  read from, which a later invite for it names.
* ``plugin_hook_deliveries.member_id`` — the member who sent an email queued
  for an install's address; none for a vendor's delivery.

The paid rule ``email`` says whether a community may receive it, and only
the deployment writes it: ``rule_key_writers`` gains its row, admitted by a
policy for this revision's role and that row alone, dropped before it commits.
A downgrade leaves the row and any rule rows naming it, which a release
without the rule passes over.

The tables are new and the columns empty, so nothing is backfilled.

Revision ID: 20261204_0647
Revises: 20261203_0646
Create Date: 2026-12-04
"""

import sqlalchemy as sa
from alembic import op

from app.core.config import settings
from app.db.guild_migrations import run_for_each_guild_schema

revision = "20261204_0647"
down_revision = "20261203_0646"
branch_labels = None
depends_on = None

_ACTORS = "'member', 'plugin', 'system'"


def upgrade() -> None:
    op.create_table(
        "mail_names",
        sa.Column("name", sa.String(63), primary_key=True),
        sa.Column("guild_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["guild_id"], ["guilds.id"], ondelete="SET NULL"),
    )
    op.create_index("ix_mail_names_guild_id", "mail_names", ["guild_id"])
    if op.get_bind().dialect.name == "postgresql":
        base = f"{settings.PLATFORM_ROLE_PREFIX}platform_base"
        for statement in (
            "ALTER TABLE public.mail_names ENABLE ROW LEVEL SECURITY",
            "ALTER TABLE public.mail_names FORCE ROW LEVEL SECURITY",
            # The public schema default-grants platform_base + app_guild_base
            # full DML on every new table; each keeps only what it uses.
            f'REVOKE ALL ON TABLE public.mail_names FROM app_guild_base, "{base}"',
            "GRANT SELECT, INSERT ON TABLE public.mail_names TO app_guild_base",
            "GRANT SELECT ON TABLE public.mail_names TO app_guild_base_ro",
            "GRANT SELECT ON TABLE public.mail_names TO app_admin",
        ):
            op.execute(statement)
    for statement in (
        "CREATE POLICY rule_key_writers_0647 ON public.rule_key_writers"
        " FOR INSERT TO CURRENT_USER"
        " WITH CHECK (key = 'email' AND set_by = 'deployment')",
        "INSERT INTO public.rule_key_writers (key, set_by)"
        " VALUES ('email', 'deployment')",
        "DROP POLICY rule_key_writers_0647 ON public.rule_key_writers",
    ):
        op.execute(statement)
    run_for_each_guild_schema(op.get_bind(), _apply_upgrade)


def _apply_upgrade() -> None:
    op.add_column("guild_settings", sa.Column("mail_name", sa.String(63)))
    op.create_table(
        "email_addresses",
        sa.Column("name", sa.String(63), primary_key=True),
        sa.Column("project_id", sa.Integer(), nullable=True),
        sa.Column("calendar_id", sa.Integer(), nullable=True),
        sa.Column("install_id", sa.Integer(), nullable=True),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("created_by_kind", sa.String(length=16), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["calendar_id"], ["calendars.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["install_id"], ["guild_plugins.id"], ondelete="CASCADE"
        ),
        sa.UniqueConstraint("project_id"),
        sa.UniqueConstraint("calendar_id"),
        sa.UniqueConstraint("install_id"),
        sa.CheckConstraint(
            "num_nonnulls(project_id, calendar_id, install_id) = 1",
            name="ck_email_addresses_one_target",
        ),
        sa.CheckConstraint(
            "(created_by_kind = 'system') = (created_by IS NULL)",
            name="ck_email_addresses_created_by",
        ),
        sa.CheckConstraint(
            f"created_by_kind IN ({_ACTORS})",
            name="ck_email_addresses_created_by_kind",
        ),
    )
    op.execute(
        "CREATE TRIGGER tr_email_addresses_set_created_by BEFORE INSERT"
        " ON email_addresses FOR EACH ROW EXECUTE FUNCTION public.fn_set_author()"
    )
    op.add_column("tasks", sa.Column("email_message_id", sa.Text()))
    op.create_index(
        "ix_tasks_email_message_id",
        "tasks",
        ["email_message_id"],
        postgresql_where=sa.text("email_message_id IS NOT NULL"),
    )
    op.add_column("plugin_hook_deliveries", sa.Column("member_id", sa.Integer()))
    op.add_column("calendar_events", sa.Column("ical_uid", sa.Text()))
    op.create_index(
        "ix_calendar_events_ical_uid",
        "calendar_events",
        ["calendar_id", "ical_uid"],
        postgresql_where=sa.text("ical_uid IS NOT NULL"),
    )


def downgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _apply_downgrade)
    op.drop_table("mail_names")


def _apply_downgrade() -> None:
    op.drop_index("ix_calendar_events_ical_uid", table_name="calendar_events")
    op.drop_column("calendar_events", "ical_uid")
    # An email still waiting for its install is offered to the same install's
    # webhook hook until it expires.
    op.drop_column("plugin_hook_deliveries", "member_id")
    op.drop_index("ix_tasks_email_message_id", table_name="tasks")
    op.drop_column("tasks", "email_message_id")
    op.drop_table("email_addresses")
    op.drop_column("guild_settings", "mail_name")
