"""billing says who may open it

* ``public.billing_access``: whether billing lets a person open its app,
  beside what their platform capabilities open, written by billing alone
  (``people/sync``) at a version. A person reads their own row.
* ``billing_changes.guild_id`` may be empty, for a change about a person
  rather than a community.
* ``public.billing_user_changed``: a person's platform role or account status
  moved, put on billing's change log as ``user.billing_access``, so billing
  ends the sessions they opened with what they held before. A definer trigger
  function owned by ``app_billing_log`` beside the others on its log.

Revision ID: 20261209_0658
Revises: 20261209_0657
Create Date: 2026-12-09
"""

import sqlalchemy as sa
from alembic import op

from app.core.config import settings

revision = "20261209_0658"
down_revision = "20261209_0657"
branch_labels = None
depends_on = None

WRITER = "app_billing_log"

_USER_CHANGED = """
CREATE FUNCTION public.billing_user_changed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $fn$
BEGIN
    PERFORM public.billing_change_row(
        NULL, 'user.billing_access', jsonb_build_object('user_id', NEW.id));
    RETURN NULL;
END $fn$;
"""


def _role(name: str) -> str:
    return f'"{settings.PLATFORM_ROLE_PREFIX}{name}"'


def upgrade() -> None:
    op.create_table(
        "billing_access",
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("opens_billing", sa.Boolean(), nullable=False),
        sa.Column("billing_version", sa.BigInteger(), nullable=False),
        schema="public",
    )
    op.execute("ALTER TABLE public.billing_access ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.billing_access FORCE ROW LEVEL SECURITY")
    # The schema default gives the routed floors DML on a new table; billing
    # writes this one, and a person reads their own row.
    op.execute(
        "REVOKE ALL ON TABLE public.billing_access"
        f" FROM PUBLIC, app_guild_base, {_role('platform_base')}, app_user"
    )
    op.execute(
        "GRANT SELECT ON TABLE public.billing_access"
        f" TO app_admin, {_role('platform_base')}, {_role('platform_base_ro')}"
    )
    op.execute(
        "GRANT SELECT, INSERT, UPDATE ON TABLE public.billing_access"
        f" TO {_role('initiative_billing')}"
    )

    op.alter_column("billing_changes", "guild_id", nullable=True, schema="public")
    writer = f'"{WRITER}"'
    op.execute(_USER_CHANGED)
    # Ownership can only be handed to a role that may create in the schema.
    # Given for the assignment and taken straight back.
    op.execute(f"GRANT CREATE ON SCHEMA public TO {writer}")
    op.execute(f"ALTER FUNCTION public.billing_user_changed() OWNER TO {writer}")
    op.execute("REVOKE ALL ON FUNCTION public.billing_user_changed() FROM PUBLIC")
    op.execute(f"REVOKE CREATE ON SCHEMA public FROM {writer}")
    op.execute(
        "CREATE TRIGGER billing_user_changed AFTER UPDATE OF role, status"
        " ON public.users FOR EACH ROW"
        " WHEN (OLD.role IS DISTINCT FROM NEW.role"
        " OR OLD.status IS DISTINCT FROM NEW.status)"
        " EXECUTE FUNCTION public.billing_user_changed()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS billing_user_changed ON public.users")
    op.execute("DROP FUNCTION IF EXISTS public.billing_user_changed()")
    op.execute("DELETE FROM public.billing_changes WHERE guild_id IS NULL")
    op.alter_column("billing_changes", "guild_id", nullable=False, schema="public")
    op.drop_table("billing_access", schema="public")
