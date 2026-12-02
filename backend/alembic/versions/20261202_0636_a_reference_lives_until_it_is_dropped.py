"""a reference lives until it is dropped

``public.identity_refs.retired_at`` goes. Nothing replaces a reference: a party
stops knowing somebody when the rows naming them are dropped (an erased
plug-in, a purged community, an erased account), so a row names its entity for
as long as it exists. The one-live-reference unique index is restated without
its ``WHERE``, and the index the retired-row sweep read goes.

The install's minting policy names the column, so it is dropped here and
rendered again at start from ``SHARED_TABLE_REGISTRY``.

The downgrade gives the column back, empty, with both indexes as they were.

Revision ID: 20261202_0636
Revises: 20261201_0635
Create Date: 2026-12-02
"""

from alembic import op

revision = "20261202_0636"
down_revision = "20261201_0635"
branch_labels = None
depends_on = None

_LIVE_COLUMNS = "entity_type, entity_id, purpose, sector_guild_id, sector_plugin"


def upgrade() -> None:
    op.execute(
        "DROP POLICY IF EXISTS install_mints_in_its_sector ON public.identity_refs"
    )
    op.execute("ALTER TABLE public.identity_refs NO FORCE ROW LEVEL SECURITY")
    op.execute("DELETE FROM public.identity_refs WHERE retired_at IS NOT NULL")
    op.execute("ALTER TABLE public.identity_refs FORCE ROW LEVEL SECURITY")
    op.execute("DROP INDEX IF EXISTS public.ix_identity_refs_retired_at")
    op.execute("DROP INDEX IF EXISTS public.ix_identity_refs_live")
    op.execute(
        f"CREATE UNIQUE INDEX ix_identity_refs_live ON public.identity_refs"
        f" ({_LIVE_COLUMNS}) NULLS NOT DISTINCT"
    )
    op.execute("ALTER TABLE public.identity_refs DROP COLUMN retired_at")


def downgrade() -> None:
    op.execute("ALTER TABLE public.identity_refs ADD COLUMN retired_at timestamptz")
    op.execute("DROP INDEX IF EXISTS public.ix_identity_refs_live")
    op.execute(
        f"CREATE UNIQUE INDEX ix_identity_refs_live ON public.identity_refs"
        f" ({_LIVE_COLUMNS}) NULLS NOT DISTINCT WHERE retired_at IS NULL"
    )
    op.execute(
        "CREATE INDEX ix_identity_refs_retired_at ON public.identity_refs (retired_at)"
    )
