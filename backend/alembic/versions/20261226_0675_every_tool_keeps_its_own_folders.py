"""Every tool keeps its own folders

In ``guild_template`` and every ``guild_<id>``:

* ``folders.tool`` — the tool a folder is of, one of those that have folders.
  Every folder there is Files' own. A folder is in one of its own tool.
* ``folder_items`` — the folder a tool's row is in, keyed by the tool and the
  row, so a row is in one folder at most. It takes the place of
  ``folder_files``, whose rows move here.

A file's history that says which folder it was in names the new table.

The downgrade keeps the folders of files, and drops every other tool's.

Revision ID: 20261226_0675
Revises: 20261224_0674
Create Date: 2026-12-26
"""

import sqlalchemy as sa
from alembic import op

from app.db.guild_migrations import run_for_each_guild_schema

revision = "20261226_0675"
down_revision = "20261224_0674"
branch_labels = None
depends_on = None

_TOOLS = "'project', 'file', 'dashboard', 'wiki', 'contact', 'form'"


def _unforced(table: str, *statements: str) -> None:
    """Run ``statements`` on ``table``, whose policies bind this revision's own
    role and admit it to nothing."""
    op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    for statement in statements:
        op.execute(statement)
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def upgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _apply_upgrade)


def _apply_upgrade() -> None:
    # The default fills the rows that are there without a write to them.
    op.add_column(
        "folders",
        sa.Column("tool", sa.String(length=32), server_default="file", nullable=False),
    )
    op.alter_column("folders", "tool", server_default=None)
    op.create_check_constraint("ck_folders_tool", "folders", f"tool IN ({_TOOLS})")
    op.create_unique_constraint(
        "uq_folders_place", "folders", ["id", "tool", "initiative_id"]
    )
    op.create_table(
        "folder_items",
        sa.Column("tool", sa.String(length=32), nullable=False),
        sa.Column("item_id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("folder_id", sa.Integer(), nullable=False),
        sa.Column("initiative_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["folder_id", "tool", "initiative_id"],
            ["folders.id", "folders.tool", "folders.initiative_id"],
            name="fk_folder_items_folder",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("tool", "item_id"),
    )
    op.create_index("ix_folder_items_folder_id", "folder_items", ["folder_id"])
    op.create_index("ix_folder_items_initiative_id", "folder_items", ["initiative_id"])
    op.execute("ALTER TABLE folder_files NO FORCE ROW LEVEL SECURITY")
    # The key each row's folder is held to is checked as the tables' owner.
    _unforced(
        "folders",
        "INSERT INTO folder_items (tool, item_id, folder_id, initiative_id)"
        " SELECT 'file', file_id, folder_id, initiative_id FROM folder_files",
    )
    op.drop_table("folder_files")
    op.drop_constraint("fk_folders_parent", "folders", type_="foreignkey")
    op.drop_constraint("uq_folders_id_initiative", "folders", type_="unique")
    op.create_foreign_key(
        "fk_folders_parent",
        "folders",
        "folders",
        ["parent_id", "tool", "initiative_id"],
        ["id", "tool", "initiative_id"],
        ondelete="CASCADE",
    )
    _unforced(
        "revisions",
        "UPDATE revisions SET source = 'folder_items', source_row ="
        " (source_row - 'file_id') || jsonb_build_object("
        "'tool', 'file', 'item_id', source_row -> 'file_id')"
        " WHERE source = 'folder_files'",
    )


def downgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _apply_downgrade)


def _apply_downgrade() -> None:
    _unforced(
        "revisions",
        "DELETE FROM revisions"
        " WHERE source = 'folder_items' AND source_row ->> 'tool' <> 'file'",
        "UPDATE revisions SET source = 'folder_files', source_row ="
        " (source_row - 'item_id' - 'tool') || jsonb_build_object("
        "'file_id', source_row -> 'item_id')"
        " WHERE source = 'folder_items'",
    )
    op.create_unique_constraint(
        "uq_folders_id_initiative", "folders", ["id", "initiative_id"]
    )
    op.create_table(
        "folder_files",
        sa.Column("file_id", sa.Integer(), nullable=False),
        sa.Column("folder_id", sa.Integer(), nullable=False),
        sa.Column("initiative_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["file_id", "initiative_id"],
            ["files.id", "files.initiative_id"],
            name="fk_folder_files_file",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["folder_id", "initiative_id"],
            ["folders.id", "folders.initiative_id"],
            name="fk_folder_files_folder",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("file_id"),
    )
    op.create_index("ix_folder_files_folder_id", "folder_files", ["folder_id"])
    op.create_index("ix_folder_files_initiative_id", "folder_files", ["initiative_id"])
    op.execute("ALTER TABLE folder_items NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE files NO FORCE ROW LEVEL SECURITY")
    _unforced(
        "folders",
        "INSERT INTO folder_files (file_id, folder_id, initiative_id)"
        " SELECT i.item_id, i.folder_id, i.initiative_id FROM folder_items i"
        " JOIN files f ON f.id = i.item_id AND f.initiative_id = i.initiative_id"
        " WHERE i.tool = 'file'",
    )
    op.execute("ALTER TABLE files FORCE ROW LEVEL SECURITY")
    op.drop_table("folder_items")
    # A purge, which the guards on what is put away ask to be told of.
    _unforced(
        "folders",
        "SET LOCAL app.purging = 'true'",
        "DELETE FROM folders WHERE tool <> 'file'",
        "SET LOCAL app.purging = 'false'",
    )
    op.drop_constraint("fk_folders_parent", "folders", type_="foreignkey")
    op.drop_constraint("uq_folders_place", "folders", type_="unique")
    op.create_foreign_key(
        "fk_folders_parent",
        "folders",
        "folders",
        ["parent_id", "initiative_id"],
        ["id", "initiative_id"],
        ondelete="CASCADE",
    )
    # The rendered policies read the column; the next boot renders them again
    # from the registry as it then stands.
    for kind in ("initiative_member", "plugin_scope"):
        for command in ("select", "insert", "update", "delete"):
            op.execute(f"DROP POLICY IF EXISTS {kind}_{command} ON folders")
    op.drop_column("folders", "tool")
