"""File source adapter: one source, per-type format rules.

A file's exportable formats depend on its type, so the static registry
declares the union and this adapter enforces the per-type subset at count
time (before a job is created, so a mismatch is an immediate 400):

* ``native`` (Lexical)  -> ``json`` (the generic file envelope with the
  raw editor state as ``content`` — the editor toolbar's import unwraps it,
  so an engine export still round-trips), plus ``md`` (zipped with an
  ``assets/`` folder when images are referenced), ``pdf`` and ``docx`` (both
  embedding referenced same-guild images) via the ``lexical`` converter
  module.
* ``whiteboard``        -> ``json``  — the generic file envelope with
  the scene (as the standard Excalidraw file shape) under ``content``, so a
  backup keeps tags/properties and unwrapping still yields a file any
  Excalidraw opens. Pixel exports (PNG/SVG) are deliberately client-side:
  only Excalidraw's own JS renders scenes faithfully, and the design forbids
  a JS runtime here.
* ``spreadsheet``       -> ``csv`` / ``xlsx`` — the sparse grid, with the
  formatting model mapped for xlsx — and ``json``, the canonical snapshot in
  an importable envelope (the snapshot is already the versioned format the
  write-path normalizer validates, so a future import consumes it directly).
* ``file``              -> ``file`` — the stored upload, unconverted, under
  its original name.
* ``smart_link``        -> ``md``  — the title and URL — and ``json``, the
  generic file envelope (importable backup, like spreadsheets).

Every ``initiative-file`` envelope carries the file's ``tags`` (by
name) and custom ``properties`` (flat, by name — the shared encoding in
``export/property_values.py``), so backups don't shed them.

Access: READ suffices (exporting is a formatted read), enforced by the
``ToolExportAdapter.fetch`` seam at both count and build time under the
caller's RLS session.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Annotated, Any, ClassVar

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.errors import CodedError
from app.core.file_types import FileType, export_formats, is_stored
from app.core.messages import ExportMessages
from app.core.references import format_ref, parse_ref
from app.core.search import SearchEntityType
from app.core.tools import Tool
from app.db.query import ids_in
from app.models.platform.user import User
from app.models.tenant.file import File
from app.models.tenant.project import Project
from app.models.tenant.tag import Tag
from app.models.tenant.upload import Upload
from app.schemas.tenant.brand import Theme
from app.services.export import values
from app.services.export.adapters._common import (
    BuildContext,
    ToolExportAdapter,
    export_stem,
    storage_key_of,
)
from app.services.export.adapters.tasks_table import task_columns
from app.services.export.contract import RenderItem
from app.services.export.engine import ExportError
from app.services.tenant import task_queries
from app.services.tenant.dashboard_definition import MAX_WIDGETS
from app.services.tenant.initiatives import keeps_content_in

# The size proxy divisor for file passthroughs: one "row" per MiB, so the
# inline threshold (rows) doubles as an inline size cap in MiB.
_FILE_SIZE_ROW_BYTES = 1_048_576


class WidgetPictures(BaseModel):
    """A document's widgets as the exporting person saw them when the export
    began: by each widget's id, the address of a picture of it they stored.
    Only the browser draws a widget, so a widget without one prints its title."""

    model_config = ConfigDict(extra="forbid")

    pictures: dict[
        Annotated[str, StringConstraints(max_length=64)],
        Annotated[str, StringConstraints(max_length=255)],
    ] = Field(default_factory=dict, max_length=MAX_WIDGETS)


@dataclass(frozen=True)
class DocumentWidgets:
    """What an export draws its documents' widgets from."""

    #: The address of each widget's picture, by widget id.
    pictures: dict[str, str] = field(default_factory=dict)
    #: Each table widget as ``editor_engine.widget_tables`` draws it, by the
    #: reference of the document holding it (``file:12``), then widget id.
    tables: dict[str, dict[str, dict[str, Any]]] = field(default_factory=dict)
    #: What each open task embed shows, by its key (``lexical.task_embeds``).
    tasks: dict[str, list[dict]] = field(default_factory=dict)
    #: What each chip, link and embed of one thing reads as now, by its
    #: reference (``lexical.live_refs``).
    chips: dict[str, list[dict]] = field(default_factory=dict)
    #: An editor state with each person it mentions named as they are now.
    named: Callable[[Any], Any] = lambda content: content
    #: The initiatives those tasks and things, and what the pictures
    #: summarize, are in.
    reach: set[int] = field(default_factory=set)


