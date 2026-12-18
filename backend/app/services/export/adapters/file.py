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
``export/property_values.py``), so backups don't shed metadata.

Access: READ suffices (exporting is a formatted read), enforced by the
``ToolExportAdapter.fetch`` seam at both count and build time under the
caller's RLS session.
"""

from __future__ import annotations

from typing import Annotated, Any, ClassVar

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.file_types import FileType, export_formats, is_stored
from app.core.messages import ExportMessages
from app.core.tools import Tool
from app.db.query import ids_in
from app.models.platform.user import User
from app.models.tenant.file import File
from app.models.tenant.upload import Upload
from app.schemas.tenant.brand import Theme
from app.services.export.adapters._common import (
    BuildContext,
    ToolExportAdapter,
    export_stem,
    storage_key_of,
)
from app.services.export.contract import RenderItem
from app.services.export.engine import ExportError
from app.services.tenant.dashboard_definition import MAX_WIDGETS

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


class DocumentAdapter(ToolExportAdapter):
    """A tool whose text is the editor's, its widgets drawn from pictures."""

    template_id = "document"  # the Lexical PDF template

    async def prepare(
        self, session: AsyncSession, entities: list[Any], ctx: BuildContext, /
    ) -> dict[str, str]:
        """The widget pictures the export draws, by widget id: those the
        exporting person may read, which for a picture nothing has saved yet
        means one they stored themselves."""
        widgets = getattr(ctx.filters, "widgets", None)
        if widgets is None or ctx.format == "json":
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

    @property
    def prepares(self) -> bool:
        # Only a selection carries pictures, so a backup gains nothing by
        # holding an initiative's files at once.
        return False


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
    name: str, content: dict, theme: Theme, ctx: BuildContext
) -> RenderItem:
    """One document's render item: ``content``, the editor's state, on the
    page it sets, in ``theme``, its widgets as the export's pictures hold
    them."""
    from app.services.export.i18n import et, export_locale
    from app.services.export.lexical import blocks_from_editor_state, page_setup

    loc = export_locale(ctx.user)
    stem = export_stem(name, ctx.date)
    blocks, assets = blocks_from_editor_state(
        content, guild_id=ctx.guild_id, theme=theme, pictures=ctx.prepared or {}
    )
    return RenderItem(
        key=stem,
        data={
            # Title/footer are the document's own name (user data).
            "title": name,
            "footer": name,
            "page_of": et("pageOf", loc),
            "page": page_setup(content.get("root", {}).get("$")),
            "lang": loc[:2],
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
        return document_item(file.name, file.content or {}, theme, ctx)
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
