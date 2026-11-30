"""credits are one pool for each community

What billing gives a community in credits is on its half of the community,
and what a listing's plug-in may spend credits on, at what rate, is on the
listing:

* ``guild_administration`` gains ``credit_allowance`` (NULL is unlimited) and
  ``extra_credits``. Billing writes them, through a column grant, in the same
  versioned write as the plan.
* ``marketplace_listings.meters`` becomes an object, each meter with its
  credits per unit. Nothing carries over: nobody is billable yet, and the
  next refresh reads the listings' terms again, as it does the platform's
  own meters, kept in ``marketplace_registry_status.platform_meters``.
* ``plugin_usage`` goes, with its trigger and the function the trigger
  called: a community's spending is recorded in its own schema now.
* ``public.billing_credit_usage``: the month's totals for one spender, put on
  billing's change log as ``credit.usage``. A definer function owned by
  ``app_billing_log`` beside ``billing_change_row``, called by the trigger on
  each community's ``credit_spends`` as the system engine records a spend
  there, routed to the community.

Revision ID: 20261130_0631
Revises: 20261130_0630
Create Date: 2026-11-30
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.core.config import settings

revision = "20261130_0631"
down_revision = "20261130_0630"
branch_labels = None
depends_on = None

LISTINGS = "marketplace_listings"
TERMS_CHECK_NAME = "ck_marketplace_listings_package_terms"
TERMS_CHECK = (
    "(access IS NULL AND NOT mandatory AND meters = '{}'::jsonb)"
    " OR (access = 'entitled' AND NOT mandatory AND meters = '{}'::jsonb)"
    " OR (access = 'open' AND mandatory)"
)
OLD_TERMS_CHECK = (
    "(access IS NULL AND NOT mandatory AND cardinality(meters) = 0)"
    " OR (access = 'entitled' AND NOT mandatory AND cardinality(meters) = 0)"
    " OR (access = 'open' AND mandatory)"
)
CREDITS_CHECK = "credit_allowance >= 0 AND extra_credits >= 0"
WRITER = "app_billing_log"

_CREDIT_USAGE = """
CREATE OR REPLACE FUNCTION public.billing_credit_usage(
    p_spender text, p_period text, p_credits bigint, p_units jsonb
) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $fn$
DECLARE
    v_guild integer := NULLIF(current_setting('app.current_guild_id', true), '')::integer;
BEGIN
    -- Recorded by the system engine, routed to the community whose spend it
    -- is, as it writes the spend.
    IF v_guild IS NULL
       OR NOT EXISTS (SELECT 1 FROM pg_roles r
                       WHERE r.rolname = session_user AND r.rolbypassrls)
       OR NULLIF(current_setting('app.current_user_id', true), '') IS NOT NULL
       OR NULLIF(current_setting('app.current_install_id', true), '') IS NOT NULL
    THEN
        RAISE EXCEPTION 'credit usage is recorded by the system engine'
            USING ERRCODE = '42501';
    END IF;
    PERFORM public.billing_change_row(
        v_guild, 'credit.usage',
        jsonb_build_object('spender', p_spender, 'period', p_period,
                           'credits', p_credits, 'units', p_units));
END $fn$;
"""

_CREDIT_USAGE_SIGNATURE = "billing_credit_usage(text, text, bigint, jsonb)"

# What 20261021_0532 made for plugin_usage, for the downgrade.
_USAGE = """
CREATE OR REPLACE FUNCTION public.billing_usage_changed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $fn$
BEGIN
    IF TG_OP = 'UPDATE' AND OLD.quantity = NEW.quantity THEN
        RETURN NULL;
    END IF;
    PERFORM public.billing_change_row(
        NEW.guild_id, 'plugin.usage',
        jsonb_build_object('listing_uid', NEW.listing_uid, 'meter', NEW.meter,
                           'period', NEW.period, 'quantity', NEW.quantity));
    RETURN NULL;
