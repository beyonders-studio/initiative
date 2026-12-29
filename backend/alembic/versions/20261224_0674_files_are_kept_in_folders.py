"""Files are kept in folders

In ``guild_template`` and every ``guild_<id>``:

* ``folders`` — a folder in an initiative's Files, at the top or inside
  another (``parent_id``), which its key holds to the same initiative.
* ``folder_files`` — the folder a file is in: at most one row per file, and
  none for a file in no folder.

Nothing is moved: every file starts in no folder.

Revision ID: 20261224_0674
Revises: 20261223_0673
Create Date: 2026-12-24
"""

import sqlalchemy as sa
from alembic import op

from app.db.guild_migrations import run_for_each_guild_schema

revision = "20261224_0674"
down_revision = "20261223_0673"
branch_labels = None
depends_on = None

_ACTORS = "'member', 'plugin', 'system'"


def upgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _apply_upgrade)


def _apply_upgrade() -> None:
    op.create_table(
        "folders",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("initiative_id", sa.Integer(), nullable=False),
        sa.Column("parent_id", sa.Integer(), nullable=True),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("created_by_kind", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_by", sa.Integer(), nullable=True),
        sa.Column("deleted_by_kind", sa.String(length=16), nullable=True),
        sa.Column("purge_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["initiative_id"], ["initiatives.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["parent_id", "initiative_id"],
            ["folders.id", "folders.initiative_id"],
            name="fk_folders_parent",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "initiative_id", name="uq_folders_id_initiative"),
    )
    op.create_index("ix_folders_initiative_id", "folders", ["initiative_id"])
    op.create_index("ix_folders_parent_id", "folders", ["parent_id"])
    op.create_check_constraint(
        "ck_folders_created_by",
        "folders",
        "(created_by_kind = 'system') = (created_by IS NULL)",
    )
    op.create_check_constraint(
        "ck_folders_created_by_kind", "folders", f"created_by_kind IN ({_ACTORS})"
    )
    op.create_check_constraint(
        "ck_folders_deleted_by",
        "folders",
        "CASE WHEN deleted_at IS NULL"
        " THEN deleted_by IS NULL AND deleted_by_kind IS NULL"
        " ELSE deleted_by_kind IS NOT NULL"
        " AND (deleted_by_kind = 'system') = (deleted_by IS NULL) END",
    )
    op.create_check_constraint(
        "ck_folders_deleted_by_kind", "folders", f"deleted_by_kind IN ({_ACTORS})"
    )
    op.execute(
        "CREATE TRIGGER tr_folders_set_created_by BEFORE INSERT ON folders"
        " FOR EACH ROW EXECUTE FUNCTION public.fn_set_author()"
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


def downgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _apply_downgrade)


def _apply_downgrade() -> None:
    op.drop_table("folder_files")
    op.drop_table("folders")