class DocumentAdapter(ToolExportAdapter):
    """A tool whose text is the editor's: its table widgets written as tables,
    its other widgets drawn from pictures, its task embeds as their tasks, its
    chips, links and mentions as they read now."""

    template_id = "document"  # the Lexical PDF template

    def documents(self, entity: Any, ctx: BuildContext, /) -> list[tuple[str, dict]]:
        """The documents ``entity`` writes, as their reference and their
        editor state."""
        if file_type_of(entity) != FileType.lexical.value:
            return []
        return [(format_ref(SearchEntityType.file, entity.id), entity.content or {})]

    async def prepare(
        self, session: AsyncSession, entities: list[Any], ctx: BuildContext, /
    ) -> DocumentWidgets:
        if ctx.format == "json":
            return DocumentWidgets()
        from app.services.export.i18n import et, export_locale
        from app.services.import_engine.mentions import mention_namer

        documents = [doc for entity in entities for doc in self.documents(entity, ctx)]
        chips, linked = await _chips(session, documents, ctx)
        tasks, reach = await _tasks(session, documents, ctx)
        pictures, summarized = await _may_leave(
            session, documents, await _pictures(session, ctx), ctx
        )
        return DocumentWidgets(
            pictures=pictures,
            tables=await _tables(session, documents, ctx),
            tasks=tasks,
            chips=chips,
            named=await mention_namer(
                session,
                [content for _, content in documents],
                missing=et("fallback.formerMember", export_locale(ctx.user)),
            ),
            reach=reach | summarized | linked,
        )

    async def prepared_reach(
        self, session: AsyncSession, ctx: BuildContext, /
    ) -> set[int]:
        return ctx.prepared.reach

    @property
    def prepares(self) -> bool:
        # A document's widgets are read on their own, so a backup gains
        # nothing by holding an initiative's files at once.
        return False


async def _pictures(session: AsyncSession, ctx: BuildContext) -> dict[str, str]:
    """The widget pictures the export draws, by widget id: those the exporting
    person may read, which for a picture nothing has saved yet means one they
    stored themselves."""
    widgets = getattr(ctx.filters, "widgets", None)
    if widgets is None:
        return {}
    prefix = f"/uploads/{ctx.guild_id}/"
    named = {
        widget_id: url.removeprefix(prefix)
        for widget_id, url in widgets.pictures.items()
        if url.startswith(prefix) and "/" not in url.removeprefix(prefix)
    }
    if not named:
        return {}
    readable = set(
        (
            await session.exec(
                select(Upload.filename).where(
                    ids_in(Upload.filename, set(named.values()))
                )
            )
        ).all()
    )
    return {
        widget_id: prefix + name
        for widget_id, name in named.items()
        if name in readable
    }


