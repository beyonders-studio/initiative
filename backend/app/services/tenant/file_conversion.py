"""Convert to edit: an uploaded file becomes one the editor keeps.

An uploaded file of a type that converts (``FileTypeSpec.converts_to``) opens
to read, with **Edit** beside it; editing it converts it, as a word processor
converts a file in an older format before it edits one. The file itself
changes type, so its id, name, initiative, tags, sharing, comments and links
stay as they are and nothing pointing at it changes. Its uploaded versions go,
and their stored files are released once that has committed; export gets a
file back out.

A spreadsheet is read by the importer a workbook's own import uses
(:mod:`app.services.tenant.spreadsheet_import`); Markdown and plain text by
the server's copy of the editor (:func:`app.services.editor_engine.from_markdown`);
and a Word, OpenDocument text or Pages file by :mod:`app.services.tenant.document_import`,
whose XHTML the wiki importer's walker makes a document, its pictures
stored as the editor stores one and its comments said to the document's editors,
on the words they are on. So a converted file is the same kind of object
as one made in the app.
"""

from __future__ import annotations

import asyncio
import io
import json
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import HTTPException, status
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.body_limit import DOCUMENT_MAX_REQUEST_BYTES
from app.core.editor_nodes import nodes_in
from app.core.file_types import FileType, spec_of
from app.core.messages import FileMessages
from app.core.tools import Tool
from app.models.tenant.comment import QUOTE_LENGTH
from app.models.tenant.file import File, FileVersion
from app.services import editor_engine, storage_config
from app.services.import_engine.comments import ImportedComment, write_comments
from app.services.import_engine.confluence_storage import storage_to_lexical
from app.services.import_engine.engine import read_payload
from app.services.tenant import (
    attachments,
    body_states,
    document_import,
    file_versions,
    spreadsheet_import,
)
from app.services.tenant.collaboration import saved_state
from app.services.tenant.document_import import ReadConversation
from app.services.tenant.files import normalize_file_content

#: The largest uploaded file converted: the largest a single upload of one is.
MAX_CONVERT_BYTES = attachments.MAX_FILE_SIZE


@dataclass(frozen=True)
class _Picture:
    """A picture a converted document shows, to store under ``filename``."""

    filename: str
    data: bytes
    content_type: str


def _refuse(code: int, detail: str) -> HTTPException:
    return HTTPException(status_code=code, detail=detail)


