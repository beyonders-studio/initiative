"""``LocalRenderBackend`` — typst-py in worker processes.

The single-container FOSS renderer: compiles a ``.typ`` template with the
item's data passed as ``sys.inputs`` (never interpolated into template
source), in a worker process (``typst_pool``) that bounds how long a render
takes, how much memory it uses and how many run at once, waited on inside
``run_in_executor`` so a heavy render doesn't stall the event loop.
``ignore_system_fonts=True`` pins
rendering to a fixed set — the typst-wheel fonts plus the bundled ``fonts/``
(Outfit, the web UI's typeface, and the open stand-ins for the editor's other
fonts) via ``font_paths`` — so output matches the app and stays deterministic
across images (no dependence on host fonts). A document's item also names the
community's uploaded brand fonts (``fonts``): a PDF draws them from a staged
copy (``faces``), and a Word file embeds them, and Outfit.

Non-PDF formats dispatch to lightweight renderers: the tabular module
(csv/xlsx/md over columns/rows payloads, or a spreadsheet file's sparse
grid) and verbatim JSON. An uploaded file exported unconverted (``file``) is
not rendered: the engine copies it from storage.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from contextlib import suppress
from functools import cache, lru_cache
from pathlib import Path
from typing import Any

from docx.image.image import Image

from app.core.image_headers import read_image_header
from app.services.export import faces, lexical, spreadsheet, tabular, typst_pool
from app.services.export.contract import (
    RenderedArtifact,
    RenderItem,
    RenderRequest,
)

TEMPLATES_DIR = Path(__file__).parent / "templates"
# Bundled fonts (Outfit and the editor's stand-ins, fonts/README.md) staged
# onto Typst's font search path so reports use the same typefaces as the web
# UI. Kept with ignore_system_fonts=True, so the available set is exactly the
# typst-wheel fonts + these.
FONTS_DIR = Path(__file__).parent / "fonts"

logger = logging.getLogger(__name__)

# Template ids are internal identifiers, never user text — but the id does
# reach the filesystem, so whitelist the alphabet anyway (no traversal). A
# module the templates share starts with "_", so it is never one.
_TEMPLATE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")

_CONTENT_TYPES = {
    "pdf": "application/pdf",
    "csv": "text/csv; charset=utf-8",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "md": "text/markdown; charset=utf-8",
    "json": "application/json",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "ics": "text/calendar; charset=utf-8",
}


class UnknownTemplateError(ValueError):
    pass


def resolve_template(template_id: str) -> Path:
    if not _TEMPLATE_ID_RE.match(template_id):
        raise UnknownTemplateError(template_id)
    path = TEMPLATES_DIR / f"{template_id}.typ"
    if not path.is_file():
        raise UnknownTemplateError(template_id)
    return path


class LocalRenderBackend:
    async def render_stream(self, req: RenderRequest):
        """Yield each artifact as it is produced, so a caller writing them
        somewhere (a zip on disk) never holds the whole batch.

        Same work as ``render``, one executor hop per item instead of one for
        the batch: for an aggregate export that is what keeps peak memory at
        one artifact rather than the sum of a community's uploads.
        """
        self._validate_templates(req)
        loop = asyncio.get_running_loop()
        for item in req.batch:
            yield await loop.run_in_executor(None, _render_item, req, item)

    async def render(self, req: RenderRequest) -> list[RenderedArtifact]:
        self._validate_templates(req)
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, self._render_sync, req)

    @staticmethod
    def _validate_templates(req: RenderRequest) -> None:
        # Validate every referenced template BEFORE the executor hop, so a bad
        # id fails fast. Items may override the request's format/template (the
        # aggregate sources mix formats in one batch).
        for item in req.batch:
            if (item.format or req.format) == "pdf":
                resolve_template(item.template_id or req.template_id)

    @staticmethod
    def _render_sync(req: RenderRequest) -> list[RenderedArtifact]:
        return [_render_item(req, item) for item in req.batch]


def _render_item(req: RenderRequest, item: RenderItem) -> RenderedArtifact:
    format = item.format or req.format
    template = (
        resolve_template(item.template_id or req.template_id)
        if format == "pdf"
        else None
    )
    content_type = _CONTENT_TYPES[format]
    if format in ("pdf", "docx", "md") and "blocks" in item.data:
        lexical.write_dates(item.data["blocks"], item.data.get("now"))
    if format in ("pdf", "docx") and "blocks" in item.data:
        # A PDF draws a document's shapes, and a Word file names their presets.
        lexical.draw_shapes(item.data["blocks"])
        lexical.style_tables(item.data["blocks"])
    # An overridden-format item names itself so the bundle entry carries the
    # right extension (the request-level fallback would use the wrong one).
    filename: str | None = item.filename or (
        f"{item.key}.{format}" if item.format is not None else None
    )
    if format == "csv":
        content = (
            spreadsheet.render_csv(item.data["grid"])
            if "grid" in item.data
            else tabular.render_csv(item)
        )
    elif format == "xlsx":
        content = (
            spreadsheet.render_xlsx(
                item.data["grid"],
                title=str(item.data.get("title", item.key)),
                data=item.data,
            )
            if "grid" in item.data
            else tabular.render_xlsx(item)
        )
    elif format == "md":
        if "blocks" in item.data:
            content, content_type, lexical_name = lexical.render_markdown(
                item.data, _blob_reader(req.guild_id)
            )
            if lexical_name is not None:
                # Referenced assets turn the .md into a nested zip. An
                # adapter-set bundle path keeps its folder but must adopt the
                # renderer's extension; standalone exports take the renderer's
                # name as-is.
                filename = (
                    f"{filename.rsplit('.', 1)[0]}.{lexical_name.rsplit('.', 1)[1]}"
                    if filename
                    else lexical_name
                )
        else:
            content = tabular.render_md(item)
    elif format == "docx":
        content = lexical.render_docx(
            item.data,
            _word_reader(req.guild_id),
            fonts={
                # The app's own, which few readers have.
                "Outfit": {
                    bold: (FONTS_DIR / f"Outfit-{cut}.ttf").read_bytes()
                    for bold, cut in ((False, "Regular"), (True, "Bold"))
                },
                **_brand_fonts(req.guild_id, item),
            },
        )
    elif format == "ics":
        from app.services.tenant.ical_service import ical_from_export_dicts

        content = ical_from_export_dicts(
            item.data.get("events") or [], name=item.data.get("name")
        )
    elif format == "json":
        # The payload IS the artifact (e.g. a backup envelope); indent for a
        # human-inspectable file.
        content = json.dumps(item.data, ensure_ascii=False, indent=2).encode("utf-8")
    else:
        if template is None:  # resolve_template ran for the pdf path
            raise RuntimeError(f"no template resolved for {format} export")
        if item.data.get("assets") or item.assets_inline or item.data.get("fonts"):
            content = _compile_with_assets(
                template, format, item, req.guild_id, req.user_id
            )
        else:
            content = _compile(template, format, item, req.guild_id, req.user_id)
    return RenderedArtifact(
        key=item.key, content_type=content_type, content=content, filename=filename
    )


def _blob_reader(guild_id: int):
    """Bytes-by-storage-key reader for renderers that embed uploads (asset
    images). Keys are derived by adapters from file rows under the caller's
    RLS session — never from raw user input. A picture turned upright for
    exports (``attachments.picture_copies``) is read in its place: Word sizes
    a picture by its pixels and never turns it as its camera said to."""
    from app.services.storage import get_guild_storage
    from app.services.tenant.attachments import picture_copies

    storage = get_guild_storage(guild_id)

    def read(key: str) -> bytes:
        blob = storage.open_readable(
            picture_copies(str(key))[0]
        ) or storage.open_readable(str(key))
        if blob is None:
            raise FileNotFoundError(key)
        if blob.path is not None:
            return Path(blob.path).read_bytes()
        return b"".join(blob.stream or ())

    return read


def _word_reader(guild_id: int) -> lexical.ReadBlob:
    """:func:`_blob_reader` for a Word file, which holds no WebP: one is
    redrawn as a picture it can show, once however often the file shows it."""
    from app.services.tenant import thumbnails

    read = _blob_reader(guild_id)

    @cache
    def read_for_word(key: str) -> bytes:
        data = read(key)
        header = read_image_header(data)
        if header is not None and header.content_type == "image/webp":
            return thumbnails.for_word(data, key)
        return data

    return read_for_word


@lru_cache(maxsize=8)
def _brand_cuts(guild_id: int, key: str, name: str) -> dict[bool, bytes]:
    """An uploaded brand font's cuts, decoded once per stored file: a font
    replaced is a new file."""
    return faces.font_cuts(_blob_reader(guild_id)(key), name)


def _brand_fonts(guild_id: int, item: RenderItem) -> dict[str, dict[bool, bytes]]:
    """The cuts of each brand font ``item`` names, by its brand name."""
    fonts: dict[str, dict[bool, bytes]] = {}
    for font in item.data.get("fonts") or []:
        try:
            fonts[font["name"]] = _brand_cuts(guild_id, font["key"], font["name"])
        except Exception:
            # Gone from storage, or not a font: its text keeps the app's own.
            logger.warning(
                "brand font %s not drawn in an export", font.get("key"), exc_info=True
            )
    return fonts


def _compile(
    template: Path, format: str, item: RenderItem, guild_id: int, user_id: int | None
) -> bytes:
    # Data crosses into the template ONLY as a sys.inputs string: the
    # template decodes it with
    # json(bytes(sys.inputs.data)) — user text is data, never Typst markup.
    return typst_pool.compile(
        str(template),
        guild_id=guild_id,
        user_id=user_id,
        format=format,
        sys_inputs={"data": json.dumps(item.data, ensure_ascii=False)},
        font_paths=[str(FONTS_DIR)],
        ignore_system_fonts=True,
        package_path=str(TEMPLATES_DIR / "packages"),
    )


def _compile_with_assets(
    template: Path, format: str, item: RenderItem, guild_id: int, user_id: int | None
) -> bytes:
    """Compile with referenced images staged into the project root — Typst
    reads files only under its root, so a temp dir holds a copy of the template
    plus an assets/ folder. Two sources feed it: storage-backed upload images
    (``data["assets"]``, keyed into guild storage) and inline bytes
    (``assets_inline``, e.g. the guild-icon header decoded from the guild
    row)."""
    import shutil
    import tempfile

    read = _blob_reader(guild_id)
    with tempfile.TemporaryDirectory(prefix="export-render-") as tmp:
        root = Path(tmp)
        main = root / template.name
        shutil.copyfile(template, main)
        # The modules a template imports (``_common.typ``) sit beside it.
        for module in template.parent.glob("_*.typ"):
            shutil.copyfile(module, root / module.name)
        assets_dir = root / "assets"
        assets_dir.mkdir()
        # The brand's uploaded fonts, found by the name the text gives them.
        brand_dir = root / "fonts"
        brand_dir.mkdir()
        for index, cut in enumerate(
            cut
            for cuts in _brand_fonts(guild_id, item).values()
            for cut in cuts.values()
        ):
            (brand_dir / f"{index}.ttf").write_bytes(cut)
        staged: set[str] = set()
        # How many pixels wide each picture is, for one drawn at its own size.
        naturals: dict[str, int] = {}
        for asset in item.data.get("assets") or []:
            try:
                content = read(asset["key"])
            except Exception:
                # Gone from storage: skip — the block degrades below rather
                # than the whole export failing.
                continue
            # Names come from safe_filename_component — no traversal.
            (assets_dir / asset["name"]).write_bytes(content)
            staged.add(asset["name"])
            # Read from its header, never decoded; one of a kind python-docx
            # doesn't know is measured by Typst.
            with suppress(Exception):
                naturals[asset["name"]] = Image.from_blob(content).px_width
        # Inline assets (filename -> bytes) are already validated (raster,
        # size-capped) at the branding layer; filenames are literals we choose.
        for name, blob in item.assets_inline.items():
            (assets_dir / name).write_bytes(blob)
            staged.add(name)

        # Typst FAILS the compile on a missing image file, so any picture
        # whose asset didn't stage degrades to its alt text: an image block,
        # or a picture in a table cell's or a header's runs. A callout and a column hold
        # blocks of their own, so the walk goes into them too.
        def alt_run(picture: dict) -> dict | None:
            if picture.get("asset") and picture["asset"] not in staged:
                return {"text": picture.get("alt") or "[image]"}
            return None

        def sized(picture: dict) -> dict:
            natural = naturals.get(picture.get("asset") or "")
            return {**picture, "natural": natural} if natural else picture

        def bulleted(block: dict) -> dict:
            """A list whose own bullet didn't stage has the usual one."""
            asset = (block.get("bullet") or {}).get("asset")
            return {
                **block,
                "bullet": {}
                if asset and asset not in staged
                else block.get("bullet") or {},
                "items": [
                    {
                        **item,
                        "children": [bulleted(c) for c in item.get("children") or []],
                    }
                    for item in block.get("items") or []
                ],
            }

        def in_runs(value: Any) -> Any:
            """The same for each picture among the words anywhere in ``value``."""
            if isinstance(value, list):
                return [in_runs(each) for each in value]
            if not isinstance(value, dict):
                return value
            if picture := value.get("picture"):
                return alt_run(picture) or {"picture": sized(picture)}
            return {key: in_runs(each) for key, each in value.items()}

        def degrade(blocks: list) -> list:
            out = []
            for b in blocks:
                if b.get("type") == "image" and (run := alt_run(b)):
                    b = {"type": "paragraph", "runs": [run]}
                elif b.get("type") == "image":
                    b = sized(b)
                elif b.get("type") == "table":
                    b = {**b, "rows": in_runs(b.get("rows") or [])}
                elif b.get("type") == "list":
                    b = bulleted(b)
                elif b.get("type") == "headerfooter":
                    b = {**b, "blocks": in_runs(degrade(b["blocks"]))}
                elif b.get("type") in ("callout", "shape"):
                    b = {**b, "blocks": degrade(b.get("blocks") or [])}
                elif b.get("type") == "columns":
                    b = {**b, "columns": [degrade(c) for c in b.get("columns") or []]}
                out.append(b)
            return out

        data = dict(item.data)
        data["blocks"] = degrade(data.get("blocks") or [])
        return typst_pool.compile(
            str(main),
            guild_id=guild_id,
            user_id=user_id,
            root=str(root),
            format=format,
            sys_inputs={"data": json.dumps(data, ensure_ascii=False)},
            font_paths=[str(FONTS_DIR), str(brand_dir)],
            ignore_system_fonts=True,
            package_path=str(TEMPLATES_DIR / "packages"),
        )