END $fn$;
"""


def _billing_role() -> str:
    return f'"{settings.PLATFORM_ROLE_PREFIX}initiative_billing"'


def _own(signature: str) -> None:
    """Hand a function to the change log's writer, and take it from everyone
    else. Ownership can only go to a role that may create in the schema, so
    that is given for the assignment and taken straight back."""
    writer = f'"{WRITER}"'
    op.execute(f"GRANT {writer} TO CURRENT_USER WITH INHERIT TRUE, SET TRUE")
    op.execute(f"GRANT CREATE ON SCHEMA public TO {writer}")
    op.execute(f"ALTER FUNCTION public.{signature} OWNER TO {writer}")
    op.execute(f"REVOKE CREATE ON SCHEMA public FROM {writer}")
    op.execute(f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC")


def upgrade() -> None:
    # --- what billing gives ----------------------------------------------------
    op.execute(
        "ALTER TABLE public.guild_administration"
        " ADD COLUMN credit_allowance bigint,"
        " ADD COLUMN extra_credits bigint NOT NULL DEFAULT 0"
    )
    op.create_check_constraint(
        "ck_guild_administration_credits", "guild_administration", CREDITS_CHECK
    )
    op.execute(
        "GRANT UPDATE (credit_allowance, extra_credits)"
        f" ON public.guild_administration TO {_billing_role()}"
    )

    # --- a listing's rates -----------------------------------------------------
    op.drop_constraint(TERMS_CHECK_NAME, LISTINGS)
    op.execute(f"ALTER TABLE public.{LISTINGS} ALTER COLUMN meters DROP DEFAULT")
    op.execute(
        f"ALTER TABLE public.{LISTINGS}"
        " ALTER COLUMN meters TYPE jsonb USING '{}'::jsonb"
    )
    op.execute(
        f"ALTER TABLE public.{LISTINGS} ALTER COLUMN meters SET DEFAULT '{{}}'::jsonb"
    )
    op.create_check_constraint(TERMS_CHECK_NAME, LISTINGS, TERMS_CHECK)

    # --- the platform's own meters, and the terms read again -------------------
    op.add_column(
        "marketplace_registry_status",
        sa.Column("platform_meters", postgresql.JSONB(), nullable=True),
    )
    op.execute(
        "ALTER TABLE public.marketplace_registry_status NO FORCE ROW LEVEL SECURITY"
    )
    try:
        op.execute(
            "UPDATE public.marketplace_registry_status SET snapshot_version = NULL"
        )
    finally:
        op.execute(
            "ALTER TABLE public.marketplace_registry_status FORCE ROW LEVEL SECURITY"
        )

    # --- usage reported by plug-ins --------------------------------------------
    op.execute("DROP TRIGGER IF EXISTS billing_plugin_usage ON public.plugin_usage")
    op.execute("DROP FUNCTION IF EXISTS public.billing_usage_changed()")
    op.drop_table("plugin_usage")

    # --- a community's spending, on billing's change log -----------------------
    op.execute(_CREDIT_USAGE)
    _own(_CREDIT_USAGE_SIGNATURE)
    # Every community's role reaches it through the floor it inherits; the
    # function itself admits only the system engine.
    op.execute(
        f"GRANT EXECUTE ON FUNCTION public.{_CREDIT_USAGE_SIGNATURE} TO app_guild_base"
    )


def downgrade() -> None:
    op.execute(f"DROP FUNCTION IF EXISTS public.{_CREDIT_USAGE_SIGNATURE}")

    op.create_table(
        "plugin_usage",
        sa.Column("guild_id", sa.Integer(), nullable=False),
        sa.Column("listing_uid", sa.String(14), nullable=False),
        sa.Column("meter", sa.String(64), nullable=False),
        sa.Column("period", sa.String(7), nullable=False),
        sa.Column("quantity", sa.BigInteger(), nullable=False),
        sa.Column("as_of", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["guild_id"], ["guilds.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("guild_id", "listing_uid", "meter", "period"),
        sa.CheckConstraint("quantity >= 0", name="ck_plugin_usage_quantity"),
        sa.CheckConstraint(
            "period ~ '^[0-9]{4}-(0[1-9]|1[0-2])$'", name="ck_plugin_usage_period"
        ),
        sa.CheckConstraint(
            "meter ~ '^[a-z][a-z0-9_]{0,63}$'", name="ck_plugin_usage_meter"
        ),
    )
    base = f'"{settings.PLATFORM_ROLE_PREFIX}platform_base"'
    for statement in (
        "ALTER TABLE public.plugin_usage ENABLE ROW LEVEL SECURITY",
        "ALTER TABLE public.plugin_usage FORCE ROW LEVEL SECURITY",
        f"REVOKE ALL ON TABLE public.plugin_usage FROM app_guild_base, {base}",
        "GRANT SELECT, INSERT, UPDATE ON TABLE public.plugin_usage TO app_admin",
    ):
        op.execute(statement)
    op.execute(_USAGE)
    _own("billing_usage_changed()")
    op.execute(
        "CREATE TRIGGER billing_plugin_usage"
        " AFTER INSERT OR UPDATE OF quantity ON public.plugin_usage FOR EACH ROW"
        " EXECUTE FUNCTION public.billing_usage_changed()"
    )

    op.drop_column("marketplace_registry_status", "platform_meters")

    op.drop_constraint(TERMS_CHECK_NAME, LISTINGS)
    op.execute(f"ALTER TABLE public.{LISTINGS} ALTER COLUMN meters DROP DEFAULT")
    op.execute(
        f"ALTER TABLE public.{LISTINGS}"
        " ALTER COLUMN meters TYPE text[] USING '{}'::text[]"
    )
    op.execute(f"ALTER TABLE public.{LISTINGS} ALTER COLUMN meters SET DEFAULT '{{}}'")
    op.create_check_constraint(TERMS_CHECK_NAME, LISTINGS, OLD_TERMS_CHECK)

    op.execute(
        "REVOKE UPDATE (credit_allowance, extra_credits)"
        f" ON public.guild_administration FROM {_billing_role()}"
    )
    op.drop_constraint("ck_guild_administration_credits", "guild_administration")
    op.execute(
        "ALTER TABLE public.guild_administration"
        " DROP COLUMN credit_allowance, DROP COLUMN extra_credits"
    )
