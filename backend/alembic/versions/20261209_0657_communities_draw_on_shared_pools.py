"""communities draw on shared pools

Billing may share what a deployment holds among its communities, and each
community is kept to its share as it is kept to its own caps:

* ``public.pools``: storage, people and monthly credits that communities draw
  on, written by billing alone (``pools/sync``): its reference, the version
  billing holds it at and its caps, NULL for none. At most one is the whole
  deployment's, which every community draws on.
* ``guild_administration.pool_id``: the pool a community draws on, written by
  billing beside its plan. A pool's removal leaves its communities in none.
* ``guild_administration.storage_bytes``, ``credits_period`` and
  ``credits_used``: what each community stores, and what it has drawn from its
  monthly allowance this period, so a pool's use is the sum of its
  communities'. ``public.fn_community_usage``, the trigger on each community's
  ``uploads``, ``pending_uploads`` and ``credits``, keeps them; each
  community's are counted here once, under the triggers' locks. They are not
  the plan, so ``public.guild_plan_follows_billing`` leaves them to it.
* ``public.pool_credits_left``: what a community's pools leave of their
  monthly credits this period, read by the trigger on its ``credit_spends`` as
  the system engine records a spend there, routed to the community, and by the
  system engine reading where its credits stand. A community in the trash
  draws on no pool.

Both functions are definer functions owned by the NOLOGIN role
``app_usage_writer``, which reads the pools and each community's status and
writes just the usage columns.

Revision ID: 20261209_0657
Revises: 20261208_0656
Create Date: 2026-12-09
"""

import sqlalchemy as sa
from alembic import op

from app.core.config import settings
from app.db.guild_migrations import guild_schema_names

revision = "20261209_0657"
down_revision = "20261208_0656"
branch_labels = None
depends_on = None

WRITER = "app_usage_writer"
#: What a file arriving in pieces counts while it arrives: the purposes whose
#: uploads are kept (``app.services.resumable.STORED_PURPOSES``).
STORED_PURPOSES = "('file', 'atlassian_export')"
#: The uploads the app makes of the community's own, which count for nothing
#: (``app.services.tenant.attachments.THUMBNAIL_PREFIX``).
THUMBNAILS = "'thumbnail-%'"
#: ``app.db.advisory_locks.LockNamespace.POOL_CREDITS``.
POOL_CREDITS_LOCK = 1346589252

_WRITER_GRANTS = (
    "GRANT SELECT ON TABLE public.pools TO {r}",
    "GRANT SELECT (guild_id, pool_id, storage_bytes, credits_period, credits_used),"
    " UPDATE (storage_bytes, credits_period, credits_used)"
    " ON TABLE public.guild_administration TO {r}",
    # A community in the trash draws on no pool.
    "GRANT SELECT (id, status) ON TABLE public.guilds TO {r}",
)
#: The writer's policies, declared in SHARED_TABLE_REGISTRY and applied at
#: boot. Named here only so a downgrade drops them.
_WRITER_POLICIES = (
    ("guild_administration", "usage_guild_administration_select"),
    ("guild_administration", "usage_guild_administration_update"),
    ("guilds", "usage_guilds_read"),
)

