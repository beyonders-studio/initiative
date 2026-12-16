"""a beta plug-in opens to every community

- ``plugin_service_registrations.beta_everywhere``: the owner opened a beta
  plug-in to every community of this deployment, in place of the ones on its
  list. Nothing to backfill: a beta plug-in reaches its list until they do. A
  member's and an installed plug-in's standing read it, and so does the
  billing change log's writer, so their roles may.
- ``public.billing_plugin_status`` counts no install of such a plug-in as out
  of reach.
- It moving is announced on ``plugin_states`` at commit, as the reach itself
  is, so every process's snapshot follows.

Revision ID: 20261215_0664
Revises: 20261214_0663
Create Date: 2026-12-15
"""

import sqlalchemy as sa
from alembic import op

revision = "20261215_0664"
down_revision = "20261214_0663"
branch_labels = None
depends_on = None

REGISTRATIONS = "plugin_service_registrations"
#: The billing change log's writer (migration 20261021_0532).
WRITER = '"app_billing_log"'
READERS = f"plugin_install_base, app_guild_base, app_guild_base_ro, {WRITER}"


def _plugin_status(listed_only: str) -> str:
    """``public.billing_plugin_status`` as 20261115_0610 wrote it, a beta
    registration ``r`` held to its list where ``listed_only`` holds."""
    return f"""
CREATE OR REPLACE FUNCTION public.billing_plugin_status(
    p_guild integer, p_install integer
) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $fn$
DECLARE v record;
BEGIN
    IF NOT public.billing_managed() THEN
        RETURN;
    END IF;
    SELECT i.listing_uid, i.status,
           i.suspended_at IS NOT NULL OR EXISTS (
               SELECT 1 FROM public.plugin_service_registrations r
                WHERE r.listing_uid = i.listing_uid
                  AND (r.suspended_at IS NOT NULL OR (
                       (r.availability = 'operations'
                        AND i.guild_id IS DISTINCT FROM (
                            SELECT s.operations_guild_id
                              FROM public.app_settings s WHERE s.id = 1))
                       OR (r.availability = 'beta'{listed_only} AND NOT EXISTS (
                           SELECT 1 FROM public.plugin_beta_communities b
                            WHERE b.listing_uid = r.listing_uid
                              AND b.community_id = i.guild_id))))
           ) AS suspended
      INTO v
      FROM public.plugin_installs i
     WHERE i.guild_id = p_guild AND i.install_id = p_install;
    IF NOT FOUND THEN
        RETURN;
    END IF;
    PERFORM public.billing_change_row(
        p_guild, 'plugin.status',
        jsonb_build_object('listing_uid', v.listing_uid, 'status', v.status,
                           'suspended', v.suspended));
END $fn$;
"""


#: The columns whose move is announced, as 20261211_0662 left them.
_ANNOUNCED = (
    "suspended_at",
    "availability",
    "platform_connections",
    "running_version_id",
)


def _registration_trigger(columns: tuple[str, ...]) -> None:
    moved = " OR ".join(f"OLD.{name} IS DISTINCT FROM NEW.{name}" for name in columns)
    op.execute(
        "DROP TRIGGER IF EXISTS plugin_registration_state_notify"
        f" ON public.{REGISTRATIONS}"
    )
    op.execute(
        "CREATE TRIGGER plugin_registration_state_notify"
        f" AFTER UPDATE OF {', '.join(columns)} ON public.{REGISTRATIONS}"
        f" FOR EACH ROW WHEN ({moved})"
        " EXECUTE FUNCTION public.plugin_state_notify()"
    )


def upgrade() -> None:
    op.add_column(
        REGISTRATIONS,
        sa.Column(
            "beta_everywhere", sa.Boolean(), server_default="false", nullable=False
        ),
    )
    op.execute(f"GRANT SELECT (beta_everywhere) ON public.{REGISTRATIONS} TO {READERS}")
    op.execute(_plugin_status(" AND NOT r.beta_everywhere"))
    _registration_trigger((*_ANNOUNCED, "beta_everywhere"))


def downgrade() -> None:
    _registration_trigger(_ANNOUNCED)
    op.execute(_plugin_status(""))
    # Its column grants go with it.
    op.drop_column(REGISTRATIONS, "beta_everywhere")
