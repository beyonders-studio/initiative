"""An item opens as it was left

Anyone who can edit an item switches it between Editing and Viewing, and a
document or wiki page into Suggesting too. Each person's choice is kept per
item, and an account can open everything in Viewing until it is switched.

* ``users.open_in_viewing`` — the account's setting, off for every account,
  written by its holder through ``PATCH /users/me``.
* ``personal_items.mode`` — in ``guild_template`` and every ``guild_<id>``,
  the mode the person last switched the item to: ``editing``, ``suggesting``
  or ``viewing``. A row holding only a mode is kept, so the CHECK that a row
  holds something counts it.

The downgrade drops both, and the rows that held only a mode.

Revision ID: 20261203_0645
Revises: 20261203_0644
Create Date: 2026-12-03
"""

import sqlalchemy as sa
from alembic import op

from app.core.config import settings
from app.db.guild_migrations import run_for_each_guild_schema

revision = "20261203_0645"
down_revision = "20261203_0644"
branch_labels = None
depends_on = None

#: What a row held before it could hold a mode.
_HELD = (
    "viewed_at, bookmarked_at, subscribed_at, unsubscribed_at, sort_order, remind_at"
)


def _holds_something(columns: str) -> None:
    op.execute(
        "ALTER TABLE personal_items DROP CONSTRAINT ck_personal_items_holds_something"
    )
    op.execute(
        "ALTER TABLE personal_items ADD CONSTRAINT ck_personal_items_holds_something"
        f" CHECK (num_nonnulls({columns}) > 0)"
    )


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column(
            "open_in_viewing", sa.Boolean(), nullable=False, server_default="false"
        ),
    )
    # UPDATE on ``users`` is a column list (0536 says why), and this one is
    # written by its own holder on the platform path.
    for role in (f'"{settings.PLATFORM_ROLE_PREFIX}platform_base"', "app_user"):
        op.execute(f"GRANT UPDATE (open_in_viewing) ON TABLE public.users TO {role}")
    run_for_each_guild_schema(op.get_bind(), _apply_upgrade)


def _apply_upgrade() -> None:
    op.add_column("personal_items", sa.Column("mode", sa.Text(), nullable=True))
    op.execute(
        "ALTER TABLE personal_items ADD CONSTRAINT ck_personal_items_mode"
        " CHECK (mode IN ('editing', 'suggesting', 'viewing'))"
    )
    _holds_something(f"{_HELD}, mode")


def downgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _apply_downgrade)
    op.drop_column("users", "open_in_viewing")


def _apply_downgrade() -> None:
    # Every member's rows, which the table's own row security holds a
    # migration away from.
    op.execute("ALTER TABLE personal_items NO FORCE ROW LEVEL SECURITY")
    op.execute(f"DELETE FROM personal_items WHERE num_nonnulls({_HELD}) = 0")
    op.execute("ALTER TABLE personal_items FORCE ROW LEVEL SECURITY")
    _holds_something(_HELD)
    op.drop_constraint("ck_personal_items_mode", "personal_items")
    op.drop_column("personal_items", "mode")