_USAGE_FN = f"""
CREATE FUNCTION public.fn_community_usage() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $fn$
DECLARE
    v_guild integer;
    v_delta bigint := 0;
BEGIN
    IF TG_TABLE_SCHEMA !~ '^guild_[0-9]+$' THEN
        RETURN NULL;
    END IF;
    v_guild := substr(TG_TABLE_SCHEMA, 7)::integer;
    IF TG_TABLE_NAME = 'credits' THEN
        UPDATE public.guild_administration
           SET credits_period = NEW.period, credits_used = NEW.allowance_used
         WHERE guild_id = v_guild;
        RETURN NULL;
    END IF;
    IF TG_TABLE_NAME = 'uploads' THEN
        IF TG_OP <> 'INSERT' AND OLD.filename NOT LIKE {THUMBNAILS} THEN
            v_delta := v_delta - OLD.size_bytes;
        END IF;
        IF TG_OP <> 'DELETE' AND NEW.filename NOT LIKE {THUMBNAILS} THEN
            v_delta := v_delta + NEW.size_bytes;
        END IF;
    ELSIF TG_TABLE_NAME = 'pending_uploads' THEN
        IF TG_OP <> 'INSERT' AND OLD.purpose IN {STORED_PURPOSES} THEN
            v_delta := v_delta - OLD.length;
        END IF;
        IF TG_OP <> 'DELETE' AND NEW.purpose IN {STORED_PURPOSES} THEN
            v_delta := v_delta + NEW.length;
        END IF;
    END IF;
    IF v_delta <> 0 THEN
        UPDATE public.guild_administration
           SET storage_bytes = storage_bytes + v_delta
         WHERE guild_id = v_guild;
    END IF;
    RETURN NULL;
END $fn$;
"""

_CREDITS_LEFT_FN = f"""
CREATE FUNCTION public.pool_credits_left(p_period text) RETURNS numeric
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $fn$
DECLARE
    v_guild integer := NULLIF(current_setting('app.current_guild_id', true), '')::integer;
    v_pool record;
    v_used numeric;
    v_left numeric;
BEGIN
    -- Read by the system engine, routed to the community whose spend it is,
    -- as it writes the spend.
    IF v_guild IS NULL
       OR NOT EXISTS (SELECT 1 FROM pg_roles r
                       WHERE r.rolname = session_user AND r.rolbypassrls)
       OR NULLIF(current_setting('app.current_user_id', true), '') IS NOT NULL
       OR NULLIF(current_setting('app.current_install_id', true), '') IS NOT NULL
    THEN
        RAISE EXCEPTION 'credits are drawn by the system engine'
            USING ERRCODE = '42501';
    END IF;
    FOR v_pool IN
        SELECT p.id, p.whole_deployment, p.monthly_credits
          FROM public.pools p
         WHERE p.monthly_credits IS NOT NULL
           AND (p.whole_deployment
                OR p.id = (SELECT a.pool_id FROM public.guild_administration a
                            WHERE a.guild_id = v_guild))
         ORDER BY p.id
    LOOP
        -- One spend at a time per pool, read after the wait.
        PERFORM pg_advisory_xact_lock({POOL_CREDITS_LOCK}, v_pool.id);
        SELECT COALESCE(sum(a.credits_used), 0) INTO v_used
          FROM public.guild_administration a
          JOIN public.guilds g ON g.id = a.guild_id
         WHERE a.credits_period = p_period
           AND g.status <> 'deleted'
           AND (v_pool.whole_deployment OR a.pool_id = v_pool.id);
        v_left := least(v_left, greatest(v_pool.monthly_credits - v_used, 0));
    END LOOP;
    RETURN v_left;
END $fn$;
"""

_FUNCTIONS = ("fn_community_usage()", "pool_credits_left(text)")


def _plan_follows_billing(held: str) -> str:
    """While billing manages plans, only billing changes ``held`` of a
    community's administration row."""
    billing = f"{settings.PLATFORM_ROLE_PREFIX}initiative_billing"
    return f"""
CREATE OR REPLACE FUNCTION public.guild_plan_follows_billing() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    IF current_user = '{billing}' OR NOT public.billing_managed() THEN
        RETURN NEW;
    END IF;
    IF {held.format(row="NEW")} IS DISTINCT FROM {held.format(row="OLD")} THEN
        RAISE EXCEPTION 'COMMUNITY_PLAN_SET_BY_BILLING'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END
$$;
"""


#: All of the row but what the community uses.
_PLAN = "(to_jsonb({row}) - ARRAY['storage_bytes', 'credits_period', 'credits_used'])"
#: All of the row.
_WHOLE_ROW = "to_jsonb({row})"