async def _may_leave(
    session: AsyncSession,
    documents: list[tuple[str, dict]],
    pictures: dict[str, str],
    ctx: BuildContext,
) -> tuple[dict[str, str], set[int]]:
    """``pictures`` without those of a summary of something the exporting
    person cannot read or whose initiative keeps its content in, and the
    initiatives the rest summarize something of. Any other widget reads its
    document's own initiative alone."""
    from app.api import resource_access
    from app.db.session import require_guild_context
    from app.db.tool_rows import ToolRow
    from app.services.tenant.dashboard_definition import ITEM_SOURCE, placed_widgets

    kept = dict(pictures)
    reach: set[int] = set()
    for _, content in documents if pictures else ():
        for widget in placed_widgets(content):
            widget_id, binding = widget.get("id"), widget.get("binding")
            if widget_id not in kept or not isinstance(binding, dict):
                continue
            ref = binding.get("ref")
            if binding.get("source") != ITEM_SOURCE or not isinstance(ref, str):
                continue
            named = parse_ref(ref)
            try:
                row = named and await resource_access.load_kind(
                    session, *named, ctx.user, require_guild_context(session)
                )
            except CodedError, HTTPException:
                row = None
            if row is None:
                del kept[widget_id]
                continue
            if isinstance(row, ToolRow):
                initiative_id = row.tool["initiative_id"]
            elif hasattr(type(row), "initiative_id"):
                initiative_id = row.initiative_id
            else:
                initiative_id = resource_access.parent_of(row).initiative_id
            if await keeps_content_in(session, [initiative_id]):
                del kept[widget_id]
            elif initiative_id is not None:
                reach.add(initiative_id)
    return kept, reach


async def _tables(
    session: AsyncSession, documents: list[tuple[str, dict]], ctx: BuildContext
) -> dict[str, dict[str, dict[str, Any]]]:
    """The table widgets of ``documents``, read as their page reads them for
    the exporting person, by document reference, then widget id. One they
    cannot read is left out, and prints its title. One that matched more rows
    than a widget reads at once says so under them, as its page does. Past
    ``EXPORT_MAX_ROWS`` rows in all, the export is refused, as one with that
    many rows of its own is."""
    from app.core.user_input_validators import resolve_zone
    from app.db.session import require_guild_context, routed_tools
    from app.services import editor_engine
    from app.services import query as query_service
    from app.services.export.i18n import et, export_locale
    from app.services.export.limits import EXPORT_MAX_ROWS
    from app.services.tenant import widget_canvas
    from app.services.tenant.dashboard_definition import (
        DashboardDefinitionError,
        normalize_placed_widget,
        placed_widgets,
    )

    tools = routed_tools(session)
    read: list[tuple[str, str, dict[str, Any]]] = []
    rows = 0
    for ref, content in documents:
        options: dict[str, dict] = {}
        for raw in placed_widgets(content):
            try:
                widget = normalize_placed_widget(raw, tools)
            except DashboardDefinitionError:
                continue
            if widget["type"] == "table":
                options[widget["id"]] = widget.get("options") or {}
        if not options:
            continue
        canvas = await widget_canvas.load_canvas(
            session, ref, ctx.user, require_guild_context(session)
        )
        canvas = replace(
            canvas,
            bindings={k: v for k, v in canvas.bindings.items() if k in options},
        )
        try:
            answered = await widget_canvas.canvas_widget_data(session, canvas)
        except query_service.QueryError:
            continue
        for widget_id, answer in answered.widgets.items():
            if answer.result is None:
                continue
            rows += len(answer.result.rows)
            if rows > EXPORT_MAX_ROWS:
                raise ExportError(ExportMessages.EXPORT_TOO_LARGE)
            table = answer.result.model_dump(
                mode="json", include={"columns", "rows", "truncated"}
            )
            read.append((ref, widget_id, {**table, "options": options[widget_id]}))
    if not read:
        return {}
    locale = export_locale(ctx.user)
    drawn = await editor_engine.widget_tables(
        [table for _, _, table in read],
        locale=locale,
        zone=resolve_zone(ctx.user.timezone).key,
    )
    tables: dict[str, dict[str, dict[str, Any]]] = {}
    for (ref, widget_id, _), table in zip(read, drawn, strict=True):
        if table is None:
            continue
        if "capped" in table:
            table["note"] = et("widgetCapped", locale, rows=table.pop("capped"))
        tables.setdefault(ref, {})[widget_id] = table
    return tables


