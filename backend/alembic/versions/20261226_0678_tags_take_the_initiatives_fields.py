"""Tags take the initiative's fields

In ``guild_template`` and every ``guild_<id>`` (see ``app.models.tenant.tag``):

- ``tags`` takes what a value needs (``type``, ``position``, ``options``,
  ``currency``, ``counter``) and the initiative whose tag it is
  (``initiative_id``, none for the community's). A name is unique within its
  place, trashed tags left out. Every tag there is the community's, with no
  value.
- ``tag_values`` holds each tag on each thing and its value there, in the
  typed columns ``metadata_values`` keeps a value in, with the thing's
  initiative beside it.
- Each of an initiative's own fields (a ``metadata_definitions`` row that no
  project, collection, plug-in or form version owns) becomes a tag of that
  initiative under a new id, above every id either table holds, so no id kept
  anywhere comes to name another tag. Its values come with it, and so does its
  history. What names it by id is rewritten: a layout's or a view's
  ``property:<id>`` becomes ``tag:<id>``, and a filter's condition on it a
  condition on the tag in its place (``_conditions``). An event's occurrence that kept its
  own values of them keeps its own tags (``overridden_fields``).
- Each ``tagged_with`` link becomes a value row (``value_boolean`` true), its
  history with it, and the links go.
- Every ``metadata_definitions`` row then has an owner, and must. A project's
  or a collection's names it as ``owner`` and ``owner_id``, as any tool's
  property does, in place of ``project_id`` and ``collection_id`` and their
  keys.
- ``properties:read`` and ``properties:write`` go, from what each install was
  granted and from what its definition asks for: a tool's properties take its
  tool's scopes, and an initiative's fields, now its tags, the tags'.

In ``public``, a plug-in service's scope ceiling drops them too.

Row security binds this revision's own role and no policy admits it, so each
table it reads or writes is unforced while it does, and the change capture and
authorship triggers are held: nobody changed these things. A link's thing is
found in its initiative by the community's own ``entity_initiative``, which
reads every kind's table, so every table is unforced for that one statement.

The downgrade puts each live tag of an initiative back as one of its fields
(one holding no value a checkbox) and each community tag on a thing back as a
link, and repoints what names them. What the old shape has no place for goes:
a community tag's value, a trashed tag of an initiative, a filter's condition
on a community tag's value, and any tool's properties but a project's and a
collection's. No install gets the properties scopes back.

Revision ID: 20261226_0678
Revises: 20261226_0677
Create Date: 2026-12-26
"""

import json
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import sqlalchemy as sa
from alembic import op

from app.db.guild_migrations import run_for_each_guild_schema

revision = "20261226_0678"
down_revision = "20261226_0677"
branch_labels = None
depends_on = None

#: An initiative's own field, as against one a project, a collection, a
#: plug-in or a form version owns.
_OWN_FIELD = (
    "md.project_id IS NULL AND md.collection_id IS NULL"
    " AND md.install_id IS NULL AND md.form_version_id IS NULL"
)

#: The typed value columns, the same in both value tables.
_VALUES = (
    "value_text, value_number, value_boolean, value_date, value_datetime,"
    " value_user_id, value_file_id, value_json"
)

#: The relationship types as they stand after this revision.
_TYPES = (
    "'attached', 'depends_on', 'part_of', 'references', 'related_to',"
    " 'starts_after_finish', 'starts_after_start', 'finishes_after_finish',"
    " 'finishes_after_start'"
)

#: How a field and a tag are named: a key's prefix, and a filter's condition
#: on its value's key. A field's names become its tag's on the way up, and
#: the other way on the way down.
_FIELD_NAMES = ("property:", "property_id")
_TAG_NAMES = ("tag:", "tag_id")
_UP = (_FIELD_NAMES, _TAG_NAMES)
_DOWN = (_TAG_NAMES, _FIELD_NAMES)

#: The scopes that go: no table is read or written with them any more.
_SCOPES = ("properties:read", "properties:write")

#: What a tag takes besides what it had.
_TAG_COLUMNS = ("initiative_id", "type", "position", "options", "currency", "counter")


