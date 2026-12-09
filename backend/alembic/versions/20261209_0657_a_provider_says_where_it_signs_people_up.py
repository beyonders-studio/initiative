"""A provider says where it signs people up

``auth_provider_domains`` holds the email domains each provider speaks for;
only on those does its ``email_verified`` prove an address. The list starts
empty. ``auth_providers.listed`` says whether the main sign-in page shows the
provider, and ``allow_jit`` starts off for a new provider. An address taken
with no mail to prove it is marked ``user_emails.unproved``.

Who signs up no longer depends on community creation. Where it was off, sign-up
was closed, so **Let anyone sign up** is turned off. Where sign-up was closed,
providers made no accounts, so each provider's ``allow_jit`` is turned off.
Both tables are policy-bound for this revision's own role, so each write lifts
``FORCE`` and restores it.

Revision ID: 20261209_0657
Revises: 20261208_0656
Create Date: 2026-12-09
"""

from collections.abc import Iterator
from contextlib import contextmanager

import sqlalchemy as sa
from alembic import op

from app.core.config import settings

revision = "20261209_0657"
down_revision = "20261208_0656"
branch_labels = None
depends_on = None

TABLES = ("auth_providers", "platform_rules")

#: Whether a switch was turned off. A missing row is its default, on.
_OFF = (
    "EXISTS (SELECT 1 FROM public.platform_rules WHERE key = '{}' AND enabled IS FALSE)"
)
CREATION_OFF = _OFF.format("community_creation_enabled")
SIGN_UP_OFF = _OFF.format("public_registration_enabled")


@contextmanager
def _unforced() -> Iterator[sa.engine.Connection]:
    """Both tables unforced for this revision's role, forced again after."""
    bind = op.get_bind()
    for table in TABLES:
        bind.exec_driver_sql(f"ALTER TABLE public.{table} NO FORCE ROW LEVEL SECURITY")
    try:
        yield bind
    finally:
        for table in TABLES:
            bind.exec_driver_sql(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")


def upgrade() -> None:
    op.create_table(
        "auth_provider_domains",
        sa.Column("domain", sa.String(253), primary_key=True),
        sa.Column("provider_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["provider_id"], ["auth_providers.id"], ondelete="CASCADE"
        ),
        schema="public",
    )
    op.create_index(
        "ix_auth_provider_domains_provider_id",
        "auth_provider_domains",
        ["provider_id"],
        schema="public",
    )
    base = f"{settings.PLATFORM_ROLE_PREFIX}platform_base"
    for statement in (
        "ALTER TABLE public.auth_provider_domains ENABLE ROW LEVEL SECURITY",
        "ALTER TABLE public.auth_provider_domains FORCE ROW LEVEL SECURITY",
        # The public schema default-grants platform_base + app_guild_base full
        # DML on every new table; only the system engine reads this one.
        f'REVOKE ALL ON TABLE public.auth_provider_domains FROM app_guild_base, "{base}"',
        "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.auth_provider_domains"
        " TO app_admin",
    ):
        op.execute(statement)

    op.add_column(
        "user_emails",
        sa.Column("unproved", sa.Boolean(), nullable=False, server_default="false"),
        schema="public",
    )
    op.add_column(
        "auth_providers",
        sa.Column("listed", sa.Boolean(), nullable=False, server_default="true"),
        schema="public",
    )
    op.alter_column(
        "auth_providers", "allow_jit", server_default=sa.text("false"), schema="public"
    )

    with _unforced() as bind:
        bind.exec_driver_sql(
            "UPDATE public.auth_providers SET allow_jit = false"
            f" WHERE {CREATION_OFF} OR {SIGN_UP_OFF}"
        )
        bind.exec_driver_sql(
            "INSERT INTO public.platform_rules (key, enabled, updated_at)"
            f" SELECT 'public_registration_enabled', false, now() WHERE {CREATION_OFF}"
            " ON CONFLICT (key) DO UPDATE SET enabled = false, updated_at = now()"
        )


def downgrade() -> None:
    # The switches written above read the same under the old rule, which closed
    # sign-up wherever either was off, so they stay.
    op.alter_column(
        "auth_providers", "allow_jit", server_default=sa.text("true"), schema="public"
    )
    op.drop_column("auth_providers", "listed", schema="public")
    op.drop_column("user_emails", "unproved", schema="public")
    op.drop_table("auth_provider_domains", schema="public")
