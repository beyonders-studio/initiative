"""A comment says which file it came from

Converting a file brings its comments over, and may credit one to the member
its author was matched to. In ``guild_template`` and every ``guild_<id>``,
``comments`` takes ``imported_from``: that file's name, so the comment says it
was not written here.

The downgrade drops the column.

Revision ID: 20261230_0682
Revises: 20261230_0681
Create Date: 2026-12-30
"""

from alembic import op

from app.db.guild_migrations import run_for_each_guild_schema

revision = "20261230_0682"
down_revision = "20261230_0681"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _apply_upgrade)


def _apply_upgrade() -> None:
    op.execute("ALTER TABLE comments ADD COLUMN imported_from VARCHAR(255)")


def downgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _apply_downgrade)


def _apply_downgrade() -> None:
    op.execute("ALTER TABLE comments DROP COLUMN imported_from")