@contextmanager
def _unforced(*tables: str, held: bool = True) -> Iterator[sa.engine.Connection]:
    """Row security lifted from ``tables``, and with ``held`` their triggers
    held, for the statements inside; each put back as it was."""
    bind = op.get_bind()
    forced = [
        table
        for table in tables
        if bind.execute(
            sa.text(
                "SELECT relforcerowsecurity FROM pg_class WHERE oid = to_regclass(:t)"
            ),
            {"t": table},
        ).scalar()
    ]
    for table in forced:
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    if held:
        for table in tables:
            op.execute(f"ALTER TABLE {table} DISABLE TRIGGER USER")
    yield bind
    if held:
        for table in tables:
            op.execute(f"ALTER TABLE {table} ENABLE TRIGGER USER")
    for table in forced:
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def _every_table(bind: sa.engine.Connection) -> list[str]:
    """Every table of the schema the search path names first."""
    return list(
        bind.execute(
            sa.text(
                "SELECT c.relname FROM pg_class c"
                " WHERE c.relnamespace = current_schema()::regnamespace"
                " AND c.relkind IN ('r', 'p') AND c.relforcerowsecurity"
            )
        ).scalars()
    )


def upgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _upgrade, commit_each=op.get_context())
    op.execute("DROP FUNCTION IF EXISTS public.fn_metadata_definition_reshape()")
    ceilings = "public.plugin_service_registrations"
    with _unforced(ceilings) as bind:
        _scopes_out(bind, ceilings, "scope_ceiling")


def _upgrade() -> None:
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT to_regclass('tag_values')")).scalar():
        return  # done on a run that stopped later
    _tables()
    moved = _fields_to_tags(bind)
    _links_to_values(bind)
    if moved:
        _repoint(bind, moved)
    _overrides(_UP)
    # Counted once the values are all in; the triggers keep it from boot.
    op.execute(
        "INSERT INTO tag_uses (tag_id, uses)"
        " SELECT tag_id, count(*) FROM tag_values GROUP BY tag_id"
    )
    # An initiative's fields are tags now, so a field's reshape is its owner's,
    # and every field has one.
    op.execute(
        "DROP TRIGGER IF EXISTS tr_metadata_definitions_reshape ON metadata_definitions"
    )
    _owner_pair(bind)
    _plugin_scopes()


def _scopes_out(bind: sa.engine.Connection, table: str, column: str) -> None:
    """The scopes that go, out of the array ``column``, the rest kept in order."""
    listed = ", ".join(f"'{scope}'" for scope in _SCOPES)
    bind.execute(
        sa.text(
            f"UPDATE {table} SET {column} = ARRAY(SELECT v FROM unnest({column})"
            f" WITH ORDINALITY AS u(v, i) WHERE v NOT IN ({listed}) ORDER BY i)"
            f" WHERE EXISTS (SELECT 1 FROM unnest({column}) v WHERE v IN ({listed}))"
        )
    )


def _without_scopes(value: Any) -> Any:
    """A plug-in's definition with none of the scopes that go in any list."""
    if isinstance(value, list):
        return [_without_scopes(v) for v in value if v not in _SCOPES]
    if isinstance(value, dict):
        return {k: _without_scopes(v) for k, v in value.items()}
    return value


def _plugin_scopes() -> None:
    """No install holds or asks for the scopes that go."""
    with _unforced("guild_plugins") as bind:
        _scopes_out(bind, "guild_plugins", "granted_scopes")
        rows = bind.execute(
            sa.text(
                "SELECT id, definition FROM guild_plugins"
                " WHERE strpos(CAST(definition AS text), '\"properties:') > 0"
            )
        ).all()
        for row_id, definition in rows:
            cleaned = _without_scopes(definition)
            if cleaned != definition:
                bind.execute(
                    sa.text(
                        "UPDATE guild_plugins SET definition = CAST(:d AS jsonb)"
                        " WHERE id = :id"
                    ),
                    {"d": json.dumps(cleaned), "id": row_id},
                )


#: The policies that read a column of a table.
_READERS = """
    SELECT DISTINCT p.polname, p.polrelid::regclass::text
    FROM pg_depend d JOIN pg_policy p ON p.oid = d.objid
    JOIN pg_attribute a ON a.attrelid = d.refobjid AND a.attnum = d.refobjsubid
    WHERE d.classid = 'pg_policy'::regclass
      AND d.refobjid = to_regclass('metadata_definitions')
      AND a.attname IN ('project_id', 'collection_id')
"""


