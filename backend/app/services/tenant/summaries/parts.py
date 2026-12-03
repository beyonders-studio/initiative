"""The parts every kind's reader fills its summary from: who asked, a thing's
tags and properties as fields, its words, and a page or a sheet cut to the
section the summary names."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from openpyxl.utils import get_column_letter
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.identity_boundary import STORED_MENTION
from app.core.messages import QueryMessages
from app.core.references import (
    REFERENCE_NODES,
    TEXT_REFERENCE,
    reference_as_text,
    text_node,
)
from app.db.session import GuildContext
from app.models.platform.user import User
from app.models.tenant.metadata import PLUGIN_ONLY_TYPES, MetadataType
from app.schemas.tenant.summary import (
    SummaryField,
    SummaryTable,
    SummaryTableColumn,
    SummaryText,
    SummaryThing,
)
from app.services.export import values
from app.services.export.i18n import et, export_locale
from app.services.fields.spec import ControlKind
from app.services.import_engine.mentions import mention_namer
from app.services.query import sheets
from app.services.query.resolve import QueryError, SheetCall
from app.services.tenant.dashboard_definition import MAX_SECTION_LENGTH
from app.services.tenant.wikis import page_headings

#: How much of a page a summary carries, as the editor's JSON; the page is cut
#: at the last whole block that fits.
MAX_PAGE_BYTES = 256_000
#: How much of one field's words a summary carries.
MAX_FIELD_TEXT = 500
#: A table's bounds, as the scene's table node holds them.
MAX_TABLE_COLUMNS = 32
MAX_TABLE_CELLS = 10_000

_MENTION_NODES = frozenset({"mention", "custom-mention"})


@dataclass(frozen=True)
class Asked:
    """The thing a summary names, and who is reading it."""

    session: AsyncSession
    kind: str
    id: int
    section: dict[str, Any] | None
    user: User | None
    context: GuildContext

    @property
    def locale(self) -> str:
        return export_locale(self.user)

    @property
    def former(self) -> str:
        """What somebody no longer in the community is called."""
        return et("fallback.formerMember", self.locale)

    def thing(self, anchor: str | None = None) -> SummaryThing:
        return self.item(self.kind, self.id, anchor)

    def item(self, kind: str, item_id: int, anchor: str | None = None) -> SummaryThing:
        return SummaryThing(
            community_id=self.context.guild_id, kind=kind, id=item_id, anchor=anchor
        )


def ms(value: Any) -> float | None:
    """A moment, or a day at UTC midnight, as epoch milliseconds."""
    if isinstance(value, str):
        try:
            value = (
                date.fromisoformat(value)
                if len(value) == 10
                else datetime.fromisoformat(value)
            )
        except ValueError:
            return None
    if isinstance(value, datetime):
        aware = value if value.tzinfo else value.replace(tzinfo=UTC)
        return aware.timestamp() * 1000
    if isinstance(value, date):
        return (
            datetime(value.year, value.month, value.day, tzinfo=UTC).timestamp() * 1000
        )
    return None


def field(
    key: str, type_: str, value: Any, *, late: bool = False
) -> list[SummaryField]:
    """One of the tool's own fields, or none when it has no value."""
    if value is None or value == "" or value == []:
        return []
    if isinstance(value, str):
        value = value[:MAX_FIELD_TEXT]
    return [SummaryField(key=key, type=type_, value=value, late=late)]  # type: ignore[arg-type]


def tagged(asked: Asked, row: Any) -> list[SummaryField]:
    """A thing's tags, then each of its properties that has a value, by its
    own name: what the row's annotations put on it."""
    found = field(
        "tags", "names", [tag.name for tag in getattr(row, "tags", None) or ()]
    )
    for prop in getattr(row, "properties", None) or ():
        found.extend(_property(prop, asked.locale))
    return found


def _property(prop: Any, locale: str) -> list[SummaryField]:
    if prop.value is None or prop.value == []:
        return []
    kind = prop.type
    if kind in (MetadataType.date, MetadataType.datetime):
        type_, value = ("day" if kind is MetadataType.date else "date"), ms(prop.value)
    elif kind is MetadataType.checkbox:
        type_, value = "boolean", bool(prop.value)
    elif kind is MetadataType.multi_select:
        labels = {option.value: option.label for option in prop.options or ()}
        type_, value = "names", [labels.get(each, each) for each in prop.value]
    else:
        value = (
            values.plugin_value(prop.value, kind.value, locale, None)
            if kind in PLUGIN_ONLY_TYPES
            else values.property_value(prop, locale, None)
        )
        type_ = "number" if isinstance(value, int | float) else "text"
        if isinstance(value, str):
            value = value[:MAX_FIELD_TEXT]
    if value is None or value == "":
        return []
    return [SummaryField(label=prop.name, type=type_, value=value)]  # type: ignore[arg-type]


def _plain_words(text: str) -> str:
    """Markdown with each mention as ``@Name`` and each reference as its words."""
    named = STORED_MENTION.sub(lambda match: f"@{match.group(1)}", text)
    return TEXT_REFERENCE.sub(lambda match: match.group(2), named)


