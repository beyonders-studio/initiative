"""Wiki source adapter: the importable envelope (json), or the whole wiki as
one document (pdf, md, docx) — and, beside either, the files filed in it.

As a document, the pages are read in the order the tree gives them, each under
a heading with its title, nested as deep as the page sits; drafts are left
out, because a copy to read is not where an unfinished page gets shown. The
files filed in the wiki ride in the same download under ``files/``,
each in the format that fits its type — a text document in the format asked
for, a spreadsheet as a workbook, an upload as itself. The importable file
carries them inside the wiki's envelope instead, with where each is filed, so
an import files them again; an upload's bytes ride under ``assets/``. A wiki
exported on its own is always a zip, filed files or not, so its download
is one kind of file whatever it holds. Only the files the exporter could export on their own come
along: filing a file in a wiki is not a way to hand over a copy of it.

One page can be exported on its own (:class:`OnePage`): a document, as a file
of the kind asked for, on the page its own text sets.

A wiki is its pages and the shape they sit in, so the envelope carries both:
each page's Lexical body whole, the way the post and file envelopes carry
theirs, and the tree as a ``parent`` slug on each page.

The tree crosses as **slugs, not ids**. Ids mean nothing in the guild a backup
is restored into, and a page's slug is the name its own siblings know it by —
so a restored wiki rebuilds the same shape without having to preserve a single
primary key. Pages are written out in the order the navigation draws them,
which is siblings by position rather than a walk down each branch, so a
child can be written before its parent; the importer resolves every parent
slug in a second pass once all the pages exist.

What the envelope deliberately drops is the sharing and the home page's id.
Sharing is a fact about who is in *this* community. The home page crosses as a
slug for the same reason the tree does.

Access rule: READ on the wiki (exporting is a formatted read), enforced by the
``ToolExportAdapter.fetch`` seam at both count and build time, under the
caller's RLS session.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from typing import Any, ClassVar

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.errors import CodedError
from app.core.file_types import FileType, is_stored
from app.core.messages import ExportMessages
from app.core.references import format_ref
from app.core.search import SearchEntityType
from app.core.tools import KINDS, Tool
from app.models.platform.user import User
from app.models.tenant.file import File
from app.models.tenant.wiki import Wiki, WikiPage
from app.schemas.tenant.import_envelopes import WikiFiledUpload, WikiPageEnvelope
from app.services.export.adapters._common import (
    BuildContext,
    asset_item,
    envelope_key,
    export_stem,
)
from app.services.export.adapters.file import (
    DocumentAdapter,
    DocumentWidgets,
    FileAdapter,
    WidgetPictures,
    build_file_item,
    document_item,
)
from app.services.export.contract import RenderItem
from app.services.export.engine import ExportError
from app.services.export.envelope import envelope, record
from app.services.permissions import EXPORT_ACCESS

#: What one wiki contributes to a batch: its row, its pages, and the files
#: filed in it that come along.
Loaded = tuple[Wiki, list[WikiPage], list[File]]

#: Where the filed files sit in the download.
FILES_DIR = "files/"


class OnePage(BaseModel):
    """One page of the wiki, exported on its own."""

    model_config = ConfigDict(extra="forbid")

    id: int


class WikiAdapter(DocumentAdapter):
    tool = Tool.wiki
    content_filters: ClassVar[dict[str, type[BaseModel]]] = {
        "page": OnePage,
        "widgets": WidgetPictures,
    }

    def force_zip(self, ctx: BuildContext, /) -> bool:
        """A wiki and the files filed in it are one download."""
        return _one_page(ctx.filters) is None

    def documents(self, loaded: Loaded, ctx: BuildContext, /) -> list[tuple[str, dict]]:
        """The page asked for, or each page the wiki's file shows and each
        document filed in it."""
        _wiki, pages, files = loaded
        one = _one_page(ctx.filters) is not None
        return [
            *(
                (format_ref(SearchEntityType.wiki_page, page.id), page.content or {})
                for page in pages
                if one or not page.is_draft
            ),
            *(doc for file in files for doc in FileAdapter().documents(file, ctx)),
        ]

    async def load(
        self,
        session: AsyncSession,
        user: User,
        guild_id: int,
        params: dict,
        format: str,
    ) -> list[Loaded]:
        """The selection, as every tool loads it, or the one page asked for,
        read as its wiki is and as the reader may read it (a draft is for the
        people who write the wiki)."""
        from app.services.tenant.wikis import get_page

        page_id = _one_page(self.filters_of(params.get("filters")))
        if page_id is None:
            return await super().load(session, user, guild_id, params, format)
        if format not in self.formats or format == "json":
            raise ExportError(ExportMessages.EXPORT_INVALID_FORMAT)
        loaded: list[Loaded] = []
        for wiki_id in self.selection(params):
            wiki = await super().fetch(session, user, guild_id, wiki_id)
            page = await get_page(session, page_id, wiki_id=wiki.id)
            if page is None:
                raise KINDS["wiki_page"].not_found()
            loaded.append((wiki, [page], []))
        return loaded

    async def fetch(
        self,
        session: AsyncSession,
        user: User,
        guild_id: int,
        wiki_id: int,
        /,
        *,
        access: str = EXPORT_ACCESS,
    ) -> Loaded:
        from app.services.tenant.wikis import linked_files

        wiki, pages, _ = await self.fetch_pages(
            session, user, guild_id, wiki_id, access=access
        )
        file_adapter = FileAdapter()
        files: list[File] = []
        for linked in await linked_files(session, wiki.id):
            try:
                files.append(
                    await file_adapter.fetch(
                        session, user, guild_id, linked.id, access=access
                    )
                )
            except HTTPException, CodedError:
                # Not theirs to export: it stays out of the download.
                continue
        return wiki, pages, files

    async def fetch_pages(
        self,
        session: AsyncSession,
        user: User,
        guild_id: int,
        wiki_id: int,
        /,
        *,
        access: str = EXPORT_ACCESS,
    ) -> Loaded:
        """The wiki and its pages, with no filed files. An initiative or
        community backup writes those as entries of their own and places them
        in the wiki from there. The pages come in reading order."""
        from app.services.tenant import properties as properties_service
        from app.services.tenant import tags as tags_service
        from app.services.tenant.wikis import load_pages

        wiki = await super().fetch(session, user, guild_id, wiki_id, access=access)
        pages = await load_pages(session, wiki.id, page_order=wiki.page_order)
        await tags_service.annotate_tags(session, pages)
        await properties_service.annotate_properties(session, pages)
        return wiki, pages, []

    async def reach(
        self, session: AsyncSession, params: dict, loaded: list[Loaded], /
    ) -> set[int]:
        # A file filed in the wiki can belong to another initiative.
        return {
            initiative_id
            for wiki, _pages, files in loaded
            for initiative_id in (
                wiki.initiative_id,
                *(d.initiative_id for d in files),
            )
        }

    def title(self, loaded: Loaded, /) -> str:
        wiki, _pages, _files = loaded
        return wiki.name

    def rows(self, loaded: Loaded, /) -> int:
        # One row per page and per filed file: a wiki's size is what is
        # written in it, not the single row naming it.
        _wiki, pages, files = loaded
        return (len(pages) + len(files)) or 1

    def item(self, loaded: Loaded, ctx: BuildContext, /) -> RenderItem:
        wiki, pages, _files = loaded
        if ctx.format == "json":
            return build_wiki_item(wiki, pages, ctx.now)
        return build_wiki_file_item(wiki, pages, ctx)

    def items(self, loaded: Loaded, ctx: BuildContext, /) -> tuple[RenderItem, ...]:
        """The wiki, then each file filed in it — beside it as a file of
        its own, or inside its envelope with an upload's bytes beside it."""
        wiki, pages, files = loaded
        if _one_page(ctx.filters) is not None:
            (page,) = pages
            theme = ctx.theme_of(wiki)
            return (
                document_item(
                    format_ref(SearchEntityType.wiki_page, page.id),
                    page.title,
                    page.content or {},
                    theme,
                    ctx,
                ),
            )
        if ctx.format == "json":
            filed, uploads = filed_file_records(wiki, pages, files, ctx)
            return (build_wiki_item(wiki, pages, ctx.now, files=filed), *uploads)
        return (
            self.item(loaded, ctx),
            *(filed_file_item(file, ctx) for file in files),
        )