def _owner_pair(bind: sa.engine.Connection) -> None:
    """A project's or a collection's field names its owner by kind and id, as
    any tool's property does; no key ties it to the owner. The policies that
    read the old columns go, and the next boot renders them again."""
    for policy, table in bind.execute(sa.text(_READERS)).all():
        op.execute(f'DROP POLICY IF EXISTS "{policy}" ON {table}')
    op.execute(
        "ALTER TABLE metadata_definitions"
        " ADD COLUMN owner varchar(64), ADD COLUMN owner_id integer"
    )
    with _unforced("metadata_definitions"):
        op.execute(
            "UPDATE metadata_definitions SET"
            " owner = CASE WHEN project_id IS NOT NULL THEN 'project'"
            " ELSE 'collection' END, owner_id = COALESCE(project_id, collection_id)"
            " WHERE num_nonnulls(project_id, collection_id) = 1"
        )
    # Which kinds own a property is the community's, rendered at boot
    # (FROM_REGISTRY).
    op.execute(
        "ALTER TABLE metadata_definitions"
        " DROP CONSTRAINT ck_metadata_definitions_one_owner,"
        " DROP CONSTRAINT fk_metadata_definitions_project,"
        " DROP CONSTRAINT fk_metadata_definitions_collection,"
        " DROP COLUMN project_id, DROP COLUMN collection_id,"
        " ADD CONSTRAINT ck_metadata_definitions_one_owner CHECK"
        " (num_nonnulls(owner_id, install_id, form_version_id) = 1"
        " AND (owner IS NULL) = (owner_id IS NULL))"
    )
    # Dropping the columns dropped the indexes that kept a name once in its
    # project or collection.
    op.execute(
        "CREATE UNIQUE INDEX ix_metadata_definitions_owner_lower_name"
        " ON metadata_definitions (owner, owner_id, lower((name)::text))"
        " WHERE owner IS NOT NULL"
    )


def _tables() -> None:
    op.execute(
        "ALTER TABLE tags"
        " ADD COLUMN initiative_id integer"
        " REFERENCES initiatives (id) ON DELETE CASCADE,"
        " ADD COLUMN type metadata_type,"
        " ADD COLUMN position numeric(20, 10) NOT NULL DEFAULT 0,"
        " ADD COLUMN options jsonb,"
        " ADD COLUMN currency varchar(3),"
        " ADD COLUMN counter jsonb,"
        " ADD CONSTRAINT ck_tags_currency"
        " CHECK ((type IS NOT DISTINCT FROM 'currency') = (currency IS NOT NULL)),"
        " ADD CONSTRAINT ck_tags_counter"
        " CHECK ((type IS NOT DISTINCT FROM 'counter') = (counter IS NOT NULL)),"
        " ADD CONSTRAINT ck_tags_types"
        " CHECK (type::text NOT IN ('badge', 'json', 'link'))"
    )
    op.execute("CREATE INDEX ix_tags_initiative_id ON tags (initiative_id)")
    op.execute("DROP INDEX ix_tags_name_unique")
    op.execute(
        "CREATE UNIQUE INDEX ix_tags_name_unique"
        " ON tags (COALESCE(initiative_id, 0), lower((name)::text))"
        " WHERE deleted_at IS NULL"
    )
    # Which kinds a value may be on is the community's, rendered at boot
    # (FROM_REGISTRY), as it is for metadata_values.
    op.execute(
        "CREATE TABLE tag_values ("
        " entity_type varchar(32) NOT NULL,"
        " entity_id integer NOT NULL,"
        " tag_id integer NOT NULL REFERENCES tags (id) ON DELETE CASCADE,"
        " initiative_id integer REFERENCES initiatives (id) ON DELETE CASCADE,"
        " value_text text,"
        " value_number numeric,"
        " value_boolean boolean,"
        " value_date date,"
        " value_datetime timestamp with time zone,"
        " value_user_id integer,"
        " value_file_id integer,"
        " value_json jsonb,"
        " created_at timestamp with time zone NOT NULL,"
        " updated_at timestamp with time zone NOT NULL,"
        " PRIMARY KEY (entity_type, entity_id, tag_id),"
        " CONSTRAINT fk_tag_values_value_file_id FOREIGN KEY (value_file_id)"
        " REFERENCES files (id) ON DELETE SET NULL)"
    )
    for column in (
        "value_text",
        "value_number",
        "value_date",
        "value_datetime",
        "value_user_id",
    ):
        op.execute(
            f"CREATE INDEX ix_tag_values_{column} ON tag_values (tag_id, {column})"
            f" WHERE {column} IS NOT NULL"
        )
    op.execute(
        "CREATE INDEX ix_tag_values_value_json ON tag_values"
        " USING gin (value_json jsonb_path_ops) WHERE value_json IS NOT NULL"
    )
    op.execute(
        "CREATE INDEX ix_tag_values_value_file_id ON tag_values (value_file_id)"
        " WHERE value_file_id IS NOT NULL"
    )
    op.execute(
        "CREATE INDEX ix_tag_values_tag_initiative ON tag_values"
        " (tag_id, initiative_id)"
    )
    op.execute(
        "CREATE TABLE tag_uses (tag_id integer PRIMARY KEY"
        " REFERENCES tags (id) ON DELETE CASCADE, uses integer NOT NULL)"
    )


