"""Forms

A form, as a tool: built from questions, published as numbered versions, and
answered as responses. In ``guild_template`` and every ``guild_<id>``:

* ``forms`` — the form: its initiative (or none, for a community form held by
  the community forms plug-in), name, introduction, the version responses
  count from, whether each person answers a version once, author and dates,
  and the trash, archive, hold, comment and listing state every tool carries.
  The author filled in on insert, and the owner row a plug-in's new form
  takes.
* ``form_versions`` — a form's questions as one version: its draft, or a
  published version, numbered and stamped. At most one draft per form.
* ``form_responses`` — one person's answers to one version: who gave them,
  when they were submitted (NULL for a draft), and the trash, archive and
  hold state every kind inside a tool carries.
* ``metadata_definitions.form_version_id`` — a question, as a property its
  version owns. Such a definition names no initiative, and the one-owner
  CHECK counts it.
Every role that predates the tool takes ``forms_enabled`` and ``create_forms``
as ``DEFAULT_PERMISSION_VALUES`` says, and a built-in manager role both; the
rules' key CHECK, as the last start rendered it, admits the pair first.

The policies, the search, change-log, freeze and hold triggers, the guards on
responses and published versions, and the CHECKs that list a kind, a tool or an
admin surface are rendered at start from the registries.

The downgrade removes every row that names a form or a response by kind, the
``community_forms`` surface from custom roles, the form switches and role keys,
and the plug-in that held the community's forms, in ``guild_template`` and
every ``guild_<id>``, each table's row security unforced and its user triggers
held, both restored in the same transaction. It then drops the policies and
triggers that read what goes, the questions, the column, the
``entity_presence`` view and the tables, and restores the constraints; a start
renders the view again.

Revision ID: 20261130_0628
Revises: 20261129_0627
Create Date: 2026-11-30
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.guild_migrations import run_for_each_guild_schema

revision = "20261130_0628"
down_revision = "20261129_0627"
branch_labels = None
depends_on = None

_ACTORS = "'member', 'plugin', 'system'"

#: Every table naming a row by ``(kind, id)``, as each spells the pair.
_NAMED_BY_KIND = (
    ("relationships", "source_type", "source_id"),
    ("relationships", "target_type", "target_id"),
    ("resource_grants", "resource_type", "resource_id"),
    ("share_requests", "resource_type", "resource_id"),
    ("guest_invite_grants", "resource_type", "resource_id"),
    ("search_entries", "entity_type", "entity_id"),
    ("personal_items", "entity_type", "entity_id"),
    ("engagement_levels", "entity_type", "entity_id"),
    ("metadata_values", "entity_type", "entity_id"),
    ("batched_notices", "target_type", "target_id"),
    ("content_holds", "target_type", "target_id"),
    ("moderation_reports", "target_type", "target_id"),
    ("moderation_actions", "target_type", "target_id"),
    ("comments", "subject_type", "subject_id"),
    ("reactions", "target_type", "target_id"),
    ("webhook_refs", "entity_type", "entity_id"),
)
_KINDS = ("form", "form_response")

#: The rule keys the tool brought: its role pair, and the community's switch
#: and member-role defaults for it.
_RULE_KEYS = (
    "forms_enabled",
    "create_forms",
    "initiative_tool.form",
    "initiative_role.member.forms_enabled",
    "initiative_role.member.create_forms",
)
_SURFACE = "community_forms"

#: The tool's role pair.
_ROLE_KEYS = ("forms_enabled", "create_forms")

# Permission key -> the value a role created at this revision stores. Mirrors
# ``DEFAULT_PERMISSION_VALUES`` as it stands here — every key, so a role
# missing any of them is made whole by one pass.
_ROLE_PERMISSION_DEFAULTS: dict[str, bool] = {
    "calendars_enabled": False,
    "contacts_enabled": False,
    "create_calendars": False,
    "create_contacts": False,
    "create_dashboards": False,
    "create_files": False,
    "create_forms": False,
    "create_posts": False,
    "create_projects": False,
    "create_wikis": False,
    "dashboards_enabled": False,
    "dashboards_run_as_initiative": False,
    "files_enabled": True,
    "forms_enabled": False,
    "posts_enabled": False,
    "projects_enabled": True,
    "wikis_enabled": False,
}


def backfill_sql(defaults: dict[str, bool]) -> str:
    """The INSERT this revision runs, unqualified so it applies in whichever
    guild schema the search_path names. A built-in manager role holds every
    key; everything else gets the default."""
    values = ", ".join(
        f"('{key}', {'true' if enabled else 'false'})"
        for key, enabled in sorted(defaults.items())
    )
    return f"""
        INSERT INTO initiative_rules (initiative_id, initiative_role_id, key, enabled)
        SELECT r.initiative_id,
               r.id,
               k.key,
               CASE
                   WHEN r.is_builtin AND r.is_manager THEN true
                   ELSE k.enabled
               END
        FROM initiative_roles AS r
        CROSS JOIN (VALUES {values}) AS k(key, enabled)
        ON CONFLICT ON CONSTRAINT uq_initiative_rules_subject DO NOTHING
    """


def _admit_role_keys() -> None:
    """The rules' key CHECK, as the last start rendered it, with the role pair
    first among an initiative's keys."""
    bind = op.get_bind()
    definition = bind.execute(
        sa.text(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conrelid = to_regclass('initiative_rules') "
            "AND conname = 'ck_initiative_rules_key'"
        )
    ).scalar()
    if definition is None or f"'{_ROLE_KEYS[0]}'" in definition:
        return
    added = "".join(f"'{key}'::text, " for key in _ROLE_KEYS)
    op.execute("ALTER TABLE initiative_rules DROP CONSTRAINT ck_initiative_rules_key")
    op.execute(
        "ALTER TABLE initiative_rules ADD CONSTRAINT ck_initiative_rules_key "
        + definition.replace("ARRAY[", f"ARRAY[{added}", 1)
    )


