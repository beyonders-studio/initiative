"""A tool holds properties of its own

In ``guild_template`` and every ``guild_<id>``, ``properties`` takes ``own``:
a tool's own property, whose one value is on the tool itself rather than on
the items inside it. Every property today is a field of a tool's items or of
a collection's files, so each is ``false``. A name is once among a tool's
properties and once among its own, so the index that keeps it so takes
``own``. Which kinds may own one is the community's, rendered at boot
(``ck_properties_owner``, FROM_REGISTRY).

The downgrade removes every tool's own properties with their values, which the
old shape has no place for.

Revision ID: 20261226_0680
Revises: 20261226_0679
Create Date: 2026-12-26
"""

from collections.abc import Iterator
from contextlib import contextmanager

import sqlalchemy as sa
from alembic import op

from app.db.guild_migrations import run_for_each_guild_schema

revision = "20261226_0680"
down_revision = "20261226_0679"
branch_labels = None
depends_on = None


def _name_index(*columns: str) -> None:
    op.execute("DROP INDEX IF EXISTS ix_properties_owner_lower_name")
    op.execute(
        "CREATE UNIQUE INDEX ix_properties_owner_lower_name"
        f" ON properties ({', '.join(columns)}, lower((name)::text))"
        " WHERE owner IS NOT NULL"
    )


@contextmanager
def _unforced(*tables: str) -> Iterator[None]:
    """Row security lifted from ``tables`` and their triggers held, for the
    statements inside; each put back as it was."""
    bind = op.get_bind()
    forced = [
        table
        for table in tables
        if bind.execute(
            sa.text(
                "SELECT relforcerowsecurity FROM pg_class WHERE oid = to_regclass(:t)"
            ),
            {"t": table},
        ).scalar()
    ]
    for table in forced:
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    for table in tables:
        op.execute(f"ALTER TABLE {table} DISABLE TRIGGER USER")
    yield
    for table in tables:
        op.execute(f"ALTER TABLE {table} ENABLE TRIGGER USER")
    for table in forced:
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def _apply_upgrade() -> None:
    op.execute(
        "ALTER TABLE properties"
        " ADD COLUMN IF NOT EXISTS own boolean NOT NULL DEFAULT false"
    )
    _name_index("owner", "owner_id", "own")


def _apply_downgrade() -> None:
    with _unforced("properties", "property_values"):
        op.execute(
            "DELETE FROM property_values WHERE property_id IN"
            " (SELECT id FROM properties WHERE own)"
        )
        op.execute("DELETE FROM properties WHERE own")
    _name_index("owner", "owner_id")
    # The rendered policies on the values read the column; the next boot
    # renders them again from the registry as it then stands. The boot's
    # owner check reads it too, so it goes with it.
    for command in ("select", "insert", "update", "delete"):
        op.execute(
            f"DROP POLICY IF EXISTS initiative_member_{command} ON property_values"
        )
    op.execute("ALTER TABLE properties DROP COLUMN own")


def upgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _apply_upgrade)


def downgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _apply_downgrade)
