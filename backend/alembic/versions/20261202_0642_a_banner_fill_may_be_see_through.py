"""A banner fill may be see-through

``guilds.banner``'s fill may be ``#rrggbbaa`` as well as ``#rrggbb``, so a
community's banner color can let its picture show through. A downgrade holds
new fills to ``#rrggbb`` again and leaves the ones already kept.

Revision ID: 20261202_0642
Revises: 20261202_0641
Create Date: 2026-12-02
"""

from alembic import op

revision = "20261202_0642"
down_revision = "20261202_0641"
branch_labels = None
depends_on = None


def _check(color: str, *, valid: bool = True) -> str:
    return (
        "ALTER TABLE public.guilds ADD CONSTRAINT ck_guilds_banner CHECK ("
        "jsonb_typeof(banner) = 'object'"
        " AND (banner - ARRAY['color', 'text_color', 'text_align', 'fade']) = '{}'::jsonb"
        f" AND (banner ->> 'color') ~ '{color}'"
        " AND (banner ->> 'text_color') = ANY (ARRAY['#ffffff', '#000000'])"
        " AND (banner ->> 'text_align') = ANY (ARRAY['center', 'left'])"
        " AND (banner ->> 'fade') = ANY (ARRAY['none', 'weak', 'strong']))"
        + ("" if valid else " NOT VALID")
    )


def upgrade() -> None:
    op.execute("ALTER TABLE public.guilds DROP CONSTRAINT ck_guilds_banner")
    op.execute(_check("^#[0-9a-f]{6}([0-9a-f]{2})?$"))


def downgrade() -> None:
    op.execute("ALTER TABLE public.guilds DROP CONSTRAINT ck_guilds_banner")
    op.execute(_check("^#[0-9a-f]{6}$", valid=False))
