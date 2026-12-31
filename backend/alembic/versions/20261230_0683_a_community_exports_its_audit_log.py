"""A community exports its audit log

* ``audit_exports`` — a superadmin's request for the audit log's entries about
  their community between two times. The app writes the request; the exporter
  says how it went.
* ``app_audit_exporter`` — the exporter's own login, made NOLOGIN here and
  given its login by the bootstrap. It reads the requests, and the columns that
  say whether one may be answered and what to call people, and writes only how
  a request went.
* ``rule_key_writers`` gains the deployment as the writer of ``audit_export``,
  admitted by a policy for this revision's role and that row alone, dropped
  before it commits. A downgrade leaves the row, which a release without the
  rule passes over.

Revision ID: 20261230_0683
Revises: 20261230_0682
Create Date: 2026-12-30
"""

import sqlalchemy as sa
from alembic import op

from app.core.config import settings

revision = "20261230_0683"
down_revision = "20261230_0682"
branch_labels = None
depends_on = None

EXPORTER = "app_audit_exporter"

#: What it reads of the tables that are not its own.
READS = {
    "guild_memberships": "guild_id, user_id, role",
    "community_rules": "guild_id, key, user_id, set_by, enabled",
    "guilds": "id, name",
    "users": "id, username, discriminator, role, status, locale",
    "user_emails": "id, user_id, email_encrypted, verified_at, is_primary",
}


def upgrade() -> None:
    op.create_table(
        "audit_exports",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("guild_id", sa.Integer(), nullable=False),
        sa.Column("requested_by_id", sa.Integer(), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("format", sa.String(length=16), nullable=False),
        sa.Column(
            "status", sa.String(length=16), server_default="pending", nullable=False
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("ends_at > starts_at", name="ck_audit_exports_range"),
        sa.CheckConstraint(
            "format IN ('csv', 'jsonl')", name="ck_audit_exports_format"
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'ready', 'failed', 'refused', 'expired')",
            name="ck_audit_exports_status",
        ),
        sa.ForeignKeyConstraint(["guild_id"], ["guilds.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["requested_by_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        schema="public",
    )
    op.create_index(
        "uq_audit_exports_open",
        "audit_exports",
        ["guild_id"],
        unique=True,
        schema="public",
        postgresql_where=sa.text("status IN ('pending', 'running')"),
    )
    op.create_index(
        "ix_audit_exports_guild_created",
        "audit_exports",
        ["guild_id", "created_at"],
        schema="public",
    )
    op.create_index(
        "ix_audit_exports_requested_by_id",
        "audit_exports",
        ["requested_by_id"],
        schema="public",
    )
    base = f"{settings.PLATFORM_ROLE_PREFIX}platform_base"
    for statement in (
        f"""
        DO $$ BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{EXPORTER}') THEN
                CREATE ROLE "{EXPORTER}" NOLOGIN;
            END IF;
        END $$;
        """,
        "ALTER TABLE public.audit_exports ENABLE ROW LEVEL SECURITY",
        "ALTER TABLE public.audit_exports FORCE ROW LEVEL SECURITY",
        f'REVOKE ALL ON TABLE public.audit_exports FROM app_guild_base, "{base}"',
        "GRANT SELECT, INSERT ON TABLE public.audit_exports TO app_superadmin",
        f'GRANT USAGE ON SCHEMA public TO "{EXPORTER}"',
        f'GRANT SELECT ON TABLE public.audit_exports TO "{EXPORTER}"',
        "GRANT UPDATE (status, finished_at, expires_at)"
        f' ON TABLE public.audit_exports TO "{EXPORTER}"',
        *(
            f'GRANT SELECT ({columns}) ON TABLE public.{table} TO "{EXPORTER}"'
            for table, columns in READS.items()
        ),
        "CREATE POLICY rule_key_writers_0682 ON public.rule_key_writers"
        " FOR INSERT TO CURRENT_USER"
        " WITH CHECK (key = 'audit_export' AND set_by = 'deployment')",
        "INSERT INTO public.rule_key_writers (key, set_by)"
        " VALUES ('audit_export', 'deployment') ON CONFLICT DO NOTHING",
        "DROP POLICY rule_key_writers_0682 ON public.rule_key_writers",
    ):
        op.execute(statement)


def downgrade() -> None:
    # The registry's policies on these tables name the role; the next boot of
    # the release before renders its own.
    for table in READS:
        op.execute(f"DROP POLICY IF EXISTS audit_exporter_read ON public.{table}")
    op.drop_table("audit_exports", schema="public")
    for table, columns in READS.items():
        op.execute(
            f'REVOKE SELECT ({columns}) ON TABLE public.{table} FROM "{EXPORTER}"'
        )
    op.execute(f'REVOKE USAGE ON SCHEMA public FROM "{EXPORTER}"')
