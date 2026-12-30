"""A comment is on words

A document's editors comment on words they select in it. In
``guild_template`` and every ``guild_<id>``, ``comments`` takes:

* ``quote`` — the words, as they were when the conversation on them began;
  on its first comment alone (``ck_comments_quote``).
* ``resolved_at`` — when that conversation was resolved, on the comment that
  holds the quote (``ck_comments_resolved``).

The downgrade drops both columns, and their checks with them. The comments
stay, as a suggestion's are.

Revision ID: 20261230_0681
Revises: 20261226_0680
Create Date: 2026-12-30
"""

from alembic import op

from app.db.guild_migrations import run_for_each_guild_schema

revision = "20261230_0681"
down_revision = "20261226_0680"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _apply_upgrade)


def _apply_upgrade() -> None:
    op.execute(
        "ALTER TABLE comments"
        " ADD COLUMN quote TEXT,"
        " ADD COLUMN resolved_at TIMESTAMPTZ,"
        " ADD CONSTRAINT ck_comments_quote CHECK (quote IS NULL OR"
        " (suggestion_id IS NOT NULL AND parent_comment_id IS NULL)),"
        " ADD CONSTRAINT ck_comments_resolved"
        " CHECK (resolved_at IS NULL OR quote IS NOT NULL)"
    )


def downgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _apply_downgrade)


def _apply_downgrade() -> None:
    op.execute("ALTER TABLE comments DROP COLUMN resolved_at, DROP COLUMN quote")
