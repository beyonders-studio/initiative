"""a dependency names its ends

A link by which one task waits on another can say which end of the one waits
for which end of the other, as four kinds of ``depends_on``, and two things
have one of the five at most each way. No link is rewritten: one that says
``depends_on`` still does.

``subtype`` goes, which no link ever held.

Revision ID: 20261217_0667
Revises: 20261217_0666
Create Date: 2026-12-17
"""

from alembic import op

from app.db.guild_migrations import apply_to_all_guild_schemas

revision = "20261217_0667"
down_revision = "20261217_0666"
branch_labels = None
depends_on = None

_BEFORE = (
    "'attached', 'depends_on', 'part_of', 'tagged_with', 'references', 'related_to'"
)
_NAMES_ENDS = (
    "'starts_after_finish', 'starts_after_start', "
    "'finishes_after_finish', 'finishes_after_start'"
)


def upgrade() -> None:
    apply_to_all_guild_schemas(
        op.get_bind(),
        "ALTER TABLE relationships"
        " DROP CONSTRAINT ck_relationships_type,"
        " DROP CONSTRAINT ck_relationships_subtype,"
        " DROP COLUMN subtype,"
        " ADD CONSTRAINT ck_relationships_type"
        f" CHECK (relationship_type IN ({_BEFORE}, {_NAMES_ENDS}))",
        "CREATE UNIQUE INDEX uq_relationships_dependency"
        " ON relationships (source_node, target_node)"
        " WHERE removed_at IS NULL"
        f" AND relationship_type::text IN ('depends_on', {_NAMES_ENDS})",
    )


def downgrade() -> None:
    # The policies bind this revision's own role, and none admits it. Its
    # triggers are held: nobody changed these links.
    apply_to_all_guild_schemas(
        op.get_bind(),
        "ALTER TABLE relationships NO FORCE ROW LEVEL SECURITY",
        "ALTER TABLE relationships DISABLE TRIGGER USER",
        "UPDATE relationships SET relationship_type = 'depends_on'"
        f" WHERE relationship_type IN ({_NAMES_ENDS})",
        "ALTER TABLE relationships ENABLE TRIGGER USER",
        "ALTER TABLE relationships FORCE ROW LEVEL SECURITY",
        "DROP INDEX uq_relationships_dependency",
        "ALTER TABLE relationships"
        " DROP CONSTRAINT ck_relationships_type,"
        " ADD CONSTRAINT ck_relationships_type"
        f" CHECK (relationship_type IN ({_BEFORE})),"
        " ADD COLUMN subtype varchar(32),"
        " ADD CONSTRAINT ck_relationships_subtype CHECK (subtype IS NULL)",
    )