def _fields_to_tags(bind: sa.engine.Connection) -> dict[int, int]:
    """Each of the initiatives' own fields made a tag of its initiative, with
    its values and their history; the new id of each, by the field's."""
    with _unforced("tags", "metadata_definitions", "metadata_values", "revisions"):
        fields = list(
            bind.execute(
                sa.text(
                    "SELECT md.id FROM metadata_definitions md"
                    f" WHERE {_OWN_FIELD} ORDER BY md.id"
                )
            ).scalars()
        )
        if not fields:
            return {}
        above = bind.execute(
            sa.text(
                "SELECT GREATEST((SELECT COALESCE(max(id), 0) FROM tags),"
                " (SELECT COALESCE(max(id), 0) FROM metadata_definitions))"
            )
        ).scalar_one()
        moved = {field: above + n for n, field in enumerate(fields, start=1)}
        op.execute(
            "CREATE TEMPORARY TABLE moved_fields"
            " (property_id integer PRIMARY KEY, tag_id integer NOT NULL)"
            " ON COMMIT DROP"
        )
        bind.execute(
            sa.text("INSERT INTO moved_fields VALUES (:p, :t)"),
            [{"p": p, "t": t} for p, t in moved.items()],
        )
        bind.execute(
            sa.text(
                "INSERT INTO tags (id, initiative_id, name, color, type, position,"
                " options, currency, counter, created_by, created_by_kind,"
                " created_at, updated_at)"
                " SELECT m.tag_id, md.initiative_id, md.name,"
                " COALESCE(md.color, '#6366F1'), md.type, md.position, md.options,"
                " md.currency, md.counter, md.created_by, md.created_by_kind,"
                " md.created_at, md.updated_at"
                " FROM metadata_definitions md"
                " JOIN moved_fields m ON m.property_id = md.id"
            )
        )
        bind.execute(
            sa.text(
                "SELECT setval(pg_get_serial_sequence('tags', 'id'),"
                " (SELECT max(id) FROM tags))"
            )
        )
        bind.execute(
            sa.text(
                f"INSERT INTO tag_values (entity_type, entity_id, tag_id,"
                f" initiative_id, {_VALUES}, created_at, updated_at)"
                f" SELECT mv.entity_type, mv.entity_id, m.tag_id, md.initiative_id,"
                f" {', '.join('mv.' + c.strip() for c in _VALUES.split(','))},"
                " mv.created_at, mv.updated_at"
                " FROM metadata_values mv"
                " JOIN moved_fields m ON m.property_id = mv.property_id"
                " JOIN metadata_definitions md ON md.id = mv.property_id"
            )
        )
        # A value's history is the tag's now, kept under its new names.
        bind.execute(
            sa.text(
                "UPDATE revisions r SET source = 'tag_values', source_row ="
                " (r.source_row - 'property_id' - 'ref' - 'state')"
                " || jsonb_build_object('tag_id', m.tag_id)"
                " FROM moved_fields m WHERE r.source = 'metadata_values'"
                " AND (r.source_row ->> 'property_id')::integer = m.property_id"
            )
        )
        bind.execute(
            sa.text(
                "DELETE FROM metadata_values mv USING moved_fields m"
                " WHERE mv.property_id = m.property_id"
            )
        )
        bind.execute(
            sa.text(
                "DELETE FROM metadata_definitions md USING moved_fields m"
                " WHERE md.id = m.property_id"
            )
        )
    return moved


