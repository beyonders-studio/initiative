"""A suggestion has a conversation

A comment can be said to a document's editors, about one of the suggestions
in its text. In ``guild_template`` and every ``guild_<id>``, ``comments``
takes:

* ``suggestion_id`` — the suggestion a comment is about, by the id the
  document's text marks it with; null on every other comment.
* ``editors`` among the audiences ``ck_comments_audience`` admits, and
  ``ck_comments_suggestion``: a comment said to the editors names its
  suggestion, and no other comment names one.

Its row policy, rendered at start, asks edit access of the subject for a
comment said to the editors.

The downgrade deletes the comments said to the editors and drops the column.

Revision ID: 20261202_0636
Revises: 20261201_0635
Create Date: 2026-12-02
"""

from alembic import op

from app.db.guild_migrations import run_for_each_guild_schema

revision = "20261202_0636"
down_revision = "20261201_0635"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _apply_upgrade)


def _apply_upgrade() -> None:
    op.execute(
        "ALTER TABLE comments ADD COLUMN IF NOT EXISTS suggestion_id VARCHAR(64)"
    )
    op.execute("ALTER TABLE comments DROP CONSTRAINT IF EXISTS ck_comments_audience")
    op.execute(
        "ALTER TABLE comments ADD CONSTRAINT ck_comments_audience"
        " CHECK (audience IN ('members', 'filer', 'editors'))"
    )
    op.execute(
        "ALTER TABLE comments ADD CONSTRAINT ck_comments_suggestion"
        " CHECK ((audience = 'editors') = (suggestion_id IS NOT NULL))"
    )


def downgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _apply_downgrade)


def _apply_downgrade() -> None:
    op.execute("ALTER TABLE comments DROP CONSTRAINT IF EXISTS ck_comments_suggestion")
    # The comments said to the editors go with their audience: lifted from the
    # row policies and the capture triggers, which a migration cannot answer.
    op.execute("ALTER TABLE comments NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE comments DISABLE TRIGGER USER")
    try:
        op.execute("DELETE FROM comments WHERE audience = 'editors'")
    finally:
        op.execute("ALTER TABLE comments ENABLE TRIGGER USER")
        op.execute("ALTER TABLE comments FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE comments DROP CONSTRAINT IF EXISTS ck_comments_audience")
    op.execute(
        "ALTER TABLE comments ADD CONSTRAINT ck_comments_audience"
        " CHECK (audience IN ('members', 'filer'))"
    )
    op.execute("ALTER TABLE comments DROP COLUMN IF EXISTS suggestion_id")