async def _tasks(
    session: AsyncSession, documents: list[tuple[str, dict]], ctx: BuildContext
) -> tuple[dict[str, list[dict]], set[int]]:
    """What the open task embeds of ``documents`` show, by embed key, and the
    initiatives their tasks are in: every task the exporting person's own list
    would hold, read as the task list's export reads it. An embed whose filter
    the list refuses, or whose initiative keeps its content in, is left out,
    and prints its name. Past ``EXPORT_MAX_ROWS`` tasks in all, the export is
    refused, as one with that many rows of its own is."""
    from app.services import editor_engine
    from app.services.export.i18n import et, export_locale
    from app.services.export.lexical import _widget_table, task_embeds
    from app.services.export.limits import EXPORT_MAX_ROWS

    placed = [each for _, content in documents for each in task_embeds(content)]
    # Embeds alike are read once, and each prints its rows.
    embeds, times = dict(placed), Counter(key for key, _ in placed)
    if not embeds:
        return {}, set()
    asked = await editor_engine.task_embeds(
        [
            {"query": node["query"], "display": node.get("display")}
            for node in embeds.values()
        ],
        now=ctx.now,
    )
    locale, tz = export_locale(ctx.user), str(ctx.now.tzinfo)
    shown: dict[str, list[dict]] = {}
    reach: set[int] = set()
    rows = 0
    for key, embed in zip(embeds, asked, strict=True):
        if embed is None:
            continue
        initiative_id = embed["initiative_id"]
        if embed["project_id"] is not None:
            initiative_id = (
                await session.exec(
                    select(Project.initiative_id).where(
                        Project.id == embed["project_id"]
                    )
                )
            ).first()
        if initiative_id is None or await keeps_content_in(session, [initiative_id]):
            continue
        params = embed["params"]
        selector: dict[str, Any] = {
            "conditions": json.dumps(await _known_tags(session, params["conditions"])),
            "sort": params.get("sort"),
            "tz": tz,
            "include_archived": params.get("include_archived", False),
        }
        try:
            if embed["mode"] == "count":
                total = await task_queries.count_tasks_for_export(
                    session, ctx.user, **selector
                )
                runs = [{"text": str(total), "bold": True}]
                shown[key] = [{"type": "paragraph", "runs": runs}]
                if total:
                    reach.add(initiative_id)
                continue
            tasks = await task_queries.query_task_reads_for_export(
                session, ctx.user, **selector, max_rows=EXPORT_MAX_ROWS - rows + 1
            )
        except HTTPException:
            continue
        rows += len(tasks) * times[key]
        if rows > EXPORT_MAX_ROWS:
            raise ExportError(ExportMessages.EXPORT_TOO_LARGE)
        if not tasks:
            shown[key] = _widget_table({"empty": et("empty.tasks", locale)})
            continue
        reach.add(initiative_id)
        if embed["mode"] == "table":
            names = embed["columns"]
            columns = [
                column
                for column in await task_columns(session, names, tasks, locale, tz)
                if column.key in names
            ]
            shown[key] = _widget_table(
                {
                    "columns": [{"label": c.label, "end": False} for c in columns],
                    "rows": [
                        [str(cell) for cell in values.cells(columns, task).values()]
                        for task in tasks
                    ],
                }
            )
        else:
            items = [
                {
                    "runs": [
                        {"text": task.title},
                        {"text": f"  {task.task_status.name}", "color": "#64748b"},
                    ]
                }
                for task in tasks
            ]
            shown[key] = [
                {
                    "type": "list",
                    "ordered": False,
                    "start": 1,
                    "checklist": False,
                    "items": items,
                }
            ]
    return shown, reach