def _links_to_values(bind: sa.engine.Connection) -> None:
    """Each live ``tagged_with`` link a value row, with its history, its
    thing's initiative beside it; and the links gone."""
    with _unforced("relationships", "revisions"):
        bind.execute(
            sa.text(
                "INSERT INTO tag_values (entity_type, entity_id, tag_id,"
                " value_boolean, created_at, updated_at)"
                " SELECT r.source_type, r.source_id, r.target_id, true,"
                " min(r.created_at), min(r.created_at)"
                " FROM relationships r JOIN tags t ON t.id = r.target_id"
                " WHERE r.relationship_type = 'tagged_with'"
                " AND r.target_type = 'tag' AND r.removed_at IS NULL"
                " GROUP BY r.source_type, r.source_id, r.target_id"
                " ON CONFLICT DO NOTHING"
            )
        )
        bind.execute(
            sa.text(
                "UPDATE revisions SET source = 'tag_values', source_id = NULL,"
                " source_row = jsonb_build_object("
                "'entity_type', source_row -> 'source_type',"
                " 'entity_id', source_row -> 'source_id',"
                " 'tag_id', source_row -> 'target_id', 'value_boolean', true)"
                " WHERE source = 'relationships'"
                " AND source_row ->> 'relationship_type' = 'tagged_with'"
            )
        )
        bind.execute(
            sa.text("DELETE FROM relationships WHERE relationship_type = 'tagged_with'")
        )
        op.execute(
            "ALTER TABLE relationships DROP CONSTRAINT ck_relationships_type,"
            f" ADD CONSTRAINT ck_relationships_type CHECK (relationship_type IN ({_TYPES}))"
        )
    linked = bind.execute(
        sa.text("SELECT EXISTS (SELECT 1 FROM tag_values WHERE initiative_id IS NULL)")
    ).scalar()
    if not linked:
        return
    with _unforced(*_every_table(bind), held=False):
        bind.execute(
            sa.text(
                "UPDATE tag_values"
                " SET initiative_id = entity_initiative(entity_type, entity_id)"
                " WHERE initiative_id IS NULL"
            )
        )


#: Where an id is kept in JSON: the table, its key column, the JSON column,
#: the Yjs state rebuilt from it (none to keep), and whether only its task
#: lists embedded in a document are read.
_KEPT: tuple[tuple[str, str, str | None, bool], ...] = (
    ("tool_layouts", "definition", None, False),
    ("view_preferences", "value", None, False),
    ("wiki_pages", "content", "yjs_state", True),
    ("files", "content", "yjs_state", True),
    ("posts", "body", None, True),
)


def _field(value: Any, moved: dict[int, int], way: Any = _UP) -> Any:
    """``property:<id>`` of a moved field, also as a list grouping names it
    (``property:<id> group``), as ``tag:<new id>``, or the other ``way``;
    anything else as it is."""
    (prefix, _), (to, _) = way
    if not isinstance(value, str) or not value.startswith(prefix):
        return value
    head, sep, tail = value[len(prefix) :].partition(" ")
    if not head.isdigit() or int(head) not in moved:
        return value
    return f"{to}{moved[int(head)]}{sep}{tail}"


def _conditions(
    spec: dict[str, Any], moved: dict[int, int], way: Any = _UP
) -> dict[str, Any]:
    """A filter's conditions (``properties``) on moved fields as conditions
    on their tags, the rest as they are; or the other ``way``, where a
    condition on a tag that stays one goes, since the old filters hold none."""
    (_, key), (_, to_key) = way
    conditions = spec.get("properties")
    if not isinstance(conditions, list):
        return spec
    out: list[Any] = []
    for condition in conditions:
        named = condition.get(key) if isinstance(condition, dict) else None
        if not isinstance(named, int) or isinstance(named, bool):
            out.append(condition)
        elif named in moved:
            rest = {k: v for k, v in condition.items() if k != key}
            out.append({to_key: moved[named], **rest})
        elif way is _UP:
            out.append(condition)
    return spec if out == conditions else {**spec, "properties": out}


def _moved(value: Any, moved: dict[int, int], way: Any = _UP) -> Any:
    """``value``, a layout, a view or an embedded task list, naming each moved
    field's tag wherever it named the field, or the other ``way``: as a field
    shown, a column, a grouping, a sort, a key, and a filter's condition."""
    if isinstance(value, list):
        return [_moved(entry, moved, way) for entry in value]
    if isinstance(value, dict):
        walked = {
            _field(k, moved, way): _moved(v, moved, way) for k, v in value.items()
        }
        return _conditions(walked, moved, way)
    return _field(value, moved, way)


