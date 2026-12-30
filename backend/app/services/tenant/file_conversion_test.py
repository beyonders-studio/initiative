"""Convert to edit, through the real routes."""

from __future__ import annotations

import io
import zipfile

import pytest
from docx import Document
from docx.shared import Inches
from httpx2 import AsyncClient
from PIL import Image
from sqlalchemy.exc import IntegrityError
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.user_display import handle_of
from app.models.platform.guild import CommunityRole
from app.models.tenant.comment import Comment, CommentAudience
from app.models.tenant.file import File, FileVersion
from app.models.tenant.upload import Upload
from app.services import editor_engine
from app.services.tenant import attachments, body_states, file_conversion
from app.testing import route_session_to_guild


async def _upload(
    client: AsyncClient, actor, filename: str, body: bytes, name: str = "Budget"
) -> dict:
    uploaded = await client.post(
        actor.g("/files/upload"),
        headers=actor.headers,
        data={"name": name, "initiative_id": str(actor.initiative.id)},
        files={"file": (filename, body, "application/octet-stream")},
    )
    assert uploaded.status_code == 201, uploaded.text
    return uploaded.json()


async def _convert(client: AsyncClient, actor, file_id: int):
    return await client.post(
        actor.g(f"/files/{file_id}/convert"), headers=actor.headers
    )


async def test_a_csv_becomes_a_spreadsheet_and_lets_its_upload_go(
    client: AsyncClient, acting_user, session, monkeypatch
):
    """Only somebody who may edit the file converts it, and one too large to
    convert stays as it was. A file that converts to nothing is refused, and
    a Word file that does not read stays as it was."""
    owner = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    reader = await acting_user(
        guild_role=CommunityRole.member,
        guild=owner.guild,
        initiative=owner.initiative,
        initiative_role="member",
    )
    uploaded = await _upload(client, owner, "budget.csv", b"Item,Cost\nTea,3\n")
    assert uploaded["converts_to"] == "sheet"

    refused = await _convert(client, reader, uploaded["id"])
    assert refused.status_code in (403, 404)

    with monkeypatch.context() as patched:
        patched.setattr(file_conversion, "MAX_CONVERT_BYTES", 4)
        refused = await _convert(client, owner, uploaded["id"])
        assert refused.status_code == 413
        assert refused.json()["code"] == "FILE_TOO_LARGE_TO_CONVERT"
        kept = await client.get(
            owner.g(f"/files/{uploaded['id']}"), headers=owner.headers
        )
        assert kept.json()["file_type"] == "csv"

    converted = await _convert(client, owner, uploaded["id"])

    assert converted.status_code == 200, converted.text
    body = converted.json()
    assert (body["id"], body["name"]) == (uploaded["id"], "Budget")
    assert (body["file_type"], body["kind"], body["converts_to"]) == (
        "sheet",
        "spreadsheet",
        None,
    )
    (sheet,) = body["content"]["sheets"]
    assert sheet["cells"]["1:1"] == 3
    assert body["file_url"] is None
    await route_session_to_guild(session, owner.guild.id)
    assert (await session.exec(select(FileVersion))).first() is None
    assert (await session.exec(select(Upload))).first() is None
    assert await attachments.get_guild_storage_usage(owner.guild.id) == 0

    uploaded = await _upload(
        client, owner, "report.pdf", b"%PDF-1.4 a report", name="Report"
    )
    assert uploaded["converts_to"] is None
    refused = await _convert(client, owner, uploaded["id"])
    assert refused.status_code == 400
    assert refused.json()["code"] == "FILE_NOT_CONVERTIBLE"

    broken = io.BytesIO()
    with zipfile.ZipFile(broken, "w") as package:
        package.writestr("word/document.xml", "<w:document")
    uploaded = await _upload(
        client, owner, "minutes.docx", broken.getvalue(), name="Minutes"
    )
    refused = await _convert(client, owner, uploaded["id"])
    assert refused.status_code == 400
    assert refused.json()["code"] == "FILE_INVALID_FILE"
    kept = await client.get(owner.g(f"/files/{uploaded['id']}"), headers=owner.headers)
    assert kept.json()["file_type"] == "docx"


