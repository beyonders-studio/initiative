"""credits are counted to a tenth

Every amount of credits a community keeps is exact to one decimal place:

* In ``guild_template`` and every ``guild_<id>``, ``credit_spends``
  (``credits``, ``from_allowance``, ``from_extras``, ``uncovered``) and
  ``credits`` (``allowance_used``, ``extras_used``) become ``numeric(20, 1)``.
  Each amount already there keeps its value. The trigger that writes them, and
  the function that adds up the month's totals by spender, are rendered at
  start (``app.db.credits``); the totals' old whole-credit function goes.
* ``public.billing_credit_usage`` takes the month's total as a numeric, so
  ``credit.usage`` carries it exactly.

The downgrade rounds each amount to the nearest whole credit and adds each
spender's total for the period up again from its spends.

Revision ID: 20261201_0634
Revises: 20261130_0633
Create Date: 2026-12-01
"""

import sqlalchemy as sa
from alembic import op

from app.db.guild_migrations import run_for_each_guild_schema

revision = "20261201_0634"
down_revision = "20261130_0633"
branch_labels = None
depends_on = None

#: The amounts that become exact to a tenth, by table.
AMOUNTS = {
    "credit_spends": ("credits", "from_allowance", "from_extras", "uncovered"),
    "credits": ("allowance_used", "extras_used"),
}
TENTHS = sa.Numeric(precision=20, scale=1)
WRITER = "app_billing_log"

#: Each spender's total for the period ``credits`` holds, from its spends.
WHOLE_TOTALS = """
UPDATE credits c
   SET spent = (
       SELECT COALESCE(jsonb_object_agg(e.key, jsonb_set(e.value, '{credits}',
                  to_jsonb(COALESCE((SELECT sum(s.credits) FROM credit_spends s
                                      WHERE s.spender = e.key
                                        AND s.period = c.period), 0)))),
              '{}'::jsonb)
         FROM jsonb_each(c.spent) e)
"""


def _credit_usage(amount: str) -> str:
    return f"""
CREATE FUNCTION public.billing_credit_usage(
    p_spender text, p_period text, p_credits {amount}, p_units jsonb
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


def _replace_credit_usage(old: str, new: str) -> None:
    """Make the change-log function take the month's total as ``new``, owned
    by the change log's writer as before. Ownership can only go to a role that
    may create in the schema, so that is given for the assignment and taken
    straight back."""
    signature = f"billing_credit_usage(text, text, {new}, jsonb)"
    writer = f'"{WRITER}"'
    op.execute(
        f"DROP FUNCTION IF EXISTS public.billing_credit_usage(text, text, {old}, jsonb)"
    )
    op.execute(_credit_usage(new))
    op.execute(f"GRANT {writer} TO CURRENT_USER WITH INHERIT TRUE, SET TRUE")
    op.execute(f"GRANT CREATE ON SCHEMA public TO {writer}")
    op.execute(f"ALTER FUNCTION public.{signature} OWNER TO {writer}")
    op.execute(f"REVOKE CREATE ON SCHEMA public FROM {writer}")
    op.execute(f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC")
    # Every community's role reaches it through the floor it inherits; the
    # function itself admits only the system engine.
    op.execute(f"GRANT EXECUTE ON FUNCTION public.{signature} TO app_guild_base")


def upgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _apply_upgrade)
    op.execute(
        "DROP FUNCTION IF EXISTS public.fn_credit_totals(jsonb, bigint, jsonb, jsonb)"
    )
    _replace_credit_usage("bigint", "numeric")


def _apply_upgrade() -> None:
    for table, columns in AMOUNTS.items():
        with op.batch_alter_table(table, schema=None) as batch_op:
            for column in columns:
                batch_op.alter_column(
                    column,
                    existing_type=sa.BIGINT(),
                    type_=TENTHS,
                    existing_nullable=False,
                )


def downgrade() -> None:
    _replace_credit_usage("numeric", "bigint")
    op.execute(
        "DROP FUNCTION IF EXISTS public.fn_credit_totals(jsonb, numeric, jsonb, jsonb)"
    )
    run_for_each_guild_schema(op.get_bind(), _apply_downgrade)


def _apply_downgrade() -> None:
    for table, columns in AMOUNTS.items():
        with op.batch_alter_table(table, schema=None) as batch_op:
            for column in columns:
                batch_op.alter_column(
                    column,
                    existing_type=TENTHS,
                    type_=sa.BIGINT(),
                    existing_nullable=False,
                )
    # The totals are written with the table's row security unforced, then
    # restored.
    forced = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT relforcerowsecurity FROM pg_class"
                " WHERE oid = to_regclass('credits')"
            )
        )
        .scalar()
    )
    if forced:
        op.execute("ALTER TABLE credits NO FORCE ROW LEVEL SECURITY")
    op.execute(WHOLE_TOTALS)
    if forced:
        op.execute("ALTER TABLE credits FORCE ROW LEVEL SECURITY")
