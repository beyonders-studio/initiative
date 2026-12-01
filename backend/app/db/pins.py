"""An initiative's pins, as the database keeps them in step with its tools.

Every tool's own table carries one trigger (``tr_<table>_pin``), rendered at
start from the community's tools, the built-in ones and each installed tool
plug-in's alike, so a new tool needs nothing of its own:

- **A tool made** in an initiative whose auto-pin for its kind is on (its
  ``initiative_rules`` row with no role, keyed by the tool's ``pin_key``) is
  pinned there. A template is not, and its table's trigger never fires for
  one.
- **A tool moved** to another initiative is unpinned: its pin was the old
  initiative's.
- **A tool made a template** is unpinned: a template is never pinned.

The pins' own policies admit these writes (``app.db.initiative_rls``); the
initiative's managers write the rest (``app.services.tenant.pins``).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.db.names import object_name

if TYPE_CHECKING:
    from app.core.tool_set import ToolSet

_SECTION = """\
-- ===========================================================================
-- Pins (app.db.pins): a tool is pinned to its initiative's sidebar as it is
-- made, where the initiative pins its kind, and unpinned as it moves away.
-- ==========================================================================="""

#: Attached to each tool's own table with its kind and its auto-pin key, and,
#: on a table that holds templates, once more with ``unpin`` for a row made one.
#: Shared, in ``public``; the pin lands in the schema the trigger fired in.
PIN_WHAT_IT_CREATES = """
CREATE OR REPLACE FUNCTION public.fn_pin_what_it_creates() RETURNS trigger
    LANGUAGE plpgsql AS $pin$
BEGIN
    IF TG_NARGS > 2 AND TG_ARGV[2] = 'unpin' THEN
        EXECUTE format(
            'DELETE FROM %I.initiative_pins'
            ' WHERE entity_type = $1 AND entity_id = $2',
            TG_TABLE_SCHEMA
        ) USING TG_ARGV[0], NEW.id;
        RETURN NULL;
    END IF;
    IF TG_OP = 'UPDATE' THEN
        IF NEW.initiative_id IS DISTINCT FROM OLD.initiative_id THEN
            EXECUTE format(
                'DELETE FROM %I.initiative_pins'
                ' WHERE entity_type = $1 AND entity_id = $2',
                TG_TABLE_SCHEMA
            ) USING TG_ARGV[0], NEW.id;
        END IF;
        RETURN NULL;
    END IF;
    IF NEW.initiative_id IS NULL THEN
        RETURN NULL;
    END IF;
    EXECUTE format(
        'INSERT INTO %1$I.initiative_pins (initiative_id, entity_type, entity_id)'
        ' SELECT $1, $2, $3'
        ' WHERE EXISTS (SELECT 1 FROM %1$I.initiative_rules r'
        '   WHERE r.initiative_id = $1 AND r.initiative_role_id IS NULL'
        '     AND r.install_id IS NULL AND r.key = $4 AND r.enabled)'
        ' ON CONFLICT (entity_type, entity_id) DO NOTHING',
        TG_TABLE_SCHEMA
    ) USING NEW.initiative_id, TG_ARGV[0], NEW.id, TG_ARGV[1];
    RETURN NULL;
END;
$pin$;
"""


def pin_triggers(table: str, kind: str, pin_key: str, *, templates: bool) -> list[str]:
    """The triggers that keep ``table``'s rows pinned as their initiative
    says. A table that holds ``templates`` leaves them out, and unpins a row
    as it becomes one: a template is never pinned."""
    when = " WHEN (NOT NEW.is_template)" if templates else ""
    pins = (
        f"CREATE OR REPLACE TRIGGER {object_name('tr', table, 'pin')}"
        f" AFTER INSERT OR UPDATE OF initiative_id ON {table} FOR EACH ROW{when}"
        f" EXECUTE FUNCTION public.fn_pin_what_it_creates('{kind}', '{pin_key}');"
    )
    if not templates:
        return [pins]
    unpins = (
        f"CREATE OR REPLACE TRIGGER {object_name('tr', table, 'unpin_template')}"
        f" AFTER UPDATE OF is_template ON {table} FOR EACH ROW"
        " WHEN (NEW.is_template AND NOT OLD.is_template)"
        f" EXECUTE FUNCTION public.fn_pin_what_it_creates('{kind}', '{pin_key}', 'unpin');"
    )
    return [pins, unpins]


def render_pins_ddl(tools: ToolSet) -> str:
    """The function, then one trigger on each tool's own table. Run with the
    search_path on the community's schema."""
    triggers = [
        trigger
        for tool in tools
        for trigger in pin_triggers(
            tool.table.name,
            tool.kind,
            tool.pin_key,
            templates="is_template" in tool.table.c,
        )
    ]
    return "\n".join([_SECTION, PIN_WHAT_IT_CREATES, *triggers])