_ONE_OWNER_BEFORE = "num_nonnulls(project_id, collection_id, install_id) <= 1"
_ONE_OWNER_AFTER = (
    "num_nonnulls(project_id, collection_id, install_id, form_version_id) <= 1"
)
_PLUGIN_BEFORE = (
    "(install_id IS NULL) = (initiative_id IS NOT NULL)"
    " AND (install_id IS NULL) = (key IS NULL)"
)
_PLUGIN_AFTER = (
    "(install_id IS NULL AND form_version_id IS NULL) = (initiative_id IS NOT NULL)"
    " AND (install_id IS NULL) = (key IS NULL)"
)

#: The policies and triggers that read a table, or one column of it.
_READERS = """
    SELECT 'POLICY', p.polname, p.polrelid::regclass::text, p.polrelid
    FROM pg_depend d JOIN pg_policy p ON p.oid = d.objid
    LEFT JOIN pg_attribute a ON a.attrelid = d.refobjid AND a.attnum = d.refobjsubid
    WHERE d.classid = 'pg_policy'::regclass AND d.refobjid = to_regclass(:t)
      AND (CAST(:c AS text) = '' OR a.attname = CAST(:c AS text))
    UNION
    SELECT 'TRIGGER', g.tgname, g.tgrelid::regclass::text, g.tgrelid
    FROM pg_depend d JOIN pg_trigger g ON g.oid = d.objid
    LEFT JOIN pg_attribute a ON a.attrelid = d.refobjid AND a.attnum = d.refobjsubid
    WHERE d.classid = 'pg_trigger'::regclass AND NOT g.tgisinternal
      AND d.refobjid = to_regclass(:t) AND (CAST(:c AS text) = '' OR a.attname = CAST(:c AS text))
"""


def upgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _apply_upgrade)


def _stamps() -> list[sa.Column]:
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    ]


def _author() -> list[sa.Column]:
    return [
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("created_by_kind", sa.String(length=16), nullable=False),
    ]


def _lifecycle() -> list[sa.Column]:
    return [
        sa.Column("held_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("hold_id", sa.Integer(), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_by", sa.Integer(), nullable=True),
        sa.Column("deleted_by_kind", sa.String(length=16), nullable=True),
        sa.Column("purge_at", sa.DateTime(timezone=True), nullable=True),
    ]


def _authored(table: str) -> None:
    """Who made a row, held to its kind, and stamped as it goes in."""
    op.create_check_constraint(
        f"ck_{table}_created_by",
        table,
        "(created_by_kind = 'system') = (created_by IS NULL)",
    )
    op.create_check_constraint(
        f"ck_{table}_created_by_kind", table, f"created_by_kind IN ({_ACTORS})"
    )
    op.execute(
        f"CREATE TRIGGER tr_{table}_set_created_by BEFORE INSERT ON {table}"
        " FOR EACH ROW EXECUTE FUNCTION public.fn_set_author()"
    )


