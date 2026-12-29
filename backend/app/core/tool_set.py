"""The tools a community's database rules are rendered from.

Every renderer that writes a community's rules (its row security, its gate
functions, its freeze and search triggers, its plug-in grants and its registry
CHECKs) reads a :class:`ToolSet` handed to it, rather than the ``Tool`` enum.
A record holds what those renderers read about one tool: its names, its
record (:class:`~app.core.tools.ToolSpec`), its tables as SQLAlchemy tables,
the kinds that live inside it and its permission keys.

:data:`BUILTIN_TOOLS` is the set every community has, in enum order: one
record per :data:`~app.core.tools.TOOL_SPECS` entry, its tables taken from the
model metadata.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from functools import cached_property
from typing import Any

from sqlalchemy import Table
from sqlmodel import SQLModel

import app.db.base  # noqa: F401  # every model on the metadata
from app.core.relationships import ENDPOINT_CODES
from app.core.tools import KINDS, Kind, Tool, ToolRefusals, ToolSpec

#: The ``info`` key of a tool plug-in's table holding its declaration: the
#: tool's block, or the item's.
DECLARED = "declared"


@dataclass(frozen=True, eq=False)
class ToolRecord(ToolRefusals):
    """One tool, as the renderers read it, and as the refusals about it name
    it."""

    #: Its kind, as a row names it (``resource_grants.resource_type``).
    kind: str
    #: The spelling every derived name uses (its table, its admin surface).
    plural: str
    spec: ToolSpec
    #: Its own table.
    table: Table
    #: The tables inside it whose rows are read and written as their parent in
    #: the tool is (``ToolSpec.item_tables``).
    items: tuple[Table, ...]
    #: The kinds that live inside it.
    children: tuple[Kind, ...]
    #: Its switch in each initiative, and the role key gating viewing it.
    view_permission: str
    #: The role key gating creating it.
    create_permission: str
    #: Its auto-pin in each initiative, an ``initiative_rules`` row with no
    #: role.
    pin_key: str
    #: The resource its plug-in scopes name.
    scope: str

    @property
    def value(self) -> str:
        """Its kind, as a refusal names it."""
        return self.kind

    @property
    def declaration(self) -> Mapping[str, Any]:
        """A tool plug-in's ``tool`` block, as its definition declares it: its
        fields, items and actions. Empty for a built-in tool."""
        return self.table.info.get(DECLARED, {})

    @property
    def kind_tables(self) -> dict[str, str]:
        """Its kind and each kind inside it, with the table its ids point
        at."""
        return {self.kind: self.table.name} | {
            child.value: child.table for child in self.children
        }

    @property
    def listing_uid(self) -> str:
        """The listing uid of the tool plug-in that brings it, as its kind
        carries it in lower case."""
        return self.kind.partition(".")[2].upper()

    @property
    def installed(self) -> bool:
        """Whether a tool plug-in brings it: its tables are built from its
        declaration rather than from a model."""
        return self.table.metadata is not SQLModel.metadata


@dataclass(frozen=True, eq=False)
class ToolSet:
    """The tools of one community, in the order the renderers list them."""

    records: tuple[ToolRecord, ...]
    #: What the community's installed tool plug-ins are
    #: (``app.db.plugin_tools.tools_digest``); None for the built-in tools
    #: alone.
    digest: str | None = None

    def __iter__(self) -> Iterator[ToolRecord]:
        return iter(self.records)

    @cached_property
    def by_kind(self) -> dict[str, ToolRecord]:
        return {record.kind: record for record in self.records}

    @cached_property
    def by_table(self) -> dict[str, ToolRecord]:
        """Each tool by the name of its own table."""
        return {record.table.name: record for record in self.records}

    @cached_property
    def _columns(self) -> dict[str, frozenset[str]]:
        return {
            table.name: frozenset(table.c.keys())
            for record in self.records
            for table in (record.table, *record.items)
        }

    @cached_property
    def installed_tables(self) -> tuple[Table, ...]:
        """The installed tools' tables, each tool's own before its items."""
        return tuple(
            table
            for record in self.installed
            for table in (record.table, *record.items)
        )

    @cached_property
    def tables(self) -> dict[str, Table]:
        """Every table of the community by name: the models', then the
        installed tools'."""
        return {
            **SQLModel.metadata.tables,
            **{table.name: table for table in self.installed_tables},
        }

    def tables_carrying(self, column: str) -> frozenset[str]:
        """Every tool's own table and item table that has ``column``: what a
        rule derived from a mixin reads of a tool built from no model."""
        return frozenset(
            table for table, columns in self._columns.items() if column in columns
        )

    @cached_property
    def installed(self) -> tuple[ToolRecord, ...]:
        """The tools an installed tool plug-in brings."""
        return tuple(record for record in self.records if record.installed)

    @cached_property
    def item_parents(self) -> dict[str, str]:
        """Each installed tool's item kind, and the kind of the table its rows
        sit under: the tool's own, or another item's."""
        parents: dict[str, str] = {}
        kinds = self.table_kinds
        for record in self.installed:
            for item in record.items:
                (parent,) = (
                    kinds[fk.column.table.name]
                    for fk in item.foreign_keys
                    if fk.column.table.name in kinds
                )
                parents[kinds[item.name]] = parent
        return parents

    @cached_property
    def property_items(self) -> dict[str, tuple[str, str, str]]:
        """Each kind that carries the properties of the tool it is inside
        (``Kind.properties``), with that tool's kind, its own table and the
        column naming the tool, which points at the tool's own table."""
        kinds = self.table_kinds
        carrying = {kind.table for kind in self.child_kinds if kind.properties}
        return {
            kinds[item.name]: (record.kind, item.name, fk.parent.name)
            for record in self.records
            for item in record.items
            if item.name in carrying
            for fk in item.foreign_keys
            if fk.column.table is record.table and fk.column.name == "id"
        }

    @cached_property
    def item_property_owners(self) -> tuple[str, ...]:
        """What gives the items inside it properties: each tool whose items
        carry them (:attr:`property_items`), and a collection, whose files
        do."""
        owners = (owner for owner, _, _ in self.property_items.values())
        return (*dict.fromkeys(owners), "collection")

    @cached_property
    def property_owners(self) -> tuple[str, ...]:
        """What a property may belong to: every tool, whose own properties are
        on itself, then a collection."""
        *tools, collection = self.item_property_owners
        kinds = (record.kind for record in self.records)
        return (*dict.fromkeys((*tools, *kinds)), collection)

    @cached_property
    def child_kinds(self) -> tuple[Kind, ...]:
        """Every kind inside a tool: the built-in ones in the order
        :data:`~app.core.tools.KINDS` declares them, then the rest."""
        order = {kind: i for i, kind in enumerate(KINDS)}
        return tuple(
            sorted(
                (kind for record in self.records for kind in record.children),
                key=lambda kind: order.get(kind.value, len(order)),
            )
        )

    @cached_property
    def kind_tables(self) -> dict[str, str]:
        """Every tool and everything inside one, keyed by its wire name, with
        the table its ids point at: what the tables that name a piece of
        content by ``(entity_type, entity_id)`` take."""
        return {
            **{record.kind: record.table.name for record in self.records},
            **{kind.value: kind.table for kind in self.child_kinds},
        }

    @cached_property
    def table_kinds(self) -> dict[str, str]:
        """The kind each table of :attr:`kind_tables` keeps, by its name."""
        return {table: kind for kind, table in self.kind_tables.items()}

    @cached_property
    def tool_of(self) -> dict[str, ToolRecord]:
        """The tool each kind of :attr:`kind_tables` is or lives in."""
        return {kind: record for record in self.records for kind in record.kind_tables}

    @cached_property
    def content_kinds(self) -> tuple[str, ...]:
        """Every tool, then everything that lives inside one."""
        return tuple(self.kind_tables)

    @cached_property
    def kind_codes(self) -> dict[str, int]:
        """Every tool's kind and every kind inside one, and its code."""
        return {r.kind: r.spec.code for r in self.records} | {
            kind.value: kind.code for kind in self.child_kinds
        }

    @cached_property
    def endpoint_codes(self) -> dict[str, int]:
        """Everything an edge may name and its code: a built-in end
        (``app.core.relationships.ENDPOINT_CODES``), and every kind of
        :attr:`kind_codes`."""
        return ENDPOINT_CODES | self.kind_codes

    @cached_property
    def comment_targets(self) -> tuple[str, ...]:
        """What a comment may be said on: the kinds inside a tool that take
        comments, then every tool."""
        return tuple(k.value for k in self.child_kinds if k.commentable) + tuple(
            r.kind for r in self.records
        )


def _builtin(tool: Tool) -> ToolRecord:
    tables = SQLModel.metadata.tables
    return ToolRecord(
        kind=tool.value,
        plural=tool.plural,
        spec=tool.spec,
        table=tables[tool.plural],
        items=tuple(tables[name] for name in tool.spec.item_tables),
        children=tuple(kind for kind in KINDS.values() if kind.parent is tool),
        view_permission=tool.view_permission,
        create_permission=tool.create_permission,
        pin_key=tool.pin_key,
        scope=tool.scope,
    )


#: How many tool sets a process keeps, and how many renders of each thing
#: rendered per set: communities whose tool plug-ins are the same versions
#: share one set, so this bounds the variety, not the communities.
KEPT_TOOL_SETS = 64

#: The tools every community has.
BUILTIN_TOOLS = ToolSet(tuple(_builtin(tool) for tool in Tool))
