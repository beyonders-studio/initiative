"""An initiative pins its tools

The sidebar's list of an initiative's tools becomes the initiative's own, the
same for everyone in it. In ``guild_template`` and every ``guild_<id>``:

* ``initiative_pins`` — one row per tool pinned to its initiative's sidebar,
  by kind and id. Its row security, its CHECK on the kinds it names, and the
  trigger on each tool's table that pins a new tool and unpins a moved one are
  rendered at start (``app.db.pins``).
* Every project that is not a template is pinned, so the sidebar lists what it
  listed before, in each reader's own order as it did.
* ``personal_items`` — a reader keeps an order of their own for every tool's
  list, not only projects': the CHECK that held ``sort_order`` to projects
  goes, and a start renders the one that holds it to tools.
* ``initiative_rules`` — each initiative pins its new projects: its
  ``projects_pinned`` row, on. The CHECK on the keys a rule holds admits it
  here, and a start renders it whole.
* ``projects.pinned_at`` goes: a project's pin is its row in
  ``initiative_pins``.

The downgrade removes the auto-pin rows, the triggers, the table and its
function, and gives ``projects`` its column back, empty.

Revision ID: 20261201_0635
Revises: 20261201_0634
Create Date: 2026-12-01
"""

import sqlalchemy as sa
from alembic import op

from app.db.guild_migrations import run_for_each_guild_schema

revision = "20261201_0635"
down_revision = "20261201_0634"
branch_labels = None
depends_on = None

#: The built-in tools' auto-pin keys, as they stand here.
_BUILT_IN_PIN_KEYS = (
    "projects_pinned",
    "files_pinned",
    "calendars_pinned",
    "dashboards_pinned",
    "posts_pinned",
    "wikis_pinned",
    "contacts_pinned",
    "forms_pinned",
)
_PIN_KEYS = ", ".join(f"'{key}'" for key in _BUILT_IN_PIN_KEYS)


def _held(tables: str | tuple[str, ...], *statements: str) -> None:
    """Run ``statements`` with each of ``tables`` (every one they read or
    write) unforced and its user triggers held, all restored after. Passed
    over where this schema lacks one of them."""
    bind = op.get_bind()
    names = (tables,) if isinstance(tables, str) else tables
    forced = {
        table: bind.execute(
            sa.text(
                "SELECT relforcerowsecurity FROM pg_class WHERE oid = to_regclass(:t)"
            ),
            {"t": table},
        ).scalar()
        for table in names
    }
    if None in forced.values():
        return
    for table, force in forced.items():
        if force:
            bind.exec_driver_sql(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        bind.exec_driver_sql(f"ALTER TABLE {table} DISABLE TRIGGER USER")
    for statement in statements:
        bind.exec_driver_sql(statement)
    for table, force in forced.items():
        bind.exec_driver_sql(f"ALTER TABLE {table} ENABLE TRIGGER USER")
        if force:
            bind.exec_driver_sql(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def _rule_check() -> str | None:
    """The keys ``initiative_rules`` holds now, as its CHECK says."""
    definition = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conrelid = to_regclass('initiative_rules') "
                "AND conname = 'ck_initiative_rules_key'"
            )
        )
        .scalar()
    )
    if definition is None:
        return None
    return definition.removesuffix(" NOT VALID").removeprefix("CHECK ")


def upgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _apply_upgrade)


def _apply_upgrade() -> None:
    op.create_table(
        "initiative_pins",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("initiative_id", sa.Integer(), nullable=False),
        sa.Column("entity_type", sa.Text(), nullable=False),
        sa.Column("entity_id", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["initiative_id"], ["initiatives.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "entity_type", "entity_id", name="uq_initiative_pins_entity"
        ),
    )
    op.create_index(
        "ix_initiative_pins_initiative_id", "initiative_pins", ["initiative_id"]
    )
    _held(
        "projects",
        "INSERT INTO initiative_pins (initiative_id, entity_type, entity_id)"
        " SELECT initiative_id, 'project', id"
        " FROM projects WHERE NOT is_template AND initiative_id IS NOT NULL",
    )
    op.execute(
        "ALTER TABLE personal_items"
        " DROP CONSTRAINT IF EXISTS ck_personal_items_sort_order_project"
    )
    check = _rule_check()
    if check is not None:
        op.execute(
            "ALTER TABLE initiative_rules DROP CONSTRAINT ck_initiative_rules_key"
        )
        op.execute(
            "ALTER TABLE initiative_rules ADD CONSTRAINT ck_initiative_rules_key"
            f" CHECK (({check}) OR (install_id IS NULL"
            " AND initiative_id IS NOT NULL AND initiative_role_id IS NULL"
            " AND key = 'projects_pinned'))"
        )
    # Every initiative, private ones included: the read of ``initiatives`` is
    # held to its row security too, which a migration has no standing for.
    _held(
        ("initiative_rules", "initiatives"),
        "INSERT INTO initiative_rules (initiative_id, key, enabled)"
        " SELECT id, 'projects_pinned', true FROM initiatives"
        " ON CONFLICT ON CONSTRAINT uq_initiative_rules_subject DO NOTHING",
    )
    op.drop_column("projects", "pinned_at")


def downgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _apply_downgrade)
    op.execute("DROP FUNCTION IF EXISTS public.fn_pin_what_it_creates()")


def _apply_downgrade() -> None:
    _held(
        "personal_items",
        "UPDATE personal_items SET sort_order = NULL"
        " WHERE sort_order IS NOT NULL AND entity_type <> 'project'",
        "DELETE FROM personal_items WHERE num_nonnulls(viewed_at, bookmarked_at,"
        " subscribed_at, unsubscribed_at, sort_order, remind_at) = 0",
    )
    op.execute(
        "ALTER TABLE personal_items"
        " DROP CONSTRAINT IF EXISTS ck_personal_items_sort_order_tool"
    )
    op.add_column(
        "projects",
        sa.Column("pinned_at", sa.DateTime(timezone=True), nullable=True),
    )
    _held(
        "initiative_rules",
        "DELETE FROM initiative_rules"
        " WHERE initiative_role_id IS NULL AND install_id IS NULL"
        f" AND (key IN ({_PIN_KEYS}) OR key LIKE '%:pinned')",
    )
    # The trigger on each tool's table, the built-in ones and any tool
    # plug-in's, by the function it calls.
    triggers = op.get_bind().execute(
        sa.text(
            "SELECT t.tgname, c.relname FROM pg_trigger t"
            " JOIN pg_class c ON c.oid = t.tgrelid"
            " JOIN pg_namespace n ON n.oid = c.relnamespace"
            " WHERE n.nspname = current_schema()"
            " AND t.tgfoid = to_regprocedure('public.fn_pin_what_it_creates()')"
        )
    )
    for name, table in triggers.all():
        op.execute(f'DROP TRIGGER IF EXISTS "{name}" ON "{table}"')
    op.drop_table("initiative_pins")