#: Each community's triggers, as ``app.db.community_usage`` renders them.
_TRIGGERS = (
    ("uploads", "INSERT OR UPDATE OF filename, size_bytes OR DELETE"),
    ("pending_uploads", "INSERT OR UPDATE OF purpose, length OR DELETE"),
    ("credits", "INSERT OR UPDATE OF period, allowance_used"),
)

_RECOUNT = f"""
UPDATE public.guild_administration
   SET storage_bytes =
         (SELECT COALESCE(sum(u.size_bytes), 0) FROM {{s}}.uploads u
           WHERE u.filename NOT LIKE {THUMBNAILS})
       + (SELECT COALESCE(sum(p.length), 0) FROM {{s}}.pending_uploads p
           WHERE p.purpose IN {STORED_PURPOSES}),
       credits_period = (SELECT c.period FROM {{s}}.credits c WHERE c.id = 1),
       credits_used = COALESCE(
         (SELECT c.allowance_used FROM {{s}}.credits c WHERE c.id = 1), 0)
 WHERE guild_id = {{guild_id}}
"""


def _billing_role() -> str:
    return f'"{settings.PLATFORM_ROLE_PREFIX}initiative_billing"'


def _forced(table: str) -> bool:
    return bool(
        op.get_bind()
        .execute(
            sa.text(
                "SELECT relforcerowsecurity FROM pg_class WHERE oid = to_regclass(:t)"
            ),
            {"t": table},
        )
        .scalar()
    )


def _unforced(tables: list[str]) -> list[str]:
    """Lift row security's hold on the owner for each of ``tables`` that has
    it, and return those, for their FORCE to be restored."""
    lifted = [table for table in tables if _forced(table)]
    for table in lifted:
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    return lifted


