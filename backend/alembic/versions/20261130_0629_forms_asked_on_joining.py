"""Forms asked on joining

In ``guild_template`` and every ``guild_<id>``:

* ``initiatives.join_form_id`` — the community form somebody answers to join
  the initiative, never beside auto-join; and
  ``initiative_join_requests.response_id``, the answer a request carries.
* ``guild_settings.entry_form_id``, ``entry_form_window_hours`` and
  ``entry_form_set_at`` — the community form a newcomer answers on joining,
  how long they have, and since when it is asked.

The membership policy's approval check, and the policies that read a join
request's answer, are rendered at start from the registries.

The downgrade removes the role key for answering join requests, with its
row security unforced and user triggers held, both restored in the same
transaction. It then drops the approval check, the policies and triggers that
read what goes, and the columns.

Revision ID: 20261130_0629
Revises: 20261130_0628
Create Date: 2026-11-30
"""

import sqlalchemy as sa
from alembic import op

from app.db.guild_migrations import run_for_each_guild_schema

revision = "20261130_0629"
down_revision = "20261130_0628"
branch_labels = None
depends_on = None

#: The rule keys answering join requests brought: the role permission, and
#: the community's member-role default for it.
_RULE_KEYS = (
    "join_requests_resolve",
    "initiative_role.member.join_requests_resolve",
)

#: The policies and triggers that read one column of a table.
_READERS = """
    SELECT 'POLICY', p.polname, p.polrelid::regclass::text
    FROM pg_depend d JOIN pg_policy p ON p.oid = d.objid
    JOIN pg_attribute a ON a.attrelid = d.refobjid AND a.attnum = d.refobjsubid
    WHERE d.classid = 'pg_policy'::regclass AND d.refobjid = to_regclass(:t)
      AND a.attname = :c
    UNION
    SELECT 'TRIGGER', g.tgname, g.tgrelid::regclass::text
    FROM pg_depend d JOIN pg_trigger g ON g.oid = d.objid
    JOIN pg_attribute a ON a.attrelid = d.refobjid AND a.attnum = d.refobjsubid
    WHERE d.classid = 'pg_trigger'::regclass AND NOT g.tgisinternal
      AND d.refobjid = to_regclass(:t) AND a.attname = :c
"""


def upgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _apply_upgrade)


def _apply_upgrade() -> None:
    op.add_column("initiatives", sa.Column("join_form_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        "initiatives_join_form_id_fkey",
        "initiatives",
        "forms",
        ["join_form_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_check_constraint(
        "ck_initiatives_auto_join_form",
        "initiatives",
        "(NOT auto_join) OR join_form_id IS NULL",
    )
    op.add_column(
        "guild_settings", sa.Column("entry_form_id", sa.Integer(), nullable=True)
    )
    op.add_column(
        "guild_settings",
        sa.Column(
            "entry_form_window_hours",
            sa.Integer(),
            server_default="24",
            nullable=False,
        ),
    )
    op.add_column(
        "guild_settings",
        sa.Column("entry_form_set_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_foreign_key(
        "guild_settings_entry_form_id_fkey",
        "guild_settings",
        "forms",
        ["entry_form_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column(
        "initiative_join_requests",
        sa.Column("response_id", sa.Integer(), nullable=True),
    )
    op.create_foreign_key(
        "initiative_join_requests_response_id_fkey",
        "initiative_join_requests",
        "form_responses",
        ["response_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _apply_downgrade)


def _drop_readers(table: str, column: str) -> None:
    """Drop the policies and triggers that read ``column`` of ``table``. A
    start renders the ones the build has again."""
    bind = op.get_bind()
    for what, name, on in bind.execute(
        sa.text(_READERS), {"t": table, "c": column}
    ).all():
        bind.exec_driver_sql(f'DROP {what} IF EXISTS "{name}" ON {on}')


def _apply_downgrade() -> None:
    bind = op.get_bind()
    forced = bind.execute(
        sa.text(
            "SELECT relforcerowsecurity FROM pg_class"
            " WHERE oid = to_regclass('initiative_rules')"
        )
    ).scalar()
    if forced:
        bind.exec_driver_sql("ALTER TABLE initiative_rules NO FORCE ROW LEVEL SECURITY")
    bind.exec_driver_sql("ALTER TABLE initiative_rules DISABLE TRIGGER USER")
    keys = ", ".join(f"'{key}'" for key in _RULE_KEYS)
    bind.exec_driver_sql(f"DELETE FROM initiative_rules WHERE key IN ({keys})")
    bind.exec_driver_sql("ALTER TABLE initiative_rules ENABLE TRIGGER USER")
    if forced:
        bind.exec_driver_sql("ALTER TABLE initiative_rules FORCE ROW LEVEL SECURITY")
    # The approval check the membership policy calls; a start renders the
    # policy the build has again.
    op.execute(
        "DROP FUNCTION IF EXISTS join_approved(integer, integer, integer) CASCADE"
    )
    for table, column in (
        ("initiative_join_requests", "response_id"),
        ("initiatives", "join_form_id"),
        ("guild_settings", "entry_form_id"),
    ):
        _drop_readers(table, column)
    op.drop_constraint("ck_initiatives_auto_join_form", "initiatives", type_="check")
    op.drop_column("initiative_join_requests", "response_id")
    op.drop_column("initiatives", "join_form_id")
    for column in ("entry_form_id", "entry_form_window_hours", "entry_form_set_at"):
        op.drop_column("guild_settings", column)