def _one_page(filters: BaseModel | None) -> int | None:
    """The page an export is of on its own, or ``None`` for the whole wiki."""
    page = getattr(filters, "page", None)
    return page.id if page is not None else None


def _reading_order(pages: list[WikiPage]) -> list[tuple[WikiPage, int]]:
    """Each page with its depth, parents before their children.

    ``pages`` come in navigation order — siblings by position — so a page can
    precede its parent; walking the tree from the top puts every page under
    the one it is filed in. A page whose parent is not in the list sits at the
    top.
    """
    ids = {page.id for page in pages}
    children: dict[int | None, list[WikiPage]] = {}
    for page in pages:
        parent = page.parent_page_id if page.parent_page_id in ids else None
        children.setdefault(parent, []).append(page)
    ordered: list[tuple[WikiPage, int]] = []
    seen: set[int | None] = set()

    def walk(parent: int | None, depth: int) -> None:
        for page in children.get(parent, []):
            if page.id in seen:
                continue
            seen.add(page.id)
            ordered.append((page, depth))
            walk(page.id, depth + 1)

    walk(None, 0)
    return ordered


def _heading(text: str, depth: int) -> dict[str, Any]:
    return {
        "type": "heading",
        "tag": f"h{min(depth + 1, 6)}",
        "version": 1,
        "direction": "ltr",
        "format": "",
        "indent": 0,
        "children": [
            {
                "type": "text",
                "version": 1,
                "text": text,
                "format": 0,
                "style": "",
                "mode": "normal",
                "detail": 0,
            }
        ],
    }