def _png() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (40, 20), "red").save(out, "PNG")
    return out.getvalue()


_PNG = _png()


def _word_with_a_picture() -> bytes:
    word = Document()
    word.add_heading("Minutes", 1)
    word.add_picture(io.BytesIO(_PNG), width=Inches(1))
    saved = io.BytesIO()
    word.save(saved)
    return saved.getvalue()


async def test_a_word_file_becomes_a_document_and_its_pictures_uploads(
    client: AsyncClient, acting_user, session, monkeypatch
):
    """Text becomes a document too, in whatever encoding it came. The pictures
    a failed conversion stored are taken back."""
    owner = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    uploaded = await _upload(client, owner, "minutes.docx", _word_with_a_picture())
    assert uploaded["converts_to"] == "lexical"

    converted = await _convert(client, owner, uploaded["id"])

    assert converted.status_code == 200, converted.text
    root = converted.json()["content"]["root"]
    # python-docx starts a document on US Letter.
    assert root["$"]["pgSz"] == {"w": 12_240, "h": 15_840}
    heading, shown = root["children"]
    assert heading["tag"] == "h1"
    (image,) = shown["children"]
    await route_session_to_guild(session, owner.guild.id)
    (stored,) = (await session.exec(select(Upload))).all()
    assert image["src"] == f"/uploads/{owner.guild.id}/{stored.filename}"
    assert (stored.initiative_id, stored.content_type) == (
        owner.initiative.id,
        "image/png",
    )
    assert await attachments.get_guild_storage_usage(owner.guild.id) == len(_PNG)

    for index, (filename, body, first) in enumerate(
        (
            ("notes.md", b"# Minutes\n\nTea was **late**.\n", "heading"),
            ("notes.txt", b"# not a heading\nsecond line\n", "paragraph"),
            ("notes.txt", "caf\u00e9 au lait\n".encode("cp1252"), "paragraph"),
        )
    ):
        text = await _upload(client, owner, filename, body, name=f"Notes {index}")

        converted = await _convert(client, owner, text["id"])

        assert converted.status_code == 200, converted.text
        document = converted.json()
        assert document["file_type"] == "lexical", body
        (top, *_) = document["content"]["root"]["children"]
        assert top["type"] == first, body
        assert "\ufffd" not in str(top), body

    uploaded = await _upload(
        client, owner, "minutes.docx", _word_with_a_picture(), name="Minutes"
    )
    removed: list[str] = []
    monkeypatch.setattr(
        attachments, "delete_blobs", lambda _guild, names: removed.extend(names)
    )

    converting_now: list[bool] = []
    convert, commit = file_conversion.convert, AsyncSession.commit

    async def converting(*args, **kwargs):
        converting_now.append(True)
        return await convert(*args, **kwargs)

    async def refuse_once_converted(self):
        if converting_now:
            raise IntegrityError("COMMIT", None, Exception("refused"))
        await commit(self)

    with monkeypatch.context() as refusing:
        refusing.setattr(file_conversion, "convert", converting)
        refusing.setattr(AsyncSession, "commit", refuse_once_converted)
        with pytest.raises(IntegrityError):
            await _convert(client, owner, uploaded["id"])

    (name,) = removed
    assert name.endswith(".png")


