"""Properties are named properties

What a tool owns beside its tags is its properties, so the tables are named
for them, as the tags beside them are ``tags`` and ``tag_values``. In
``guild_template`` and every ``guild_<id>``, ``metadata_definitions`` becomes
``properties`` and ``metadata_values`` becomes ``property_values``. Their
sequence, constraints, indexes and triggers take the new names with them,
those the registries render included, so the next boot's render finds them
under the names it gives and adds no second copy. An item's history names the
table a change came from (``revisions.source``), and a dashboard's statements
read the datasets by the tables' names: both are respelled, a statement's
words outside its quoted literals and the dataset a built one reads, so a
title or a literal spelled as a table stays as it was written.
``public.metadata_type`` is ``public.property_type``.

Revision ID: 20261226_0678
Revises: 20261226_0677
Create Date: 2026-12-26
"""

import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from alembic import op
from sqlalchemy import text

from app.db.guild_migrations import run_for_each_guild_schema

revision = "20261226_0678"
down_revision = "20261226_0677"
branch_labels = None
depends_on = None

#: (old name, new name), the definitions' table first.
_TABLES = (
    ("metadata_definitions", "properties"),
    ("metadata_values", "property_values"),
)


def _type(old: str, new: str) -> str:
    """The shared enum ``old`` as ``new``. It is one type for every schema, so
    the first schema renames it and the rest find it renamed."""
    return f"""
    DO $$
    BEGIN
      IF to_regtype('public.{old}') IS NOT NULL THEN
        ALTER TYPE public.{old} RENAME TO {new};
      END IF;
    END $$;
    """


def _rename(old: str, new: str) -> str:
    """The table ``old`` as ``new``, and every object named after it."""
    return f"""
    DO $$
    DECLARE r record;
    BEGIN
      IF to_regclass('{old}') IS NULL THEN
        RETURN;
      END IF;
      ALTER TABLE {old} RENAME TO {new};
      ALTER SEQUENCE IF EXISTS {old}_id_seq RENAME TO {new}_id_seq;
      FOR r IN SELECT conname FROM pg_constraint
               WHERE conrelid = '{new}'::regclass AND strpos(conname, '{old}') > 0 LOOP
        EXECUTE format('ALTER TABLE {new} RENAME CONSTRAINT %I TO %I',
                       r.conname, replace(r.conname, '{old}', '{new}'));
      END LOOP;
      FOR r IN SELECT c.relname FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
               WHERE i.indrelid = '{new}'::regclass AND strpos(c.relname, '{old}') > 0 LOOP
        EXECUTE format('ALTER INDEX %I RENAME TO %I',
                       r.relname, replace(r.relname, '{old}', '{new}'));
      END LOOP;
      FOR r IN SELECT tgname FROM pg_trigger
               WHERE tgrelid = '{new}'::regclass AND NOT tgisinternal
                 AND strpos(tgname, '{old}') > 0 LOOP
        EXECUTE format('ALTER TRIGGER %I ON {new} RENAME TO %I',
                       r.tgname, replace(r.tgname, '{old}', '{new}'));
      END LOOP;
    END $$;
    """


@contextmanager
def _unforced(*tables: str) -> Iterator[None]:
    """Row security lifted from ``tables`` and their user triggers held for
    the statements inside: it binds this revision's own role, and nothing
    about the rows changed but a spelling. A failure rolls the whole revision
    back, so nothing is restored on that path."""
    bind = op.get_bind()
    forced = [
        table
        for table in tables
        if bind.execute(
            text(
                "SELECT relforcerowsecurity FROM pg_class WHERE oid = to_regclass(:t)"
            ),
            {"t": table},
        ).scalar()
    ]
    for table in forced:
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    for table in tables:
        op.execute(f"ALTER TABLE {table} DISABLE TRIGGER USER")
    yield
    for table in tables:
        op.execute(f"ALTER TABLE {table} ENABLE TRIGGER USER")
    for table in forced:
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def _read_as(value: Any, old: str, new: str) -> Any:
    """A dashboard's definition reading the dataset ``old`` as ``new``: in a
    binding's statement (``sql``), the word outside a quoted literal, and the
    dataset its builder's description (``spec``) reads."""
    if isinstance(value, list):
        return [_read_as(each, old, new) for each in value]
    if not isinstance(value, dict):
        return value
    read = {key: _read_as(each, old, new) for key, each in value.items()}
    if isinstance(read.get("sql"), str):
        read["sql"] = re.sub(
            rf"'(?:[^']|'')*'|\b{old}\b",
            lambda found: new if found.group(0) == old else found.group(0),
            read["sql"],
        )
    spec = read.get("spec")
    if isinstance(spec, dict) and spec.get("dataset") == old:
        read["spec"] = {**spec, "dataset": new}
    return read


def _respell(names: tuple[tuple[str, str], ...]) -> None:
    """What names a table by its name, under ``names``' second names."""
    bind = op.get_bind()
    with _unforced("revisions", "dashboards"):
        for old, new in names:
            op.execute(f"UPDATE revisions SET source = '{new}' WHERE source = '{old}'")
            rows = bind.execute(
                text(
                    "SELECT id, definition FROM dashboards"
                    " WHERE CAST(definition AS text) ~ :word"
                ),
                {"word": rf"\m{old}\M"},
            ).all()
            for row in rows:
                read = _read_as(row.definition, old, new)
                if read != row.definition:
                    bind.execute(
                        text(
                            "UPDATE dashboards SET definition = CAST(:d AS jsonb)"
                            " WHERE id = :id"
                        ),
                        {"d": json.dumps(read), "id": row.id},
                    )


def _apply_upgrade() -> None:
    op.execute(_type("metadata_type", "property_type"))
    for old, new in _TABLES:
        op.execute(_rename(old, new))
    _respell(_TABLES)


def _apply_downgrade() -> None:
    back = tuple((new, old) for old, new in reversed(_TABLES))
    for old, new in back:
        op.execute(_rename(old, new))
    _respell(back)
    op.execute(_type("property_type", "metadata_type"))


def upgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _apply_upgrade)


def downgrade() -> None:
    run_for_each_guild_schema(op.get_bind(), _apply_downgrade)