def _below(node: Any, levels: int) -> Any:
    """``node`` with each heading in it moved ``levels`` further down."""
    if not isinstance(node, dict):
        return node
    if node.get("type") == "heading":
        tag = str(node.get("tag") or "h1")
        level = int(tag[1]) if len(tag) == 2 and tag[1].isdigit() else 1
        node = {**node, "tag": f"h{min(level + levels, 6)}"}
    if isinstance(node.get("children"), list):
        node = {**node, "children": [_below(c, levels) for c in node["children"]]}
    return node


def _page_state(page: WikiPage, depth: int) -> dict[str, Any]:
    """One page as an editor state: its title as a heading at its depth, then
    its body, whose headings sit under that title."""
    children: list[Any] = [_heading(page.title, depth)]
    root = (page.content or {}).get("root")
    if isinstance(root, dict):
        children.extend(_below(c, depth + 1) for c in root.get("children") or [])
    return {"root": {"type": "root", "version": 1, "children": children}}


def build_wiki_file_item(
    wiki: Wiki, pages: list[WikiPage], ctx: BuildContext
) -> RenderItem:
    """The wiki as one file, in the format asked for, drawn in its theme."""
    from app.services.export.i18n import export_locale
    from app.services.export.lexical import (
        HEADER_SETUP,
        blocks_from_editor_state,
        page_setup,
    )

    stem = export_stem(wiki.name, ctx.date)
    theme = ctx.theme_of(wiki)
    # Each page starts a page of its own in a PDF or a Word file.
    blocks: list[dict[str, Any]] = []
    # One file has one set of headers and footers: the first page's that has any.
    headers: list[dict[str, Any]] = []
    setup: dict[str, Any] = {}
    assets: dict[str, dict[str, Any]] = {}
    widgets = ctx.prepared or DocumentWidgets()
    for page, depth in _reading_order([page for page in pages if not page.is_draft]):
        page_blocks, page_assets = blocks_from_editor_state(
            widgets.named(_page_state(page, depth)),
            guild_id=ctx.guild_id,
            theme=theme,
            tables=widgets.tables.get(format_ref(SearchEntityType.wiki_page, page.id)),
            tasks=widgets.tasks,
            chips=widgets.chips,
            locale=export_locale(ctx.user),
        )
        if blocks:
            blocks.append({"type": "pagebreak"})
        own = [block for block in page_blocks if block["type"] == "headerfooter"]
        if own and not headers:
            headers = own
            page_set = page_setup(page.content["root"].get("$"))
            setup = {key: page_set[key] for key in HEADER_SETUP if key in page_set}
        blocks.extend(block for block in page_blocks if block["type"] != "headerfooter")
        for asset in page_assets:
            assets.setdefault(asset["key"], asset)
    return RenderItem(
        key=stem,
        data={
            "title": wiki.name,
            "now": ctx.clock,
            "page": setup,
            "stem": stem,
            "blocks": [*blocks, *headers],
            "assets": list(assets.values()),
            "theme": theme.model_dump(mode="json"),
        },
    )