def _binned(table: str) -> None:
    """Who put a row in the trash, held to its kind."""
    op.create_check_constraint(
        f"ck_{table}_deleted_by",
        table,
        "CASE WHEN deleted_at IS NULL"
        " THEN deleted_by IS NULL AND deleted_by_kind IS NULL"
        " ELSE deleted_by_kind IS NOT NULL"
        " AND (deleted_by_kind = 'system') = (deleted_by IS NULL) END",
    )
    op.create_check_constraint(
        f"ck_{table}_deleted_by_kind", table, f"deleted_by_kind IN ({_ACTORS})"
    )


def _apply_upgrade() -> None:
    op.create_table(
        "forms",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("initiative_id", sa.Integer(), nullable=True),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        sa.Column(
            "counts_from_version", sa.Integer(), server_default="1", nullable=False
        ),
        sa.Column(
            "one_per_person", sa.Boolean(), server_default="true", nullable=False
        ),
        sa.Column(
            "edit_after_submit", sa.Boolean(), server_default="false", nullable=False
        ),
        sa.Column(
            "answers_per", sa.String(length=16), server_default="item", nullable=False
        ),
        *_author(),
        *_stamps(),
        sa.Column("listing_uid", sa.String(length=14), nullable=True),
        sa.Column("listing_version", sa.String(length=32), nullable=True),
        sa.Column("comments_locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "comments_enabled", sa.Boolean(), server_default="true", nullable=False
        ),
        *_lifecycle(),
        sa.ForeignKeyConstraint(
            ["initiative_id"], ["initiatives.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "answers_per IN ('item', 'person')", name="ck_forms_answers_per"
        ),
    )
    op.create_index("ix_forms_initiative_id", "forms", ["initiative_id"])
    op.create_index("ix_forms_name", "forms", ["name"])
    _authored("forms")
    _binned("forms")
    op.execute(
        "CREATE TRIGGER tr_forms_install_owns AFTER INSERT ON forms FOR EACH ROW"
        " EXECUTE FUNCTION public.fn_install_owns_what_it_creates('form')"
    )

    op.create_table(
        "form_versions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("form_id", sa.Integer(), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("published_by", sa.Integer(), nullable=True),
        sa.Column(
            "questions",
            postgresql.JSONB(),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        *_author(),
        *_stamps(),
        sa.ForeignKeyConstraint(["form_id"], ["forms.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "form_id", "version_number", name="uq_form_versions_number"
        ),
    )
    op.create_index("ix_form_versions_form_id", "form_versions", ["form_id"])
    op.create_index(
        "uq_form_versions_draft",
        "form_versions",
        ["form_id"],
        unique=True,
        postgresql_where=sa.text("published_at IS NULL"),
    )
    _authored("form_versions")

    op.create_table(
        "form_responses",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("form_id", sa.Integer(), nullable=False),
        sa.Column("form_version_id", sa.Integer(), nullable=False),
        sa.Column("respondent_id", sa.Integer(), nullable=False),
        sa.Column("subject_kind", sa.String(length=32), nullable=True),
        sa.Column("subject_id", sa.Integer(), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        *_author(),
        *_stamps(),
        *_lifecycle(),
        sa.ForeignKeyConstraint(["form_id"], ["forms.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["form_version_id"], ["form_versions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "(subject_kind IS NULL) = (subject_id IS NULL)",
            name="ck_form_responses_subject",
        ),
    )
    op.create_index("ix_form_responses_form_id", "form_responses", ["form_id"])
    op.create_index(
        "ix_form_responses_form_version_id", "form_responses", ["form_version_id"]
    )
    op.create_index(
        "ix_form_responses_respondent", "form_responses", ["form_id", "respondent_id"]
    )
    op.create_index(
        "ix_form_responses_subject", "form_responses", ["subject_kind", "subject_id"]
    )
    _authored("form_responses")
    _binned("form_responses")

    op.add_column(
        "metadata_definitions",
        sa.Column("form_version_id", sa.Integer(), nullable=True),
    )
    op.create_foreign_key(
        "metadata_definitions_form_version_id_fkey",
        "metadata_definitions",
        "form_versions",
        ["form_version_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "ix_metadata_definitions_form_version_id",
        "metadata_definitions",
        ["form_version_id"],
    )
    _owners(_ONE_OWNER_AFTER, _PLUGIN_AFTER)
    _admit_role_keys()
    _held("initiative_rules", backfill_sql(_ROLE_PERMISSION_DEFAULTS))


def _owners(one_owner: str, plugin: str) -> None:
    """Restate the CHECKs that say who may own a definition."""
    for name, expression in (
        ("ck_metadata_definitions_one_owner", one_owner),
        ("ck_metadata_definitions_plugin", plugin),
    ):
        op.drop_constraint(name, "metadata_definitions", type_="check")
        op.create_check_constraint(name, "metadata_definitions", expression)


#: The guards a start renders for what this revision adds, by the functions
#: they call. A function's body is not a dependency Postgres records, so they
#: are dropped by name.
_GUARDS = (
    "fn_form_response_owner_guard",
    "fn_form_version_published",
    "fn_form_question_published",
)


def downgrade() -> None:
    bind = op.get_bind()
    run_for_each_guild_schema(bind, _apply_downgrade)
    for function in _GUARDS:
        bind.exec_driver_sql(f"DROP FUNCTION IF EXISTS public.{function}()")


def _held(table: str, *statements: str) -> None:
    """Run ``statements`` on ``table`` with its row security unforced and its
    user triggers held, both restored after. A table this schema lacks is
    passed over."""
    bind = op.get_bind()
    forced = bind.execute(
        sa.text("SELECT relforcerowsecurity FROM pg_class WHERE oid = to_regclass(:t)"),
        {"t": table},
    ).scalar()
    if forced is None:
        return
    if forced:
        bind.exec_driver_sql(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    bind.exec_driver_sql(f"ALTER TABLE {table} DISABLE TRIGGER USER")
    for statement in statements:
        bind.exec_driver_sql(statement)
    bind.exec_driver_sql(f"ALTER TABLE {table} ENABLE TRIGGER USER")
    if forced:
        bind.exec_driver_sql(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def _drop_readers(table: str, column: str = "") -> None:
    """Drop the policies and triggers that read ``column`` of ``table``, or,
    with no column, those on other tables that read ``table``. A start renders
    the ones the build has again."""
    bind = op.get_bind()
    own = bind.execute(sa.text("SELECT to_regclass(:t)::oid"), {"t": table}).scalar()
    for what, name, on, relid in bind.execute(
        sa.text(_READERS), {"t": table, "c": column}
    ).all():
        if column or relid != own:
            bind.exec_driver_sql(f'DROP {what} IF EXISTS "{name}" ON {on}')


def _apply_downgrade() -> None:
    kinds = ", ".join(f"'{kind}'" for kind in _KINDS)
    for table, kind, _ident in _NAMED_BY_KIND:
        _held(table, f"DELETE FROM {table} WHERE {kind} IN ({kinds})")
    keys = ", ".join(f"'{key}'" for key in _RULE_KEYS)
    _held("initiative_rules", f"DELETE FROM initiative_rules WHERE key IN ({keys})")
    _held(
        "custom_roles",
        f"UPDATE custom_roles SET surfaces = array_remove(surfaces, '{_SURFACE}')"
        f" WHERE '{_SURFACE}' = ANY (surfaces)",
    )
    _held(
        "guild_plugins",
        "DELETE FROM guild_plugins WHERE definition ->> 'plugin_kind' = 'tool_instance'"
        " AND definition ->> 'tool' = 'form'",
    )
    _held(
        "metadata_definitions",
        "DELETE FROM metadata_definitions WHERE form_version_id IS NOT NULL",
    )
    _drop_readers("metadata_definitions", "form_version_id")
    op.execute(
        "DROP TRIGGER IF EXISTS tr_metadata_definitions_published"
        " ON metadata_definitions"
    )
    _owners(_ONE_OWNER_BEFORE, _PLUGIN_BEFORE)
    op.drop_index(
        "ix_metadata_definitions_form_version_id", table_name="metadata_definitions"
    )
    op.drop_constraint(
        "metadata_definitions_form_version_id_fkey",
        "metadata_definitions",
        type_="foreignkey",
    )
    op.drop_column("metadata_definitions", "form_version_id")
    # The view of what every kind holds reads the tables; a start renders it
    # again.
    op.execute("DROP VIEW IF EXISTS entity_presence CASCADE")
    for table in ("form_responses", "form_versions", "forms"):
        _drop_readers(table)
        op.drop_table(table)