def _embeds(value: Any, moved: dict[int, int], way: Any = _UP) -> Any:
    """A document's body with each task list embedded in it moved
    (:func:`_moved`), and its words as they are."""
    if isinstance(value, list):
        return [_embeds(entry, moved, way) for entry in value]
    if not isinstance(value, dict):
        return value
    if value.get("type") == "reference-embed":
        return _moved(value, moved, way)
    return {k: _embeds(v, moved, way) for k, v in value.items()}


def _repoint(bind: sa.engine.Connection, moved: dict[int, int], way: Any = _UP) -> None:
    """Everything that named a moved field by its id, naming its tag, or the
    other ``way``. A document whose body changes drops its Yjs state, which
    the room makes again from the body when it next opens, as it does for one
    the editor refuses (``collaboration.written_into``)."""
    (prefix, key), _ = way
    patterns = []
    if moved:
        named = "|".join(str(field) for field in sorted(moved))
        patterns.append(rf"{prefix[:-1]}(_id\\?\"\s*:\s*|:)({named})\M")
    if way is _DOWN:
        patterns.append(rf'{key}\\?"')
    if not patterns:
        return
    pattern = "|".join(patterns)
    tables = [table for table, *_ in _KEPT]
    with _unforced(*tables):
        for table, column, state, embedded in _KEPT:
            rows = bind.execute(
                sa.text(
                    f"SELECT ctid::text, {column} FROM {table}"
                    f" WHERE {column}::text ~ :pattern"
                ),
                {"pattern": pattern},
            ).all()
            for row_id, body in rows:
                rewritten = (_embeds if embedded else _moved)(body, moved, way)
                if rewritten == body:
                    continue
                cleared = f", {state} = NULL" if state else ""
                # Bound as text: asyncpg sends a tid parameter only as a tuple.
                bind.execute(
                    sa.text(
                        f"UPDATE {table} SET {column} = CAST(:body AS jsonb){cleared}"
                        " WHERE ctid = CAST(CAST(:id AS text) AS tid)"
                    ),
                    {"body": json.dumps(rewritten), "id": row_id},
                )


def _overrides(way: Any) -> None:
    """An occurrence that kept its own values of the initiative's fields keeps
    them as its own tags, or the other ``way`` its own tags as its own fields.
    Going up, ``properties`` named those fields alone: no calendar had
    properties of its own."""
    if way is _UP:
        kept, where = (
            "array_replace(overridden_fields, 'properties', 'tags')",
            "properties",
        )
    else:
        kept, where = "overridden_fields || '{properties}'::text[]", "tags"
    with _unforced("calendar_events"):
        op.execute(
            f"UPDATE calendar_events SET overridden_fields ="
            f" ARRAY(SELECT DISTINCT f FROM unnest({kept}) f ORDER BY f)"
            f" WHERE '{where}' = ANY (overridden_fields)"
        )


def downgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _downgrade, commit_each=op.get_context())
    for function in ("fn_tag_reshape", "fn_tag_uses", "fn_tag_value_initiative"):
        op.execute(f"DROP FUNCTION IF EXISTS public.{function}()")


#: The policies that read what this revision adds, which the next boot of the
#: release before renders again as it had them.
_ADDED_READERS = f"""
    SELECT DISTINCT p.polname, p.polrelid::regclass::text
    FROM pg_depend d JOIN pg_policy p ON p.oid = d.objid
    LEFT JOIN pg_attribute a ON a.attrelid = d.refobjid AND a.attnum = d.refobjsubid
    WHERE d.classid = 'pg_policy'::regclass AND (
      d.refobjid IN (to_regclass('tag_values'), to_regclass('tag_uses'))
      OR d.refobjid = to_regclass('tags')
        AND a.attname IN ({", ".join(f"'{c}'" for c in _TAG_COLUMNS)})
      OR d.refobjid = to_regclass('metadata_definitions')
        AND a.attname IN ('owner', 'owner_id')
      OR d.refobjid IN (to_regprocedure('tag_reaches(integer, integer)')::oid,
        to_regprocedure('tag_sets_up(integer)')::oid))
"""