def filed_format(file: File, format: str) -> str:
    """The format a filed file travels in beside a wiki exported as
    ``format``: its own type decides what it can be."""
    file_type = getattr(file.file_type, "value", file.file_type)
    if file_type == FileType.lexical.value:
        return format
    if file_type == FileType.sheet.value:
        return "json" if format == "json" else "xlsx"
    if is_stored(file_type):
        return "file"
    if file_type == FileType.url.value:
        return "json" if format == "json" else "md"
    # A whiteboard is only ever its scene.
    return "json"


def filed_file_item(file: File, ctx: BuildContext) -> RenderItem:
    """One filed file, under ``files/`` in the wiki's download."""
    format = filed_format(file, ctx.format)
    item = build_file_item(file, format, ctx)
    if format == "file":
        name = str(item.data.get("filename") or item.key)
    elif format == "json":
        name = f"{envelope_key(Tool.file, file.name, ctx.date)}.json"
    else:
        name = f"{item.key}.{format}"
    return replace(item, format=format, filename=f"{FILES_DIR}{name}")


def build_wiki_item(
    wiki: Wiki,
    pages: list[WikiPage],
    now: datetime,
    *,
    files: list[dict[str, Any]] | None = None,
) -> RenderItem:
    data = _envelope(wiki, pages)
    if files:
        data["files"] = files
    return RenderItem(
        key=envelope_key(Tool.wiki, wiki.name, now.strftime("%Y-%m-%d")),
        data=data,
    )


def filed_file_records(
    wiki: Wiki, pages: list[WikiPage], files: list[File], ctx: BuildContext
) -> tuple[list[dict[str, Any]], list[RenderItem]]:
    """Each filed file as the wiki's envelope carries it — whole, or for
    an upload the row and the key its bytes are zipped under — and the upload
    blobs to zip beside it. An upload whose file is gone is left out."""
    from app.services.storage import get_guild_storage
    from app.services.tenant.wikis import file_parent, file_position

    slugs = {page.id: page.slug for page in pages}
    storage = get_guild_storage(ctx.guild_id)
    records: list[dict[str, Any]] = []
    uploads: list[RenderItem] = []
    for file in files:
        parent = file_parent(wiki, file.id)
        filed: dict[str, Any] = {
            "page": slugs.get(parent) if parent is not None else None,
            "position": file_position(wiki, file.id),
            "external_ref": f"file:{file.id}",
        }
        file_type = getattr(file.file_type, "value", file.file_type)
        if is_stored(file_type):
            version = file.current_version
            asset = asset_item(storage, version)
            if version is None or asset is None:
                continue
            filed["upload"] = record(
                WikiFiledUpload,
                file,
                storage_key=asset.key,
                original_filename=version.original_filename,
                content_type=version.file_content_type,
            )
            uploads.append(asset)
        else:
            filed["envelope"] = build_file_item(file, "json", ctx).data
        records.append(filed)
    return records, uploads


def _envelope(wiki: Wiki, pages: list[WikiPage]) -> dict[str, Any]:
    """The wiki's envelope: the tree, and its home and template pages, by slug."""
    by_id = {page.id: page for page in pages}

    def slug(page_id: int | None) -> str | None:
        page = by_id.get(page_id) if page_id else None
        return page.slug if page is not None else None

    return envelope(
        Tool.wiki,
        wiki,
        home_page=slug(wiki.home_page_id),
        template_page=slug(wiki.template_page_id),
        # Each page with what it is filed under, named the way its siblings
        # name it; none means it sits at the top of the wiki. A draft restores
        # as a draft, and a page keeps when it was written and last edited.
        pages=[
            record(WikiPageEnvelope, page, parent=slug(page.parent_page_id))
            for page in pages
        ],
    )
