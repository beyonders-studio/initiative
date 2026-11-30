"""a body keeps its history

``revisions.body`` and ``revisions.whole``, in ``guild_template`` and every
``guild_<id>``: a body's save (a document, a spreadsheet, a whiteboard, a wiki
page) keeps the Yjs update since the body's previous revision, or its whole
state. The table's policies and grants are rendered at start, as always.

Revision ID: 20261129_0625
Revises: 20261129_0624
Create Date: 2026-11-29
"""

import sqlalchemy as sa
from alembic import op

from app.db.guild_migrations import run_for_each_guild_schema

revision = "20261129_0625"
down_revision = "20261129_0624"
branch_labels = None
depends_on = None


def _add() -> None:
    op.add_column("revisions", sa.Column("body", sa.LargeBinary(), nullable=True))
    op.add_column(
        "revisions",
        sa.Column("whole", sa.Boolean(), server_default=sa.false(), nullable=False),
    )


def _drop() -> None:
    op.drop_column("revisions", "whole")
    op.drop_column("revisions", "body")


def upgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _add)


def downgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _drop)
