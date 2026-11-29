"""a community may have dashboards

A dashboard may belong to the whole community rather than to one initiative,
held by the community dashboards plug-in: ``dashboards.initiative_id`` takes
NULL. Such a dashboard always answers as its viewer, so ``ck_dashboards_view_mode``
also requires an initiative for the ``initiative`` mode.

The policies, and the CHECKs that list an admin surface, are rendered at start
from the registries, so ``community_dashboards`` needs nothing here.

The downgrade removes the community's own dashboards, the rows that name one of
them by kind, the ``community_dashboards`` surface from custom roles and the
plug-in that held them, in ``guild_template`` and every ``guild_<id>``, each
table's row security unforced and its user triggers held, both restored in the
same transaction. It then restores the constraint and the column.

Revision ID: 20261129_0622
Revises: 20261120_0621
Create Date: 2026-11-29
"""

import sqlalchemy as sa
from alembic import op

from app.db.guild_migrations import run_for_each_guild_schema

revision = "20261129_0622"
down_revision = "20261120_0621"
branch_labels = None
depends_on = None


_MODE = "view_mode IN ('individual', 'initiative')"
_MODE_NEEDS_INITIATIVE = (
    f"{_MODE} AND (view_mode = 'individual' OR initiative_id IS NOT NULL)"
)

_SURFACE = "community_dashboards"

#: Every table naming a row by ``(kind, id)``, as each spells the pair.
_NAMED_BY_KIND = (
    ("relationships", "source_type", "source_id"),
    ("relationships", "target_type", "target_id"),
    ("resource_grants", "resource_type", "resource_id"),
    ("share_requests", "resource_type", "resource_id"),
    ("guest_invite_grants", "resource_type", "resource_id"),
    ("search_entries", "entity_type", "entity_id"),
    ("personal_items", "entity_type", "entity_id"),
    ("engagement_levels", "entity_type", "entity_id"),
    ("metadata_values", "entity_type", "entity_id"),
    ("batched_notices", "target_type", "target_id"),
    ("content_holds", "target_type", "target_id"),
    ("moderation_reports", "target_type", "target_id"),
    ("moderation_actions", "target_type", "target_id"),
    ("comments", "subject_type", "subject_id"),
    ("reactions", "target_type", "target_id"),
    ("webhook_refs", "entity_type", "entity_id"),
)


def upgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _apply_upgrade)


def _apply_upgrade() -> None:
    op.alter_column(
        "dashboards", "initiative_id", existing_type=sa.Integer(), nullable=True
    )
    op.drop_constraint("ck_dashboards_view_mode", "dashboards", type_="check")
    op.create_check_constraint(
        "ck_dashboards_view_mode", "dashboards", _MODE_NEEDS_INITIATIVE
    )


def downgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _apply_downgrade)


def _held(table: str, *statements: str) -> None:
    """Run ``statements`` on ``table`` with its row security unforced and its
    user triggers held, both restored after. A table this schema lacks is
    passed over."""
    bind = op.get_bind()
    forced = bind.execute(
        sa.text("SELECT relforcerowsecurity FROM pg_class WHERE oid = to_regclass(:t)"),
        {"t": table},
    ).scalar()
    if forced is None:
        return
    if forced:
        bind.exec_driver_sql(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    bind.exec_driver_sql(f"ALTER TABLE {table} DISABLE TRIGGER USER")
    for statement in statements:
        bind.exec_driver_sql(statement)
    bind.exec_driver_sql(f"ALTER TABLE {table} ENABLE TRIGGER USER")
    if forced:
        bind.exec_driver_sql(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def _community_dashboards() -> list[int]:
    """The ids of the dashboards that belong to no initiative, read with the
    table's row security unforced: the policies key on a request this
    migration has none of."""
    bind = op.get_bind()
    bind.exec_driver_sql("ALTER TABLE dashboards NO FORCE ROW LEVEL SECURITY")
    ids = list(
        bind.execute(
            sa.text("SELECT id FROM dashboards WHERE initiative_id IS NULL")
        ).scalars()
    )
    bind.exec_driver_sql("ALTER TABLE dashboards FORCE ROW LEVEL SECURITY")
    return ids


def _apply_downgrade() -> None:
    ids = ", ".join(str(int(one)) for one in _community_dashboards())
    if ids:
        for table, kind, ident in _NAMED_BY_KIND:
            _held(
                table,
                f"DELETE FROM {table} WHERE {kind} = 'dashboard'"
                f" AND {ident} IN ({ids})",
            )
    _held(
        "custom_roles",
        f"UPDATE custom_roles SET surfaces = array_remove(surfaces, '{_SURFACE}')"
        f" WHERE '{_SURFACE}' = ANY (surfaces)",
    )
    _held(
        "guild_plugins",
        "DELETE FROM guild_plugins WHERE definition ->> 'plugin_kind' = 'tool_instance'"
        " AND definition ->> 'tool' = 'dashboard'",
    )
    _held("dashboards", "DELETE FROM dashboards WHERE initiative_id IS NULL")
    op.drop_constraint("ck_dashboards_view_mode", "dashboards", type_="check")
    op.create_check_constraint("ck_dashboards_view_mode", "dashboards", _MODE)
    op.alter_column(
        "dashboards", "initiative_id", existing_type=sa.Integer(), nullable=False
    )