def _restore(tables: list[str]) -> None:
    for table in tables:
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def upgrade() -> None:
    op.create_table(
        "pools",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("ref", sa.String(64), nullable=False, unique=True),
        sa.Column(
            "whole_deployment",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("billing_version", sa.BigInteger(), nullable=False),
        sa.Column("max_storage_bytes", sa.BigInteger(), nullable=True),
        sa.Column("max_users", sa.Integer(), nullable=True),
        sa.Column("monthly_credits", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            "max_storage_bytes >= 0 AND max_users >= 1 AND monthly_credits >= 0",
            name="ck_pools_caps",
        ),
        schema="public",
    )
    op.create_index(
        "uq_pools_whole_deployment",
        "pools",
        ["whole_deployment"],
        unique=True,
        schema="public",
        postgresql_where=sa.text("whole_deployment"),
    )
    op.execute("ALTER TABLE public.pools ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.pools FORCE ROW LEVEL SECURITY")
    # The schema default gives the routed floors DML on a new table; this one
    # is billing's to write and the system engine's to read.
    base = f'"{settings.PLATFORM_ROLE_PREFIX}platform_base"'
    op.execute(
        f"REVOKE ALL ON TABLE public.pools FROM PUBLIC, app_guild_base, {base}, app_user"
    )
    op.execute("GRANT SELECT ON TABLE public.pools TO app_admin")
    op.execute(
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.pools TO {_billing_role()}"
    )
    op.execute(f"GRANT USAGE ON SEQUENCE public.pools_id_seq TO {_billing_role()}")

    op.add_column(
        "guild_administration",
        sa.Column(
            "pool_id",
            sa.Integer(),
            sa.ForeignKey("pools.id", ondelete="SET NULL"),
            nullable=True,
        ),
        schema="public",
    )
    op.create_index(
        "ix_guild_administration_pool_id",
        "guild_administration",
        ["pool_id"],
        schema="public",
    )
    op.add_column(
        "guild_administration",
        sa.Column("storage_bytes", sa.BigInteger(), nullable=False, server_default="0"),
        schema="public",
    )
    op.add_column(
        "guild_administration",
        sa.Column("credits_period", sa.String(7), nullable=True),
        schema="public",
    )
    op.add_column(
        "guild_administration",
        sa.Column(
            "credits_used",
            sa.Numeric(precision=20, scale=1),
            nullable=False,
            server_default="0",
        ),
        schema="public",
    )
    op.execute(
        "GRANT SELECT (pool_id), UPDATE (pool_id)"
        f" ON public.guild_administration TO {_billing_role()}"
    )
    op.execute(_plan_follows_billing(_PLAN))

    writer = f'"{WRITER}"'
    op.execute(
        f"""
        DO $$ BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{WRITER}') THEN
                CREATE ROLE {writer} NOLOGIN;
            END IF;
        END $$;
        """
    )
    # Migrations run as ``app_provisioner``, not as a superuser, and handing
    # an object to a role means being able to become it.
    op.execute(f"GRANT {writer} TO CURRENT_USER WITH INHERIT TRUE, SET TRUE")
    op.execute(f"GRANT USAGE ON SCHEMA public TO {writer}")
    for grant in _WRITER_GRANTS:
        op.execute(grant.format(r=writer))
    op.execute(_USAGE_FN)
    op.execute(_CREDITS_LEFT_FN)
    # Ownership can only be handed to a role that may create in the schema.
    # Given for the assignment and taken straight back.
    op.execute(f"GRANT CREATE ON SCHEMA public TO {writer}")
    for signature in _FUNCTIONS:
        op.execute(f"ALTER FUNCTION public.{signature} OWNER TO {writer}")
        op.execute(f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC")
    op.execute(f"REVOKE CREATE ON SCHEMA public FROM {writer}")
    # Every community's role reaches it through the floor it inherits, the
    # read-only one's too; the function itself admits only the system engine.
    op.execute(
        "GRANT EXECUTE ON FUNCTION public.pool_credits_left(text)"
        " TO app_guild_base, app_guild_base_ro"
    )

    # Each community's triggers, then its count: a write the count misses
    # waits on the trigger's lock, and the trigger counts it.
    lifted = _unforced(["public.guild_administration"])
    for schema in guild_schema_names(op.get_bind()):
        if schema == "guild_template":
            continue
        guild_id = int(schema.removeprefix("guild_"))
        quoted = f'"{schema}"'
        for table, events in _TRIGGERS:
            op.execute(
                f"CREATE OR REPLACE TRIGGER tr_community_usage AFTER {events}"
                f" ON {quoted}.{table} FOR EACH ROW"
                " EXECUTE FUNCTION public.fn_community_usage()"
            )
        counted = _unforced([f"{quoted}.{table}" for table, _ in _TRIGGERS])
        op.execute(_RECOUNT.format(s=quoted, guild_id=guild_id))
        _restore(counted)
    _restore(lifted)


def downgrade() -> None:
    for schema in guild_schema_names(op.get_bind()):
        if schema == "guild_template":
            continue
        for table, _events in _TRIGGERS:
            op.execute(
                f'DROP TRIGGER IF EXISTS tr_community_usage ON "{schema}".{table}'
            )
    for signature in _FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS public.{signature}")
    for table, policy in _WRITER_POLICIES:
        op.execute(f"DROP POLICY IF EXISTS {policy} ON public.{table}")
    op.execute(f'REVOKE SELECT (id, status) ON TABLE public.guilds FROM "{WRITER}"')
    op.execute(f'REVOKE USAGE ON SCHEMA public FROM "{WRITER}"')
    op.execute(_plan_follows_billing(_WHOLE_ROW))
    op.drop_column("guild_administration", "credits_used", schema="public")
    op.drop_column("guild_administration", "credits_period", schema="public")
    op.drop_column("guild_administration", "storage_bytes", schema="public")
    op.drop_index(
        "ix_guild_administration_pool_id",
        table_name="guild_administration",
        schema="public",
    )
    op.drop_column("guild_administration", "pool_id", schema="public")
    op.drop_table("pools", schema="public")