def _downgrade() -> None:
    bind = op.get_bind()
    if not bind.execute(sa.text("SELECT to_regclass('tag_values')")).scalar():
        return  # never upgraded, or undone on a run that stopped later
    for policy, table in bind.execute(sa.text(_ADDED_READERS)).all():
        op.execute(f'DROP POLICY IF EXISTS "{policy}" ON {table}')
    # Who reshapes a tag, and a trashed initiative's freezing its tags.
    for trigger in bind.execute(
        sa.text(
            "SELECT tgname FROM pg_trigger WHERE tgrelid = to_regclass('tags')"
            " AND NOT tgisinternal"
            " AND (tgname = 'tr_tags_reshape' OR tgname LIKE 'tr_tags_frozen%')"
        )
    ).scalars():
        op.execute(f'DROP TRIGGER "{trigger}" ON tags')
    _owner_columns()
    fields = _tags_to_fields(bind)
    _values_to_links(bind)
    _repoint(bind, fields, _DOWN)
    _overrides(_DOWN)
    op.execute("DROP TABLE tag_uses, tag_values")
    op.execute(
        "DROP FUNCTION IF EXISTS tag_reaches(integer, integer), tag_sets_up(integer)"
    )
    op.execute("DROP INDEX ix_tags_name_unique")
    op.execute(
        "ALTER TABLE tags " + ", ".join(f"DROP COLUMN {c}" for c in _TAG_COLUMNS)
    )
    op.execute(
        "CREATE UNIQUE INDEX ix_tags_name_unique ON tags (lower((name)::text))"
        " WHERE deleted_at IS NULL"
    )


def _owner_columns() -> None:
    """A project's or a collection's field named by its own column again, and
    held to its owner by a key; any other tool's properties go, with their
    values."""
    with _unforced("metadata_definitions", "metadata_values"):
        op.execute(
            "DELETE FROM metadata_values mv USING metadata_definitions md"
            " WHERE mv.property_id = md.id"
            " AND md.owner NOT IN ('project', 'collection')"
        )
        op.execute(
            "DELETE FROM metadata_definitions"
            " WHERE owner NOT IN ('project', 'collection')"
        )
        op.execute(
            "ALTER TABLE metadata_definitions"
            " ADD COLUMN project_id integer, ADD COLUMN collection_id integer"
        )
        op.execute(
            "UPDATE metadata_definitions SET"
            " project_id = CASE WHEN owner = 'project' THEN owner_id END,"
            " collection_id = CASE WHEN owner = 'collection' THEN owner_id END"
            " WHERE owner IS NOT NULL"
        )
    op.execute(
        "ALTER TABLE metadata_definitions"
        " DROP CONSTRAINT ck_metadata_definitions_one_owner,"
        " DROP CONSTRAINT IF EXISTS ck_metadata_definitions_owner,"
        " DROP COLUMN owner, DROP COLUMN owner_id,"
        " ADD CONSTRAINT ck_metadata_definitions_one_owner CHECK"
        " (num_nonnulls(project_id, collection_id, install_id, form_version_id) <= 1),"
        " ADD CONSTRAINT fk_metadata_definitions_project"
        " FOREIGN KEY (project_id, initiative_id)"
        " REFERENCES projects (id, initiative_id) ON DELETE CASCADE,"
        " ADD CONSTRAINT fk_metadata_definitions_collection"
        " FOREIGN KEY (collection_id, initiative_id)"
        " REFERENCES collections (id, initiative_id) ON DELETE CASCADE"
    )
    for column in ("project_id", "collection_id"):
        op.execute(
            f"CREATE INDEX ix_metadata_definitions_{column}"
            f" ON metadata_definitions ({column})"
        )
        op.execute(
            f"CREATE UNIQUE INDEX ix_metadata_definitions_{column.removesuffix('_id')}"
            f"_lower_name ON metadata_definitions ({column}, lower((name)::text))"
            f" WHERE {column} IS NOT NULL"
        )
    op.execute(
        "CREATE UNIQUE INDEX ix_metadata_definitions_initiative_lower_name"
        " ON metadata_definitions (initiative_id, lower((name)::text))"
        " WHERE project_id IS NULL AND collection_id IS NULL AND install_id IS NULL"
    )


