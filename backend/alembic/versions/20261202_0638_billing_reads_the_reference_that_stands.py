"""billing reads the reference that stands

``public.billing_change_row`` read a community's billing reference among the
rows whose ``retired_at`` was unset. 20261202_0637 dropped that column, so the
function is restated without it, as 20261031_0574 wrote it otherwise.

The downgrade restores the filter; 20261202_0637's downgrade gives the column
back.

Revision ID: 20261202_0638
Revises: 20261202_0637
Create Date: 2026-12-02
"""

from alembic import op

revision = "20261202_0638"
down_revision = "20261202_0637"
branch_labels = None
depends_on = None


def _change_row(live: str) -> str:
    return f"""
CREATE OR REPLACE FUNCTION public.billing_change_row(
    p_guild integer, p_kind text, p_data jsonb
) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $fn$
DECLARE v_ref text;
BEGIN
    IF NOT public.billing_managed() THEN
        RETURN;
    END IF;
    -- The community's billing reference, while it has one: a purge removes
    -- the references after the row, and this is the last chance to read it.
    SELECT ref INTO v_ref FROM public.identity_refs
     WHERE entity_type = 'guild' AND entity_id = p_guild AND purpose = 'billing'
       AND sector_guild_id IS NULL AND sector_plugin IS NULL{live};
    INSERT INTO public.billing_changes (xid, guild_id, kind, community_ref, data)
    VALUES ((pg_current_xact_id()::text)::bigint, p_guild, p_kind, v_ref,
            coalesce(p_data, '{{}}'::jsonb));
    PERFORM pg_notify('billing_changes', '');
END $fn$;
"""


def upgrade() -> None:
    op.execute(_change_row(""))


def downgrade() -> None:
    op.execute(_change_row("\n       AND retired_at IS NULL"))