async def _chips(
    session: AsyncSession, documents: list[tuple[str, dict]], ctx: BuildContext
) -> tuple[dict[str, list[dict]], set[int]]:
    """What the chips, links and embeds of one thing in ``documents`` read as
    for the exporting person, by reference, and the initiatives those things
    are in. One they cannot open, or whose initiative keeps its content in, is
    left out, and prints the words it was saved with."""
    from app.core.smart_chips import SmartChipAspect, SmartChipTone
    from app.db import reference_targets
    from app.schemas.tenant.smart_chip import MAX_REFS
    from app.services import editor_engine
    from app.services.export.i18n import et, export_locale
    from app.services.export.lexical import live_refs
    from app.services.tenant import smart_chips

    asked = {
        ref: parsed
        for _, content in documents
        for ref in live_refs(content)
        if (parsed := smart_chips.parse_ref(ref))
    }
    ids: dict[str, set[int]] = {}
    for kind, entity_id, _ in asked.values():
        ids.setdefault(kind, set()).add(entity_id)
    things = {
        (kind, entity_id): thing
        for kind, wanted in ids.items()
        for entity_id, thing in (
            await reference_targets.resolve_many(
                session, kind, sorted(wanted), user_id=ctx.user.id
            )
        ).items()
    }
    homes = {t.initiative_id for t in things.values() if t.initiative_id is not None}
    kept_in = {home for home in homes if await keeps_content_in(session, [home])}

    chips: dict[str, list[dict]] = {}
    facts: list[str] = []
    for ref, (kind, entity_id, aspect) in asked.items():
        thing = things.get((kind, entity_id))
        if thing is None or thing.initiative_id in kept_in:
            continue
        if aspect is not None:
            facts.append(ref)
        elif thing.title:
            chips[ref] = [{"text": thing.title}]
    states = [
        state
        for start in range(0, len(facts), MAX_REFS)
        for state in await smart_chips.read_smart_chips(
            session, user_id=ctx.user.id, refs=facts[start : start + MAX_REFS]
        )
    ]
    if states:
        locale = export_locale(ctx.user)
        written = await editor_engine.smart_chips(
            [state.model_dump(mode="json") for state in states],
            locale=locale,
            zone=str(ctx.now.tzinfo),
            none=et("noValue", locale),
        )
        for state, text in zip(states, written, strict=True):
            if state.aspect == SmartChipAspect.checklist:
                # Drawn as the page draws it: a box, and the task's name.
                done = state.tone == SmartChipTone.good
                box = {"text": "☑ " if done else "☐ ", "checked": done}
                chips[state.ref] = [box, {"text": state.title or ""}]
            else:
                chips[state.ref] = [{"text": text}]
    return chips, homes - kept_in


async def _known_tags(session: AsyncSession, conditions: list[dict]) -> list[dict]:
    """``conditions`` without the tags deleted since the filter was written,
    which would match nothing, as the page reads them."""
    kept = []
    for condition in conditions:
        if condition.get("field") == "tag_ids":
            named = condition["value"]
            known = set(
                (await session.exec(select(Tag.id).where(ids_in(Tag.id, named)))).all()
            )
            condition = {**condition, "value": [t for t in named if t in known]}
            if not condition["value"]:
                continue
        kept.append(condition)
    return kept


class FileAdapter(DocumentAdapter):
    tool = Tool.file
    # Ordered, so the union the route publishes reads in one stable order.
    formats = tuple(
        dict.fromkeys(
            fmt for file_type in FileType for fmt in export_formats(file_type)
        )
    )
    content_filters: ClassVar[dict[str, type[BaseModel]]] = {"widgets": WidgetPictures}

    async def load(
        self,
        session: AsyncSession,
        user: User,
        guild_id: int,
        params: dict,
        format: str,
    ) -> list[File]:
        """The selection, as every tool loads it (fetched, authorized and
        narrowed by the filters), held to the per-type format rule: a selection
        is only exportable in a format every file in it supports."""
        files = await super().load(session, user, guild_id, params, format)
        for file in files:
            if format not in export_formats(file_type_of(file)):
                raise ExportError(ExportMessages.EXPORT_INVALID_FORMAT)
        return files

    def rows(self, file: File, /) -> int:
        return _file_count(file)

    def item(self, file: File, ctx: BuildContext, /) -> RenderItem:
        return build_file_item(file, ctx.format, ctx)


def _file_count(file: File) -> int:
    file_type = file_type_of(file)
    if file_type == FileType.sheet.value:
        from app.services.export.spreadsheet import cell_count

        return cell_count(file.content or {})
    if is_stored(file_type):
        return int(file.current_version.file_size or 0) // _FILE_SIZE_ROW_BYTES
    return 1


