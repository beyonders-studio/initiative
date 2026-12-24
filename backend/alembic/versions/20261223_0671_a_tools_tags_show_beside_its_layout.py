"""A tool's tags show beside its layout

A person's view of a tool's list kept how it was drawn as one ``layout``:
cards, rows, or ``tags``, cards beside the tag tree. The tag tree is now shown
or hidden beside either layout, kept as ``tags``. A view kept as ``tags``
becomes cards with the tree shown; every other view keeps its layout with the
tree hidden, as it was, since the files list now opens with it shown.

The downgrade gives a view with the tree shown the ``tags`` layout back.

Revision ID: 20261223_0671
Revises: 20261218_0670
Create Date: 2026-12-23
"""

from alembic import op

from app.db.guild_migrations import apply_to_all_guild_schemas

revision = "20261223_0671"
down_revision = "20261218_0670"
branch_labels = None
depends_on = None

#: The keys a tool's list is kept under, in an initiative or the community.
_TOOL_LISTS = "scope_key ~ '^view:(initiative:[0-9]+|community):'"

_SPLIT = f"""
UPDATE view_preferences SET value = value || jsonb_build_object(
  'layout', CASE value ->> 'layout' WHEN 'tags' THEN 'grid' ELSE value ->> 'layout' END,
  'tags', value ->> 'layout' = 'tags'
)
WHERE {_TOOL_LISTS} AND value ->> 'layout' IN ('grid', 'list', 'tags')
"""

_JOINED = f"""
UPDATE view_preferences SET value = (value - 'tags') || CASE
  WHEN value -> 'tags' = 'true' THEN '{{"layout": "tags"}}'::jsonb ELSE '{{}}'::jsonb
END
WHERE {_TOOL_LISTS} AND jsonb_typeof(value -> 'tags') = 'boolean'
"""


def _rewrite(statement: str) -> None:
    # The policies bind this revision's own role, and none admits it.
    apply_to_all_guild_schemas(
        op.get_bind(),
        "ALTER TABLE view_preferences NO FORCE ROW LEVEL SECURITY",
        statement,
        "ALTER TABLE view_preferences FORCE ROW LEVEL SECURITY",
    )


def upgrade() -> None:
    _rewrite(_SPLIT)


def downgrade() -> None:
    _rewrite(_JOINED)
