"""A community says who joined or left it

``public.capture_membership()``, a definer trigger function on
``public.guild_memberships``: a member arriving in a community, or leaving it,
is written into that community's ``event_outbox`` as ``communities.updated``
with ``changed`` ``members`` and ``member_added`` or ``member_removed``, naming
them in ``person_user_id``. The roster is a platform table, which the capture
triggers inside each guild schema cannot see; this is its writer.

A guest is not a member: a guest arriving or leaving writes nothing, and a
guest made a member has joined. A community already closed (``deleted``,
which a purge sets before it clears the roster) writes nothing, nor does one
whose schema does not exist yet (its founder is seated before it is built).

The function is owned by the NOLOGIN role ``app_membership_log``, which holds
what it needs and nothing else: a community's id and status, and inserting
the columns it writes into each community's log, granted here in every guild
schema and by provisioning in every schema made after
(``schema_provisioning._grant_statements``). Its read policy on ``guilds`` is
declared in ``SHARED_TABLE_REGISTRY`` and applied at boot.

Revision ID: 20261203_0646
Revises: 20261203_0645
Create Date: 2026-12-03
"""

from alembic import op

from app.db.guild_migrations import run_for_each_guild_schema

revision = "20261203_0646"
down_revision = "20261203_0645"
branch_labels = None
depends_on = None

WRITER = "app_membership_log"

_WRITER_GRANTS = ("GRANT SELECT (id, status) ON TABLE public.guilds TO {r}",)

#: The writer's read policy, declared in SHARED_TABLE_REGISTRY and applied at
#: boot. Named here only so a downgrade drops it before the grants.
_WRITER_POLICIES = (("guilds", "membership_log_read"),)

#: What the function writes into a community's log; the rest take defaults.
_OUTBOX_COLUMNS = (
    "txn_id, occurred_at, actor_user_id, actor_install_id, initiative_id, "
    "resource_type, resource_id, action, changed, person_user_id"
)

_FUNCTION = """
CREATE OR REPLACE FUNCTION public.capture_membership() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $fn$
DECLARE
    v_row    record;
    v_label  text := 'member_added';
    v_schema text;
BEGIN
    -- Each trigger's WHEN has already said a member came or went.
    IF TG_OP = 'DELETE' THEN
        v_row := OLD;
        v_label := 'member_removed';
    ELSE
        v_row := NEW;
        -- A member made a guest has left the membership.
        IF TG_OP = 'UPDATE' AND NEW.guest_until IS NOT NULL THEN
            v_label := 'member_removed';
        END IF;
    END IF;

    -- A community closed, or going in this transaction, tells nobody.
    IF NOT EXISTS (
        SELECT 1 FROM public.guilds
         WHERE id = v_row.guild_id AND status <> 'deleted'
    ) THEN
        RETURN NULL;
    END IF;

    -- Its founder is seated before its schema is built.
    v_schema := 'guild_' || v_row.guild_id;
    IF NOT EXISTS (
        SELECT 1 FROM pg_catalog.pg_class c
          JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
         WHERE n.nspname = v_schema AND c.relname = 'event_outbox'
    ) THEN
        RETURN NULL;
    END IF;

    EXECUTE format(
        'INSERT INTO %I.event_outbox ('
        '  txn_id, occurred_at, actor_user_id, actor_install_id, initiative_id,'
        '  resource_type, resource_id, action, changed, person_user_id'
        ') VALUES (txid_current(), now(), $1, $2, NULL,'
        '  ''communities'', $3, ''updated'', $4, $5)',
        v_schema
    ) USING
        NULLIF(current_setting('app.current_user_id'::text, true), ''::text)::integer,
        NULLIF(current_setting('app.current_install_id'::text, true), ''::text)::integer,
        v_row.guild_id,
        ARRAY['members', v_label],
        v_row.user_id;

    -- The same wake-up the capture trigger sends: a hint, delivered at commit,
    -- on which the webhook sweep runs. The insert arms no backstop timer, as
    -- no write outside a routed session does (public.arm_timer); the daily
    -- reconcile is the backstop.
    PERFORM pg_notify('event_outbox', v_schema || ':' || txid_current());
    RETURN NULL;
END $fn$;
"""

_TRIGGERS = (
    (
        "capture_membership_insert",
        "AFTER INSERT ON public.guild_memberships FOR EACH ROW"
        " WHEN (NEW.guest_until IS NULL)",
    ),
    (
        "capture_membership_delete",
        "AFTER DELETE ON public.guild_memberships FOR EACH ROW"
        " WHEN (OLD.guest_until IS NULL)",
    ),
    (
        "capture_membership_update",
        "AFTER UPDATE OF guest_until ON public.guild_memberships FOR EACH ROW"
        " WHEN ((OLD.guest_until IS NULL) <> (NEW.guest_until IS NULL))",
    ),
)


def _grant_in_schema() -> None:
    op.execute(
        "DO $$ BEGIN EXECUTE format("
        f"'GRANT USAGE ON SCHEMA %I TO {WRITER}', current_schema()); END $$"
    )
    op.execute(f"GRANT INSERT ({_OUTBOX_COLUMNS}) ON TABLE event_outbox TO {WRITER}")
    op.execute(f"GRANT USAGE ON SEQUENCE event_outbox_id_seq TO {WRITER}")


def _revoke_in_schema() -> None:
    op.execute(f"REVOKE ALL ON TABLE event_outbox FROM {WRITER}")
    op.execute(f"REVOKE ALL ON SEQUENCE event_outbox_id_seq FROM {WRITER}")
    op.execute(
        "DO $$ BEGIN EXECUTE format("
        f"'REVOKE USAGE ON SCHEMA %I FROM {WRITER}', current_schema()); END $$"
    )


def upgrade() -> None:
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
    # Migrations run as ``app_provisioner``, and handing an object to a role
    # means being able to become it (the 0532 pattern).
    op.execute(f"GRANT {writer} TO CURRENT_USER WITH INHERIT TRUE, SET TRUE")
    op.execute(f"GRANT USAGE ON SCHEMA public TO {writer}")
    for grant in _WRITER_GRANTS:
        op.execute(grant.format(r=writer))
    run_for_each_guild_schema(op.get_bind(), _grant_in_schema)

    op.execute(_FUNCTION)
    # Ownership can only be handed to a role that may create in the schema.
    # Given for the assignment and taken straight back.
    op.execute(f"GRANT CREATE ON SCHEMA public TO {writer}")
    op.execute(f"ALTER FUNCTION public.capture_membership() OWNER TO {writer}")
    op.execute("REVOKE ALL ON FUNCTION public.capture_membership() FROM PUBLIC")
    op.execute(f"REVOKE CREATE ON SCHEMA public FROM {writer}")

    for name, when in _TRIGGERS:
        op.execute(
            f"CREATE TRIGGER {name} {when} EXECUTE FUNCTION public.capture_membership()"
        )


def downgrade() -> None:
    for name, _when in _TRIGGERS:
        op.execute(f"DROP TRIGGER IF EXISTS {name} ON public.guild_memberships")
    op.execute("DROP FUNCTION IF EXISTS public.capture_membership()")
    for table, policy in _WRITER_POLICIES:
        op.execute(f"DROP POLICY IF EXISTS {policy} ON public.{table}")
    for grant in _WRITER_GRANTS:
        op.execute(
            grant.format(r=f'"{WRITER}"')
            .replace("GRANT ", "REVOKE ", 1)
            .replace(" TO ", " FROM ")
        )
    run_for_each_guild_schema(op.get_bind(), _revoke_in_schema)
