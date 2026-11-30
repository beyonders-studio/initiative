"""a body keeps its history

``revisions.body`` and ``revisions.whole``, in ``guild_template`` and every
``guild_<id>``: a body's save (a document, a spreadsheet, a whiteboard, a wiki
page) keeps the Yjs update since the body's previous revision, or its whole
state. The table's policies and grants are rendered at start, as always.

It was merged under ``20261129_0625``, the id "a backup keeps its plug-in
parts" already had, so a database may have run it under that id. It adds each
column only where it is missing, so running it again changes nothing;
``20261129_0627`` adds what such a database never ran.

Revision ID: 20261129_0626
Revises: 20261129_0625
Create Date: 2026-11-29
"""

from alembic import op

from app.db.guild_migrations import run_for_each_guild_schema

revision = "20261129_0626"
down_revision = "20261129_0625"
branch_labels = None
depends_on = None


def _add() -> None:
    op.execute("ALTER TABLE revisions ADD COLUMN IF NOT EXISTS body bytea")
    op.execute(
        "ALTER TABLE revisions"
        " ADD COLUMN IF NOT EXISTS whole boolean DEFAULT false NOT NULL"
    )


def _drop() -> None:
    op.drop_column("revisions", "whole")
    op.drop_column("revisions", "body")


def upgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _add)


def downgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _drop)
