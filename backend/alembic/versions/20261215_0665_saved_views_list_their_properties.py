"""Saved views list their properties

A person's view of a tool's list kept its conditions on custom properties as
JSON text, ``property_filters``, the way the list took them in its query
string. Every other kept filter holds them as a list, ``properties``, and now
these do too. Text that holds no list is dropped.

The downgrade leaves them: an older release reads past a filter it does not
know, and a view picked again is kept its way.

Revision ID: 20261215_0665
Revises: 20261215_0664
Create Date: 2026-12-15
"""

from alembic import op

from app.db.guild_migrations import apply_to_all_guild_schemas

revision = "20261215_0665"
down_revision = "20261215_0664"
branch_labels = None
depends_on = None

_LISTED = """
UPDATE view_preferences SET value = jsonb_set(value, '{parts}', (
  SELECT jsonb_object_agg(name, CASE
    WHEN part #>> '{filters,property_filters}' IS JSON ARRAY THEN jsonb_set(
      part #- '{filters,property_filters}',
      '{filters,properties}',
      (part #>> '{filters,property_filters}')::jsonb
    )
    WHEN part #> '{filters,property_filters}' IS NOT NULL
      THEN part #- '{filters,property_filters}'
    ELSE part
  END)
  FROM jsonb_each(value -> 'parts') AS kept(name, part)
))
WHERE jsonb_typeof(value -> 'parts') = 'object'
  AND value @? '$.parts.*.filters.property_filters'
"""


def upgrade() -> None:
    # The policies bind this revision's own role, and none admits it.
    apply_to_all_guild_schemas(
        op.get_bind(),
        "ALTER TABLE view_preferences NO FORCE ROW LEVEL SECURITY",
        _LISTED,
        "ALTER TABLE view_preferences FORCE ROW LEVEL SECURITY",
    )


def downgrade() -> None:
    pass