async def convert(
    session: AsyncSession, guild_id: int, file: File, user_id: int
) -> tuple[list[FileVersion], list[str]]:
    """Make ``file`` the type it converts to, from its current version, and
    delete its versions. Returns the deleted versions and the URLs of the
    pictures it stored. Its comments are written by ``user_id``, under the names
    the file gives. The caller commits, then releases the versions' files
    (:func:`file_versions.release_files`); if the commit fails, it takes the
    pictures back (:func:`file_versions.discard_orphans`)."""
    # One conversion at a time, read fresh once it holds the lock, so two
    # cannot both read the version the first one deletes.
    await session.exec(
        select(File)
        .where(File.id == file.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    spec = spec_of(file.file_type)
    version = file.current_version
    if spec.converts_to is None or version is None:
        raise _refuse(status.HTTP_400_BAD_REQUEST, FileMessages.NOT_CONVERTIBLE)
    if (version.file_size or 0) > MAX_CONVERT_BYTES:
        raise _refuse(
            status.HTTP_413_CONTENT_TOO_LARGE, FileMessages.TOO_LARGE_TO_CONVERT
        )
    (key,) = attachments.upload_names([version.file_url])
    data = await asyncio.to_thread(read_payload, guild_id, key)
    if data is None:
        raise _refuse(status.HTTP_400_BAD_REQUEST, FileMessages.INVALID_FILE)

    if file.file_type in (FileType.pages, FileType.numbers) and _locked(data):
        raise _refuse(status.HTTP_400_BAD_REQUEST, FileMessages.PASSWORD_PROTECTED)

    stem = Path(version.original_filename or file.name).stem or file.name
    content, pictures, comments = await _content(
        spec.converts_to, file.file_type, data, stem, guild_id
    )
    if len(json.dumps(content)) > DOCUMENT_MAX_REQUEST_BYTES:
        raise _refuse(
            status.HTTP_413_CONTENT_TOO_LARGE, FileMessages.TOO_LARGE_TO_CONVERT
        )
    if pictures:
        await storage_config.ensure_storage_config_fresh(session)
    stored: list[str] = []
    try:
        for picture in pictures:
            stored.append(
                await attachments.store_upload(
                    session,
                    guild_id=guild_id,
                    filename=picture.filename,
                    data=picture.data,
                    content_type=picture.content_type,
                    initiative_id=file.initiative_id,
                )
            )
        if pictures:
            # The upload they came in is released once this commits.
            await attachments.enforce_storage_quota(
                session,
                guild_id=guild_id,
                incoming_bytes=sum(len(p.data) for p in pictures)
                - (version.file_size or 0),
            )
        versions = await file_versions.versions_newest_first(session, file)
        # The file stops pointing at a version before its versions go.
        file.current_version = None
        await session.flush()
        for gone in versions:
            await session.delete(gone)
        file.file_type = spec.converts_to
        file.content = content
        file.yjs_state = None
        if comments:
            # The words' marks are in the live document alone.
            file.yjs_state = await saved_state(body_states.LEXICAL, None, content)
            if file.yjs_state is None:
                # The original goes, and the words its comments are on with it.
                raise _refuse(status.HTTP_400_BAD_REQUEST, FileMessages.INVALID_FILE)
            file.content = await body_states.saved_content(
                body_states.LEXICAL, file.yjs_state, content
            )
            await write_comments(
                session,
                subject_type=Tool.file.value,
                subject_id=file.id,
                comments=_imported(
                    comments, content, version.original_filename or file.name
                ),
                context=None,
                member_handles={},
                importer_id=user_id,
            )
        file.updated_at = datetime.now(UTC)
        session.add(file)
    except BaseException:
        # Nothing has committed, so the pictures stored so far are nobody's.
        attachments.delete_blobs(guild_id, attachments.upload_names(stored))
        raise
    return versions, stored


def _locked(data: bytes) -> bool:
    """Whether a Pages or Numbers file needs a password: one since 2013 holds
    its verifier, and an older one's parts are in no compression a zip has."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as package:
            return any(
                info.filename == ".iwpv2"
                or info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                for info in package.infolist()
            )
    except zipfile.BadZipFile:
        return False


async def _content(
    target: FileType, source: FileType, data: bytes, stem: str, guild_id: int
) -> tuple[dict[str, Any], list[_Picture], list[ReadConversation]]:
    """The content a file of ``source`` type holding ``data`` converts to, the
    pictures it shows and its comments."""
    if target is FileType.sheet:
        # Named with the type's own extension, which is what the importer
        # reads a format from; a text table's one sheet takes the file's name.
        sheets = await asyncio.to_thread(
            spreadsheet_import.parse_spreadsheet_file,
            f"{stem}{spec_of(source).extensions[0]}",
            data,
            strict=True,
        )
        return (
            normalize_file_content(
                {"schema_version": 3, "kind": "spreadsheet", "sheets": sheets},
                file_type=FileType.sheet,
            ),
            [],
            [],
        )
    if source in (FileType.docx, FileType.odt, FileType.pages):
        content, pictures, comments = await asyncio.to_thread(
            _document, source, data, guild_id
        )
        content = normalize_file_content(content, file_type=FileType.lexical)
        return content, pictures, comments
    # Read whole or not at all: the original goes once this converts.
    text = spreadsheet_import.decode_text(data)
    if text is None:
        raise _refuse(status.HTTP_400_BAD_REQUEST, FileMessages.UNREADABLE_TEXT)
    try:
        content = await editor_engine.from_markdown(text, plain=source == FileType.txt)
    except editor_engine.EditorError as exc:
        raise _refuse(status.HTTP_400_BAD_REQUEST, FileMessages.INVALID_FILE) from exc
    return normalize_file_content(content, file_type=FileType.lexical), [], []


def _document(
    source: FileType, data: bytes, guild_id: int
) -> tuple[dict[str, Any], list[_Picture], list[ReadConversation]]:
    """A Word, OpenDocument text or Pages file as the editor's document, the
    pictures it shows, each named as the editor names an image it stores, and
    its comments. A picture that isn't an image the editor shows keeps its
    description."""
    read = document_import.read_document(source, data)
    named: dict[str, _Picture] = {}
    for part, picture in read.pictures.items():
        content_type = attachments.detect_document_image_type(picture)
        if content_type is not None:
            named[part] = _Picture(
                attachments.new_upload_filename(
                    attachments.IMAGE_SUFFIXES[content_type]
                ),
                picture,
                content_type,
            )

    def written(xhtml: str) -> dict[str, Any]:
        return storage_to_lexical(
            xhtml,
            image=lambda part: (
                f"{attachments.UPLOADS_URL_PREFIX}{guild_id}/{named[part].filename}"
                if part in named
                else None
            ),
        ).content

    content = written(read.xhtml)
    root = content["root"]
    root["children"][:0] = [
        {
            **written(xhtml)["root"],
            "type": "headerfooter",
            "$": {"part": part, "pages": pages},
        }
        for part, pages, xhtml in read.headers
    ]
    if read.page:
        root["$"] = read.page
    # What the document holds once the walker is done, which drops a picture
    # in a table it flattens to text.
    shown = attachments.upload_names(attachments.extract_upload_urls(content))
    pictures = [p for p in named.values() if p.filename in shown]
    return content, pictures, read.comments


def _quotes(content: dict[str, Any]) -> dict[str, str]:
    """The words each comment is on, by the id they are marked with, with a
    space between one line's and the next's."""
    quotes: dict[str, str] = {}
    lines: dict[str, int] = {}
    line = 0

    def read(node: Any) -> None:
        nonlocal line
        if not isinstance(node, dict):
            return
        if node.get("type") == "text":
            for mark in (node.get("$") or {}).get("comments", ()):
                said = quotes.get(mark, "")
                if len(said) < QUOTE_LENGTH:
                    between = " " if said and lines[mark] != line else ""
                    quotes[mark] = said + between + node["text"]
                lines[mark] = line
            return
        if node.get("type") != "link":
            line += 1
        for child in nodes_in(node):
            read(child)

    read(content.get("root"))
    return {mark: said.strip()[:QUOTE_LENGTH] for mark, said in quotes.items()}


def _imported(
    conversations: list[ReadConversation], content: dict[str, Any], filename: str
) -> Iterator[ImportedComment]:
    """A file's comments as an import writes them, each first comment before the
    replies to it. One whose author the file doesn't name is the file's."""
    quotes = _quotes(content)
    for conversation in conversations:
        mark = conversation.mark
        for index, said in enumerate(conversation.said):
            first = index == 0
            yield ImportedComment(
                body=said.body,
                author_name=said.author or filename,
                created_at=said.at,
                external_ref=mark if first else None,
                reply_to_ref=None if first else mark,
                words_id=mark,
                # One on a picture has no words to quote.
                quote=(quotes.get(mark) or "…") if first else None,
                resolved_at=datetime.now(UTC)
                if first and conversation.resolved
                else None,
            )