async def test_a_word_files_comments_are_said_to_its_editors_on_their_words(
    client: AsyncClient, acting_user, session, monkeypatch
):
    """The words' marks are in the live document, and not in what is saved. A
    file the editor makes no live document of stays as it was."""
    owner = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    document = Document()
    line = document.add_paragraph("Tea at ")
    document.add_comment(line.add_run("four"), text="Or five?", author="Ann")
    out = io.BytesIO()
    document.save(out)
    uploaded = await _upload(client, owner, "minutes.docx", out.getvalue())

    async def failing(_content):
        raise editor_engine.EditorError("no answer")

    with monkeypatch.context() as patched:
        patched.setattr(editor_engine, "bootstrap", failing)
        refused = await _convert(client, owner, uploaded["id"])
    assert refused.status_code == 400
    kept = await client.get(owner.g(f"/files/{uploaded['id']}"), headers=owner.headers)
    assert kept.json()["file_type"] == "docx"

    converted = await _convert(client, owner, uploaded["id"])

    assert converted.status_code == 200, converted.text
    content = converted.json()["content"]
    assert not body_states.holds_suggestions(content["root"])
    await route_session_to_guild(session, owner.guild.id)
    (said,) = (await session.exec(select(Comment))).all()
    assert (said.subject_id, said.content, said.quote) == (
        uploaded["id"],
        "Or five?",
        "four",
    )
    assert (said.audience, said.resolved_at) == (CommentAudience.editors, None)
    assert (said.created_by, said.imported_author_name) == (owner.user.id, "Ann")
    state = (await session.exec(select(File.yjs_state))).one()
    live = await editor_engine.render(state, suggestions=True)
    (words,) = [
        node
        for node in live["root"]["children"][0]["children"]
        if "comments" in node.get("$", {})
    ]
    assert (words["text"], words["$"]["comments"]) == ("four", [said.suggestion_id])


async def test_a_files_comments_are_by_the_members_its_names_are(
    client: AsyncClient, acting_user, session
):
    """Whoever converts it says who each name is, among the members of its
    initiative, and the comment says which file it came from."""
    owner = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    ann = await acting_user(
        guild_role=CommunityRole.member,
        guild=owner.guild,
        initiative=owner.initiative,
        initiative_role="member",
    )
    outsider = await acting_user(guild_role=CommunityRole.member, guild=owner.guild)
    handle = handle_of(ann.user)
    document = Document()
    line = document.add_paragraph("")
    for said, name in (
        ("One", handle),
        ("Two", handle),
        ("Three", "Bo"),
        ("Four", "Cy"),
    ):
        document.add_comment(line.add_run(said), text=said, author=name)
    out = io.BytesIO()
    document.save(out)
    uploaded = await _upload(client, owner, "minutes.docx", out.getvalue())
    path = owner.g(f"/files/{uploaded['id']}/convert")

    assert (await client.get(path, headers=ann.headers)).status_code in (403, 404)
    asked = await client.get(path, headers=owner.headers)
    assert asked.status_code == 200, asked.text
    assert [
        (each["handle"], each["comment_count"], each["suggested_user_id"])
        for each in asked.json()["people"]
    ] == [(handle, 2, ann.user.id), ("Bo", 1, None), ("Cy", 1, None)]

    converted = await client.post(
        path,
        headers=owner.headers,
        json={"people": {handle: ann.user.id, "Bo": outsider.user.id}},
    )

    assert converted.status_code == 200, converted.text
    await route_session_to_guild(session, owner.guild.id)
    said = (await session.exec(select(Comment))).all()
    assert {
        (each.content, each.created_by, each.imported_author_name) for each in said
    } == {
        ("One", ann.user.id, None),
        ("Two", ann.user.id, None),
        ("Three", owner.user.id, "Bo"),
        ("Four", owner.user.id, "Cy"),
    }
    assert {each.imported_from for each in said} == {"minutes.docx"}


async def test_a_mac_file_keeps_its_type_and_a_locked_one_is_refused(
    client: AsyncClient, acting_user
):
    """A Pages or Numbers file converts and a Keynote file doesn't. Each
    downloads as what it is, and one that needs a password says so."""
    owner = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    locked = io.BytesIO()
    with zipfile.ZipFile(locked, "w") as package:
        package.writestr("Index/Document.iwa", b"")
        package.writestr(".iwpv2", b"")
    for name, target, media in (
        ("notes.pages", "lexical", "pages"),
        ("budget.numbers", "sheet", "numbers"),
        ("pitch.key", None, "keynote"),
    ):
        uploaded = await _upload(client, owner, name, locked.getvalue(), name=name)
        assert uploaded["converts_to"] == target

        download = await client.get(
            owner.g(f"/files/{uploaded['id']}/download"), headers=owner.headers
        )
        assert download.headers["content-type"] == f"application/vnd.apple.{media}"

        refused = await _convert(client, owner, uploaded["id"])
        assert refused.status_code == 400
        assert refused.json()["code"] == (
            "FILE_PASSWORD_PROTECTED" if target else "FILE_NOT_CONVERTIBLE"
        )