async def plain(asked: Asked, texts: list[str]) -> list[str]:
    """Lines of words, each mention named as it reads now and each reference
    as its words."""
    named = await mention_namer(asked.session, texts, missing=asked.former)
    return [_plain_words(named(text)) for text in texts]


async def described(asked: Asked, markdown: str | None) -> SummaryText | None:
    """A description, its mentions named as they read now."""
    if not markdown or not markdown.strip():
        return None
    named = await mention_namer(asked.session, markdown, missing=asked.former)
    return SummaryText(markdown=_plain_words(named(markdown)))


def _words(node: Any) -> Any:
    """A page's node with every mention and reference as the words it reads
    as, so a summary draws no live chips and no embeds."""
    if not isinstance(node, dict):
        return node
    kind = node.get("type")
    if kind in REFERENCE_NODES:
        return reference_as_text(node)
    if kind in _MENTION_NODES:
        name = str(node.get("text") or "")
        return text_node(
            name if name.startswith("@") else f"@{name}", node.get("format") or 0
        )
    children = node.get("children")
    if isinstance(children, list):
        return {**node, "children": [_words(child) for child in children]}
    return node


async def page(asked: Asked, content: Any) -> tuple[dict[str, Any], str | None]:
    """A page's parts of a summary, cut to the section it names, and the
    anchor of that section's heading.

    A section is a heading at the top level of the page, the nth of those
    with its words, and runs to the next top-level heading of the same or a
    higher level."""
    root = content.get("root") if isinstance(content, dict) else None
    if not isinstance(root, dict):
        return {}, None
    blocks = [node for node in root.get("children") or () if isinstance(node, dict)]
    headings = [
        (index, found[0])
        for index, node in enumerate(blocks)
        if node.get("type") == "heading" and (found := page_headings([node]))
    ]
    # A heading too long to name a section by is not offered. Headings alike
    # are alike in length, so leaving one out counts the others the same.
    parts: dict[str, Any] = {
        "sections": [
            heading["text"]
            for _, heading in headings
            if len(heading["text"]) <= MAX_SECTION_LENGTH
        ]
    }
    anchor = None
    wanted = (asked.section or {}).get("heading")
    if isinstance(wanted, str):
        matches = [(i, h) for i, h in headings if h["text"] == wanted]
        occurrence = int((asked.section or {}).get("occurrence") or 1)
        if len(matches) < occurrence:
            return {**parts, "section_missing": True}, None
        start, heading = matches[occurrence - 1]
        end = next(
            (i for i, h in headings if i > start and h["level"] <= heading["level"]),
            len(blocks),
        )
        blocks = blocks[start:end]
        anchor = heading["anchor"] or None
    named = await mention_namer(asked.session, blocks, missing=asked.former)
    kept: list[Any] = []
    size = 0
    for block in named(blocks):
        block = _words(block)
        size += len(json.dumps(block, separators=(",", ":"), default=str))
        if size > MAX_PAGE_BYTES:
            break
        kept.append(block)
    text = SummaryText(
        doc={"root": {**root, "children": kept}}, truncated=len(kept) < len(blocks)
    )
    return {**parts, "text": text}, anchor


#: What a sheet too big to read whole is read to: the columns the table
#: draws, and as many rows as it draws at its widest.
_SHEET_CELLS = (
    f"A1:{get_column_letter(MAX_TABLE_COLUMNS)}"
    f"{MAX_TABLE_CELLS // MAX_TABLE_COLUMNS + 1}"
)


async def sheet(asked: Asked, file_id: int) -> dict[str, Any]:
    """A spreadsheet's parts of a summary: the sheet the section names, or
    the first visible one, as a table, read as ``sheet()`` reads it."""
    wanted = (asked.section or {}).get("sheet")
    quoted = "'" + wanted.replace("'", "''") + "'" if isinstance(wanted, str) else None

    async def read(range_: str | None) -> Any:
        call = SheetCall(file=file_id, range=range_)
        return (await sheets.read(asked.session, [call], asked.context.guild_id))[call]

    cut = False
    try:
        try:
            found = await read(quoted)
        except QueryError as refused:
            if refused.code != QueryMessages.SHEET_RANGE_TOO_LARGE:
                raise
            found = await read(f"{quoted}!{_SHEET_CELLS}" if quoted else _SHEET_CELLS)
            cut = True
    except QueryError as refused:
        if refused.code != QueryMessages.SHEET_UNKNOWN or quoted is None:
            return {}
        # The workbook's sheets, from one cell of its first.
        return {
            "section_missing": True,
            "sections": list((await read("A1")).sheet_names),
        }
    columns = found.fields[:MAX_TABLE_COLUMNS]
    rows = [list(row[: len(columns)]) for row in found.rows]
    shown = MAX_TABLE_CELLS // max(1, len(columns))
    return {
        "sections": list(found.sheet_names),
        "tables": [
            SummaryTable(
                columns=[
                    SummaryTableColumn(
                        name=column.name[:MAX_FIELD_TEXT],
                        type="number"
                        if column.kind is ControlKind.number
                        else "boolean"
                        if column.kind is ControlKind.boolean
                        else "text",
                    )
                    for column in columns
                ],
                rows=rows[:shown],
                truncated=cut or len(rows) > shown or len(found.fields) > len(columns),
            )
        ],
    }
