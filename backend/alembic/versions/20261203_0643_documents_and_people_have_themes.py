"""Documents and people have themes

In ``guild_template`` and every ``guild_<id>``, ``files.theme``: a document's
or a spreadsheet's own theme, its colors and fonts, or ``NULL`` for the
community's brand, which every existing file stays on.

In ``public``, ``users.custom_themes``: the themes a person made, empty for
everybody to start with, written by its holder alone through
``PATCH /users/me``.

Revision ID: 20261203_0643
Revises: 20261202_0642
Create Date: 2026-12-03
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

from app.core.config import settings
from app.db.guild_migrations import run_for_each_guild_schema

revision = "20261203_0643"
down_revision = "20261202_0642"
branch_labels = None
depends_on = None


def _write_roles() -> tuple[str, ...]:
    """The floors that write ``public.users`` (see ``20261022_0536``)."""
    return (
        f'"{settings.PLATFORM_ROLE_PREFIX}platform_base"',
        "app_user",
    )


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column(
            "custom_themes",
            JSONB(),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )
    # UPDATE on ``users`` is a column list, so a new column is writable by
    # nobody until it is named; the own-row policies decide whose row.
    for role in _write_roles():
        op.execute(f"GRANT UPDATE (custom_themes) ON TABLE public.users TO {role}")
    run_for_each_guild_schema(op.get_bind(), _apply_upgrade)


def _apply_upgrade() -> None:
    op.add_column("files", sa.Column("theme", JSONB(), nullable=True))


def downgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _apply_downgrade)
    # The grant goes with the column it names.
    op.drop_column("users", "custom_themes")


def _apply_downgrade() -> None:
    op.drop_column("files", "theme")
