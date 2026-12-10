"""billing hears the deployment's accounts

``public.billing_accounts_changed``: a statement that made, removed or moved
the status of accounts, or the deployment's pool getting or changing its cap
on people, put on billing's change log as ``deployment.accounts``, with no
community. The active accounts are counted when billing reads the change, and
served only while the deployment's pool caps people
(``app.services.platform.billing_changes``). A deployment already capped
gets one now, so billing starts with its count. A definer trigger function
owned by ``app_billing_log`` beside the others on its log.

Revision ID: 20261210_0660
Revises: 20261209_0659
Create Date: 2026-12-10
"""

from alembic import op

revision = "20261210_0660"
down_revision = "20261209_0659"
branch_labels = None
depends_on = None

WRITER = "app_billing_log"

_ACCOUNTS_CHANGED = """
CREATE FUNCTION public.billing_accounts_changed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $fn$
BEGIN
    PERFORM public.billing_change_row(NULL, 'deployment.accounts', NULL);
    RETURN NULL;
END $fn$;
"""


def upgrade() -> None:
    writer = f'"{WRITER}"'
    op.execute(_ACCOUNTS_CHANGED)
    # Ownership can only be handed to a role that may create in the schema.
    # Given for the assignment and taken straight back.
    op.execute(f"GRANT CREATE ON SCHEMA public TO {writer}")
    op.execute(f"ALTER FUNCTION public.billing_accounts_changed() OWNER TO {writer}")
    op.execute("REVOKE ALL ON FUNCTION public.billing_accounts_changed() FROM PUBLIC")
    op.execute(f"REVOKE CREATE ON SCHEMA public FROM {writer}")
    op.execute(
        "CREATE TRIGGER billing_accounts_changed"
        " AFTER INSERT OR DELETE OR UPDATE OF status ON public.users"
        " FOR EACH STATEMENT EXECUTE FUNCTION public.billing_accounts_changed()"
    )
    op.execute(
        "CREATE TRIGGER billing_accounts_capped"
        " AFTER INSERT OR UPDATE OF whole_deployment, max_users ON public.pools"
        " FOR EACH ROW WHEN (NEW.whole_deployment AND NEW.max_users IS NOT NULL)"
        " EXECUTE FUNCTION public.billing_accounts_changed()"
    )
    op.execute(
        "SELECT public.billing_change_row(NULL, 'deployment.accounts', NULL)"
        " FROM public.pools WHERE whole_deployment AND max_users IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS billing_accounts_capped ON public.pools")
    op.execute("DROP TRIGGER IF EXISTS billing_accounts_changed ON public.users")
    op.execute("DROP FUNCTION IF EXISTS public.billing_accounts_changed()")
    op.execute("DELETE FROM public.billing_changes WHERE kind = 'deployment.accounts'")