def _tags_to_fields(bind: sa.engine.Connection) -> dict[int, int]:
    """Each live tag of an initiative made one of its fields under a new id,
    above every id either table holds, with its values and their history; one
    holding no value is a checkbox. A trashed one goes with its values, since
    a field is never trashed. The new id of each, by the tag's."""
    with _unforced("tags", "metadata_definitions", "metadata_values", "revisions"):
        bind.execute(
            sa.text(
                "DELETE FROM revisions r USING tags t WHERE r.source = 'tag_values'"
                " AND (r.source_row ->> 'tag_id')::integer = t.id"
                " AND t.initiative_id IS NOT NULL AND t.deleted_at IS NOT NULL"
            )
        )
        bind.execute(
            sa.text(
                "DELETE FROM tags WHERE initiative_id IS NOT NULL"
                " AND deleted_at IS NOT NULL"
            )
        )
        tags = list(
            bind.execute(
                sa.text(
                    "SELECT id FROM tags WHERE initiative_id IS NOT NULL ORDER BY id"
                )
            ).scalars()
        )
        if not tags:
            return {}
        above = bind.execute(
            sa.text(
                "SELECT GREATEST((SELECT COALESCE(max(id), 0) FROM tags),"
                " (SELECT COALESCE(max(id), 0) FROM metadata_definitions))"
            )
        ).scalar_one()
        moved = {tag: above + n for n, tag in enumerate(tags, start=1)}
        op.execute(
            "CREATE TEMPORARY TABLE moved_tags"
            " (tag_id integer PRIMARY KEY, property_id integer NOT NULL)"
            " ON COMMIT DROP"
        )
        bind.execute(
            sa.text("INSERT INTO moved_tags VALUES (:t, :p)"),
            [{"t": t, "p": p} for t, p in moved.items()],
        )
        bind.execute(
            sa.text(
                "INSERT INTO metadata_definitions (id, initiative_id, name, color,"
                " type, position, options, currency, counter, created_by,"
                " created_by_kind, created_at, updated_at)"
                " SELECT m.property_id, t.initiative_id, t.name, t.color,"
                " COALESCE(t.type, 'checkbox'), t.position, t.options, t.currency,"
                " t.counter, t.created_by, t.created_by_kind, t.created_at,"
                " t.updated_at"
                " FROM tags t JOIN moved_tags m ON m.tag_id = t.id"
            )
        )
        bind.execute(
            sa.text(
                "SELECT setval(pg_get_serial_sequence('metadata_definitions', 'id'),"
                " (SELECT max(id) FROM metadata_definitions))"
            )
        )
        bind.execute(
            sa.text(
                f"INSERT INTO metadata_values (entity_type, entity_id, property_id,"
                f" {_VALUES}, created_at, updated_at)"
                f" SELECT tv.entity_type, tv.entity_id, m.property_id,"
                f" {', '.join('tv.' + c.strip() for c in _VALUES.split(','))},"
                " tv.created_at, tv.updated_at"
                " FROM tag_values tv JOIN moved_tags m ON m.tag_id = tv.tag_id"
            )
        )
        bind.execute(
            sa.text(
                "UPDATE revisions r SET source = 'metadata_values', source_row ="
                " (r.source_row - 'tag_id' - 'initiative_id')"
                " || jsonb_build_object('property_id', m.property_id)"
                " FROM moved_tags m WHERE r.source = 'tag_values'"
                " AND (r.source_row ->> 'tag_id')::integer = m.tag_id"
            )
        )
        bind.execute(
            sa.text("DELETE FROM tags t USING moved_tags m WHERE t.id = m.tag_id")
        )
    return moved


def _values_to_links(bind: sa.engine.Connection) -> None:
    """Each community tag on a thing a ``tagged_with`` link again, with its
    history; what the tag held there goes, as no link holds a value."""
    with _unforced("relationships", "revisions"):
        op.execute(
            "ALTER TABLE relationships DROP CONSTRAINT ck_relationships_type,"
            " ADD CONSTRAINT ck_relationships_type CHECK"
            f" (relationship_type IN ({_TYPES}, 'tagged_with'))"
        )
        bind.execute(
            sa.text(
                "INSERT INTO relationships (source_type, source_id,"
                " relationship_type, target_type, target_id, provenance,"
                " created_at, created_by_kind)"
                " SELECT entity_type, entity_id, 'tagged_with', 'tag', tag_id,"
                " 'manual', created_at, 'system' FROM tag_values"
            )
        )
        bind.execute(
            sa.text(
                "UPDATE revisions SET source = 'relationships', source_row ="
                " jsonb_build_object('source_type', source_row -> 'entity_type',"
                " 'source_id', source_row -> 'entity_id',"
                " 'relationship_type', 'tagged_with', 'target_type', 'tag',"
                " 'target_id', source_row -> 'tag_id')"
                " WHERE source = 'tag_values'"
            )
        )
