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
from collections import Counter
from collections.abc import Iterator, Mapping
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
from app.core.user_display import display_name, handle_of
from app.db import gucs
from app.db.query import ids_in
from app.db.session import raise_flag
from app.models.platform.user_profile_view import MemberProfile
from app.models.tenant.comment import IMPORTED_FROM_LENGTH, QUOTE_LENGTH
from app.models.tenant.file import File, FileVersion
from app.models.tenant.initiative import InitiativeMember
from app.schemas.tenant.brand import Theme
from app.schemas.tenant.import_job import BackupPlanPerson
from app.services import editor_engine, storage_config
from app.services.import_engine.comments import ImportedComment, write_comments
from app.services.import_engine.common import handle_key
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

#: The types read by :mod:`document_import`, which bring their comments.
_WITH_COMMENTS = (FileType.docx, FileType.odt, FileType.pages)


@dataclass(frozen=True)
class _Picture:
    """A picture a converted document shows, to store under ``filename``."""

    filename: str
    data: bytes
    content_type: str


def _refuse(code: int, detail: str) -> HTTPException:
    return HTTPException(status_code=code, detail=detail)


async def _uploaded(guild_id: int, file: File) -> tuple[FileType, FileVersion, bytes]:
    """The type ``file`` converts to, the version it does from, and what that holds. Refused where the
    file doesn't convert, or can't be read."""
    target, version = spec_of(file.file_type).converts_to, file.current_version
    if target is None or version is None:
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
    return target, version, data


async def comment_people(
    session: AsyncSession, guild_id: int, file: File
) -> list[BackupPlanPerson]:
    """Everybody whose comments converting ``file`` would bring, by the name the
    file gives them, most comments first. A name that is exactly one member of
    the initiative's suggests that member, for a person to confirm."""
    if file.file_type not in _WITH_COMMENTS:
        return []
    _, _, data = await _uploaded(guild_id, file)
    read = await asyncio.to_thread(document_import.read_document, file.file_type, data)
    names: dict[str, str] = {}
    counts: Counter[str] = Counter()
    for conversation in read.comments:
        for said in conversation.said:
            if said.author:
                names.setdefault(handle_key(said.author), said.author)
                counts[handle_key(said.author)] += 1
    if not names:
        return []
    known: dict[str, set[int]] = {}
    for member in await session.exec(
        select(MemberProfile)
        .join(InitiativeMember, InitiativeMember.user_id == MemberProfile.id)
        .where(InitiativeMember.initiative_id == file.initiative_id)
    ):
        for name in (display_name(member), handle_of(member)):
            if handle_key(name) in names:
                known.setdefault(handle_key(name), set()).add(member.id)
    return [
        BackupPlanPerson(
            handle=names[key],
            comment_count=count,
            suggested_user_id=next(iter(known[key]))
            if len(known.get(key, ())) == 1
            else None,
        )
        for key, count in counts.most_common()
    ]


async def _matched(
    session: AsyncSession, file: File, people: Mapping[str, int]
) -> dict[str, int]:
    """``people`` who are members of the file's initiative now, by the name the
    file gives each."""
    if not people:
        return {}
    members = set(
        await session.exec(
            select(InitiativeMember.user_id).where(
                InitiativeMember.initiative_id == file.initiative_id,
                ids_in(InitiativeMember.user_id, set(people.values())),
            )
        )
    )
    return {
        handle_key(name): user_id
        for name, user_id in people.items()
        if user_id in members
    }


async def convert(
    session: AsyncSession,
    guild_id: int,
    file: File,
    user_id: int,
    people: Mapping[str, int],
) -> tuple[list[FileVersion], list[str]]:
    """Make ``file`` the type it converts to, from its current version, and
    delete its versions. Returns the deleted versions and the URLs of the
    pictures it stored. Its comments are by the member ``people`` says each name
    is, and otherwise written by ``user_id`` under the name the file gives. The
    caller commits, then releases the versions' files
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
    target, version, data = await _uploaded(guild_id, file)
    stem = Path(version.original_filename or file.name).stem or file.name
    content, pictures, comments, theme = await _content(
        target, file.file_type, data, stem, guild_id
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
        file.file_type = target
        file.content = content
        file.theme = theme.model_dump(mode="json") if theme else None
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
            # A comment keeps the author it was matched to, as an import's does.
            await raise_flag(session, gucs.IMPORTING)
            await write_comments(
                session,
                subject_type=Tool.file.value,
                subject_id=file.id,
                comments=_imported(
                    comments, content, version.original_filename or file.name
                ),
                context=None,
                member_handles=await _matched(session, file, people),
                importer_id=user_id,
            )
            await raise_flag(session, gucs.IMPORTING, False)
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
) -> tuple[dict[str, Any], list[_Picture], list[ReadConversation], Theme | None]:
    """The content a file of ``source`` type holding ``data`` converts to, the
    pictures it shows, its comments and the theme it uses."""
    if target is FileType.sheet:
        # Named with the type's own extension, which is what the importer
        # reads a format from; a text table's one sheet takes the file's name.
        sheets, theme = await asyncio.to_thread(
            spreadsheet_import.parse_workbook,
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
            theme,
        )
    if source in _WITH_COMMENTS:
        content, pictures, comments, theme = await asyncio.to_thread(
            _document, source, data, guild_id
        )
        content = normalize_file_content(content, file_type=FileType.lexical)
        return content, pictures, comments, theme
    # Read whole or not at all: the original goes once this converts.
    text = spreadsheet_import.decode_text(data)
    if text is None:
        raise _refuse(status.HTTP_400_BAD_REQUEST, FileMessages.UNREADABLE_TEXT)
    try:
        content = await editor_engine.from_markdown(text, plain=source == FileType.txt)
    except editor_engine.EditorError as exc:
        raise _refuse(status.HTTP_400_BAD_REQUEST, FileMessages.INVALID_FILE) from exc
    return normalize_file_content(content, file_type=FileType.lexical), [], [], None


def _document(
    source: FileType, data: bytes, guild_id: int
) -> tuple[dict[str, Any], list[_Picture], list[ReadConversation], Theme | None]:
    """A Word, OpenDocument text or Pages file as the editor's document, the
    pictures it shows, each named as the editor names an image it stores, and
    its comments and the theme it uses. A picture that isn't an image the editor shows keeps its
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
    return content, pictures, read.comments, read.theme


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
                author_handle=said.author or None,
                author_name=said.author or filename,
                imported_from=filename[:IMPORTED_FROM_LENGTH],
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
