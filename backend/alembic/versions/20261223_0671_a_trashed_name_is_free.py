"""A trashed tag or initiative lets go of its name

In ``guild_template`` and every ``guild_<id>``, a tag or initiative already in
the trash parks its name behind ``~`` and its id, as one trashed from now on
does (``app.db.frozen.RELEASED_NAMES``), so a new one may take the name. A held
tag keeps its name: held content does not change.

Revision ID: 20261223_0671
Revises: 20261218_0670
Create Date: 2026-12-23
"""

from collections.abc import Callable

from alembic import op
from sqlalchemy import text

from app.db.guild_migrations import run_for_each_guild_schema

revision = "20261223_0671"
down_revision = "20261218_0670"
branch_labels = None
depends_on = None


def _park(table: str, parked: Callable[[str], str], where: str = "") -> None:
    """Park the names of ``table``'s trashed rows, ``parked`` spelling a row's
    parked name. Its row security and its row guards and change log are held
    for it: the rows are in the trash, and nothing a subscriber reads changes.
    A row whose parked name is already taken, which only typing it could do,
    keeps its name."""
    bind = op.get_bind()
    forced = bind.execute(
        text("SELECT relforcerowsecurity FROM pg_class WHERE oid = to_regclass(:t)"),
        {"t": table},
    ).scalar()
    if forced:
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} DISABLE TRIGGER USER")
    op.execute(
        f"UPDATE {table} SET name = {parked(table)}"
        f" WHERE {table}.deleted_at IS NOT NULL{where}"
        f" AND NOT EXISTS (SELECT 1 FROM {table} other"
        f" WHERE lower(other.name) = lower({parked(table)}))"
    )
    op.execute(f"ALTER TABLE {table} ENABLE TRIGGER USER")
    if forced:
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def _park_both() -> None:
    _park(
        "tags",
        # A tag's name holds 100 characters; the cut keeps room for the id.
        lambda t: f"left({t}.name, 100 - length('~' || {t}.id)) || '~' || {t}.id",
        " AND tags.held_at IS NULL",
    )
    _park("initiatives", lambda t: f"{t}.name || '~' || {t}.id")


def upgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _park_both)


def downgrade() -> None:
    # Parked names stay parked: taking them back could meet a live row that
    # has the name since.
    pass