def document_item(
    ref: str, name: str, content: dict, theme: Theme, ctx: BuildContext
) -> RenderItem:
    """One document's render item: ``content``, the editor's state, on the
    page it sets, in ``theme``, its widgets as the export prepared them for
    the document ``ref`` names."""
    from app.services.export.i18n import export_locale
    from app.services.export.lexical import blocks_from_editor_state, page_setup

    stem = export_stem(name, ctx.date)
    widgets = ctx.prepared or DocumentWidgets()
    blocks, assets = blocks_from_editor_state(
        widgets.named(content),
        guild_id=ctx.guild_id,
        theme=theme,
        pictures=widgets.pictures,
        tables=widgets.tables.get(ref),
        tasks=widgets.tasks,
        chips=widgets.chips,
        locale=export_locale(ctx.user),
    )
    return RenderItem(
        key=stem,
        data={
            "title": name,
            "now": ctx.clock,
            "page": page_setup(content.get("root", {}).get("$")),
            "lang": export_locale(ctx.user)[:2],
            "stem": stem,
            "blocks": blocks,
            "assets": assets,
            "theme": theme.model_dump(mode="json"),
        },
    )


def build_file_item(file: File, format: str, ctx: BuildContext) -> RenderItem:
    """One file's render item — a selection export is just a batch of
    these (the engine zips a batch of N into a single download). A document
    or a spreadsheet is drawn in its own theme, else in the brand."""
    file_type = file_type_of(file)
    theme = ctx.theme_of(file)

    if file_type == FileType.lexical.value and format != "json":
        return document_item(
            format_ref(SearchEntityType.file, file.id),
            file.name,
            file.content or {},
            theme,
            ctx,
        )
    if file_type == FileType.excalidraw.value:
        # Importable backup: the scene wrapped as the standard Excalidraw
        # file shape INSIDE the generic envelope — a future import
        # discriminates by type like every other file type, and
        # unwrapping `content` still yields a file any Excalidraw opens.
        content = file.content or {}
        data = _envelope(
            file,
            content={
                "type": "excalidraw",
                "version": 2,
                "source": "initiative",
                "elements": content.get("elements") or [],
                "appState": content.get("appState") or {},
                "files": content.get("files") or {},
            },
        )
    elif file_type == FileType.lexical.value:
        # Importable backup: the raw editor state inside the generic
        # file envelope. The editor toolbar's import unwraps the
        # envelope, so round-trip through the editor survives.
        data = _envelope(file, content=file.content or {})
    elif file_type == FileType.sheet.value:
        if format == "json":
            # Importable backup: the canonical (already-versioned) snapshot
            # in the generic file envelope, so a future import can
            # discriminate file types uniformly.
            data = _envelope(file, content=file.content or {})
        else:
            data = {
                "title": file.name,
                "grid": file.content or {},
                "theme": theme.model_dump(mode="json"),
            }
    elif is_stored(file_type):
        version = file.current_version
        storage_key = storage_key_of(version.file_url)
        data = {
            "storage_key": storage_key,
            "filename": version.original_filename or storage_key,
            "content_type": version.file_content_type,
        }
    else:  # url
        if format == "json":
            data = _envelope(
                file,
                content={"url": (file.content or {}).get("url", "")},
            )
        else:
            data = {
                "layout": "link",
                "title": file.name,
                "url": (file.content or {}).get("url", ""),
            }

    return RenderItem(key=export_stem(file.name, ctx.date), data=data)


def _envelope(file: File, *, content: dict) -> dict:
    """The file's envelope, with ``content`` as its type writes it."""
    from app.services.export.envelope import envelope

    return envelope(Tool.file, file, content=content)


def file_type_of(file: File) -> str:
    """The file's type as its string value."""
    file_type = file.file_type
    return file_type.value if hasattr(file_type, "value") else str(file_type)
