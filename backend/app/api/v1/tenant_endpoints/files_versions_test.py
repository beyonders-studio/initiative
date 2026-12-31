"""
Integration tests for file-version endpoints:
upload new version, list versions, download a specific version, delete a version.
"""

import json

import pytest
from httpx2 import AsyncClient
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.file_types import FileType
from app.models.platform.guild import CommunityRole
from app.models.tenant.file import (
    File,
    FileVersion,
)
from app.models.tenant.resource_grant import ResourceAccessLevel
from app.models.tenant.upload import Upload
from app.services.storage import get_guild_storage
from app.services.tenant import attachments as attachments_service
from app.testing import create_folder, create_resource_grant
from app.testing.plugin_clients import install_headers, install_plugin

PDF_BYTES = b"%PDF-1.4 first version body"
PDF_BYTES_V2 = b"%PDF-1.4 second version body that differs"
PDF_BYTES_V3 = b"%PDF-1.4 third version body, differing again"
# A small PDF that comfortably fits under the shrunk cap below.
_TINY_PDF = b"%PDF-1.4 tiny body for size tests"
#: A real 1x1 PNG — the header reader walks IHDR, so a stub signature is not
#: enough to be identified as one.
_TINY_PNG = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx"
    b"\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00"
    b"\x00\x00\x00IEND\xaeB`\x82"
)
_MP4 = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"\x00" * 64


async def _upload_initial_file_doc(
    client: AsyncClient,
    actor,
    *,
    initiative,
    name: str = "Versioned Doc",
    content: bytes = PDF_BYTES,
    filename: str = "v1.pdf",
    content_type: str = "application/pdf",
) -> dict:
    """Create an uploaded file through the real upload endpoint (creates v1)."""
    response = await client.post(
        actor.g("/files/upload"),
        headers=actor.headers,
        data={"name": name, "initiative_id": str(initiative.id)},
        files={"file": (filename, content, content_type)},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _share(session: AsyncSession, doc: dict, actor, level) -> None:
    await create_resource_grant(
        session, await session.get(File, doc["id"]), user=actor.user, level=level
    )


async def test_an_upload_starts_at_version_one_for_any_author(
    client: AsyncClient,
    session: AsyncSession,
    acting_user,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Anybody who may make files can upload one, not only a guild admin.
    Everything the upload writes after the files row — its version — is the
    owner's to write, and the uploader is the owner only once their grant
    exists; a guild admin passes regardless, which is how the order went
    unnoticed. A picture features no image, and a new version may change
    format within its kind: a PNG may become a JPEG, and the file's type
    follows its current version. A duplicate is an uploaded file of its own,
    a copy of the file at its own version 1. A body at the size cap is taken;
    one byte over is refused with 413 and leaves nothing behind."""
    manager = await acting_user(guild_role=CommunityRole.member, initiative=True)
    admin = await acting_user(
        guild_role=CommunityRole.admin, guild=manager.guild, initiative=True
    )

    for uploader in (manager, admin):
        for filename, content, content_type in (
            ("floor-plan.png", _TINY_PNG, "image/png"),
            ("floor-plan.pdf", _TINY_PDF, "application/pdf"),
        ):
            resp = await client.post(
                uploader.g("/files/upload"),
                headers=uploader.headers,
                data={"name": filename, "initiative_id": str(uploader.initiative.id)},
                files={"file": (filename, content, content_type)},
            )
            assert resp.status_code == 201, (filename, resp.text)
            body = resp.json()
            assert body["file_content_type"] == content_type
            assert body["featured_image_url"] is None
            versions = (
                await session.exec(
                    select(FileVersion).where(FileVersion.file_id == body["id"])
                )
            ).all()
            assert [v.version_number for v in versions] == [1], filename

    doc = await _upload_initial_file_doc(client, manager, initiative=manager.initiative)
    duplicate = await client.post(
        manager.g(f"/files/{doc['id']}/duplicate"), headers=manager.headers
    )
    assert duplicate.status_code == 201, duplicate.text
    copy = duplicate.json()
    assert copy["file_type"] == "pdf"
    assert copy["file_url"] != doc["file_url"]
    for file in (doc, copy):
        resp = await client.get(
            manager.g(f"/files/{file['id']}/versions"), headers=manager.headers
        )
        assert resp.status_code == 200
        assert [
            (v["version_number"], v["is_current"]) for v in resp.json()["items"]
        ] == [(1, True)]
    downloaded = await client.get(
        manager.g(f"/files/{copy['id']}/download"), headers=manager.headers
    )
    assert downloaded.status_code == 200
    assert downloaded.content == PDF_BYTES

    site = await _upload_initial_file_doc(
        client,
        admin,
        initiative=admin.initiative,
        name="Site",
        content=_TINY_PNG,
        filename="site.png",
        content_type="image/png",
    )
    assert (site["file_type"], site["kind"], site["featured_image_url"]) == (
        "png",
        "image",
        None,
    )
    resp = await client.post(
        admin.g(f"/files/{site['id']}/versions"),
        headers=admin.headers,
        files={"file": ("site.jpg", b"\xff\xd8\xff\xe0\x00\x10JFIF\x00", "image/jpeg")},
    )
    assert resp.status_code == 201, resp.text
    read = await client.get(admin.g(f"/files/{site['id']}"), headers=admin.headers)
    assert read.json()["file_type"] == "jpeg"

    # Seed v1 while the cap is still large so the file exists.
    capped = await _upload_initial_file_doc(
        client, admin, initiative=admin.initiative, name="Capped"
    )
    cap = 4096
    monkeypatch.setattr(attachments_service, "MAX_FILE_SIZE", cap)
    at_cap = _TINY_PDF + b" " + b"B" * (cap - len(_TINY_PDF) - 1)
    oversized = b"%PDF-1.4 " + b"A" * (cap + 1)
    assert len(at_cap) == cap

    def upload(name: str, body: bytes):
        return client.post(
            admin.g("/files/upload"),
            headers=admin.headers,
            data={"name": name, "initiative_id": str(admin.initiative.id)},
            files={"file": (f"{name}.pdf", body, "application/pdf")},
        )

    def version(body: bytes):
        return client.post(
            admin.g(f"/files/{capped['id']}/versions"),
            headers=admin.headers,
            files={"file": ("v.pdf", body, "application/pdf")},
        )

    taken = await upload("Under cap", at_cap)
    assert taken.status_code == 201, taken.text
    assert taken.json()["file_size"] == cap
    refused = await upload("Too big", oversized)
    assert refused.status_code == 413
    assert refused.json()["code"] == "FILE_TOO_LARGE"
    docs = (
        await session.exec(
            select(File).where(File.initiative_id == admin.initiative.id)
        )
    ).all()
    assert all(d.name != "Too big" for d in docs)

    taken = await version(at_cap)
    assert taken.status_code == 201, taken.text
    assert (taken.json()["version_number"], taken.json()["file_size"]) == (2, cap)
    refused = await version(oversized)
    assert refused.status_code == 413
    assert refused.json()["code"] == "FILE_TOO_LARGE"
    versions = (
        await session.exec(
            select(FileVersion).where(FileVersion.file_id == capped["id"])
        )
    ).all()
    assert {v.version_number for v in versions} == {1, 2}


async def test_an_upload_is_shared_as_asked_and_numbered_beside_a_namesake(
    client: AsyncClient, session: AsyncSession, acting_user
) -> None:
    """An upload is made with the sharing it sends, so it is never readable by
    more people, not even for a moment; left out, the initiative's members
    read it. A name a file in its folder has comes back numbered, as a move
    numbers it, and the same name in another folder is free."""
    owner = await acting_user(guild_role=CommunityRole.member, initiative=True)
    trip = await create_folder(session, owner.initiative, owner.user, name="Trip")

    def upload(name: str, *, folder_id: int | None = None, grants=None):
        data = {"name": name, "initiative_id": str(owner.initiative.id)}
        if folder_id is not None:
            data["folder_id"] = str(folder_id)
        if grants is not None:
            data["grants"] = json.dumps(grants)
        return client.post(
            owner.g("/files/upload"),
            headers=owner.headers,
            data=data,
            files={"file": ("plan.pdf", _TINY_PDF, "application/pdf")},
        )

    def sharing(response) -> set[tuple]:
        assert response.status_code == 201, response.text
        return {
            (g["user_id"], g["all_initiative_members"], g["level"])
            for g in response.json()["grants"]
        }

    private = await upload("Plan", grants=[])
    assert sharing(private) == {(owner.user.id, False, "owner")}
    assert private.json()["name"] == "Plan"
    shared = await upload("Plan")
    assert sharing(shared) == {(owner.user.id, False, "owner"), (None, True, "read")}
    assert shared.json()["name"] == "Plan (1)"
    filed = await upload("Plan", folder_id=trip.id)
    assert filed.status_code == 201, filed.text
    assert filed.json()["name"] == "Plan"


async def test_a_plugin_copies_a_uploaded_file_under_its_uploader(
    client: AsyncClient, session: AsyncSession, acting_user, role_session
) -> None:
    """A plug-in with the file scopes copies the file an uploaded file shows, and
    the copy's version 1 names the file's uploader: a plug-in is never an
    author. The plug-in reads each stored file as an empty string and a cover from
    elsewhere as it is; a person reads the paths."""
    scopes = ["files:read", "files:write"]
    installed = await install_plugin(session, acting_user, role_session, granted=scopes)
    # Uploaded files are shared with the initiative the install is placed
    # in, and read is enough to copy a template.
    doc = await _upload_initial_file_doc(
        client,
        installed.seat,
        initiative=installed.placed,
        content=_TINY_PNG,
        filename="v1.png",
        content_type="image/png",
    )
    template = await session.get(File, doc["id"])
    assert template is not None
    template.is_template = True
    session.add(template)
    await session.commit()

    response = await client.post(
        installed.seat.g(f"/files/{doc['id']}/duplicate"),
        headers=install_headers(installed, scopes),
    )

    assert response.status_code == 201, response.text
    copy = response.json()
    assert (copy["file_url"], copy["featured_image_url"]) == ("", None)
    assert "/uploads/" not in response.text
    person = await client.get(
        installed.seat.g(f"/files/{copy['id']}"), headers=installed.seat.headers
    )
    assert person.json()["file_url"].startswith(f"/uploads/{installed.guild.id}/")
    assert person.json()["file_url"] != doc["file_url"]

    # A cover from elsewhere reaches the plug-in as it is; a PDF shows none.
    cover = "https://pictures.example/cover.png"
    updated = await client.patch(
        installed.seat.g(f"/files/{copy['id']}"),
        headers=installed.seat.headers,
        json={"featured_image_url": cover},
    )
    assert updated.status_code == 200, updated.text
    pdf = await _upload_initial_file_doc(
        client, installed.seat, initiative=installed.placed, name="Notes"
    )
    listed = await client.get(
        installed.seat.g("/files"), headers=install_headers(installed, scopes)
    )
    assert listed.status_code == 200, listed.text
    assert "/uploads/" not in listed.text
    assert {
        item["id"]: (item["file_url"], item["featured_image_url"])
        for item in listed.json()["items"]
    } == {doc["id"]: ("", None), copy["id"]: ("", cover), pdf["id"]: ("", None)}
    read = await client.get(
        installed.seat.g(f"/files/{doc['id']}"),
        headers=install_headers(installed, scopes),
    )
    assert read.status_code == 200, read.text
    assert (read.json()["file_url"], read.json()["featured_image_url"]) == ("", None)
    version = (
        await session.exec(select(FileVersion).where(FileVersion.file_id == copy["id"]))
    ).one()
    assert version.created_by == installed.seat.user.id


async def test_a_file_s_versions_from_upload_to_deletion(
    client: AsyncClient, session: AsyncSession, acting_user
) -> None:
    """Versions belong to uploaded files only. A writer uploads a new version
    of the same kind (no program), which the file then points at, with its own
    Upload row; a reader lists them newest first but uploads none, each
    downloads as its own bytes, and nobody outside the community finds one.
    Restoring an earlier version goes through the file's own update and keeps
    the later ones, in the file's history. Only the owner deletes a version,
    never the last: deleting an old one removes its bytes, and deleting the
    current one rolls the file back to the one before."""
    owner = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    writer = await acting_user(
        guild_role=CommunityRole.member,
        guild=owner.guild,
        initiative=owner.initiative,
        initiative_role="member",
    )
    editor = await acting_user(
        guild_role=CommunityRole.member,
        guild=owner.guild,
        initiative=owner.initiative,
        initiative_role="member",
    )
    reader = await acting_user(
        guild_role=CommunityRole.member,
        guild=owner.guild,
        initiative=owner.initiative,
        initiative_role="member",
    )
    outsider = await acting_user("member")

    create = await client.post(
        owner.g("/files"),
        headers=owner.headers,
        json={"name": "Native doc", "initiative_id": owner.initiative.id},
    )
    assert create.status_code == 201
    native = owner.g(f"/files/{create.json()['id']}/versions")
    for refused in (
        await client.post(
            native,
            headers=owner.headers,
            files={"file": ("v2.pdf", PDF_BYTES_V2, "application/pdf")},
        ),
        await client.get(native, headers=owner.headers),
        # Deleting one is refused before any version is looked up.
        await client.delete(f"{native}/9999", headers=owner.headers),
    ):
        assert refused.status_code == 400
        assert refused.json()["code"] == "FILE_NOT_AN_UPLOADED_FILE"

    doc = await _upload_initial_file_doc(client, owner, initiative=owner.initiative)
    await _share(session, doc, writer, ResourceAccessLevel.write)
    await _share(session, doc, editor, ResourceAccessLevel.write)
    await _share(session, doc, reader, ResourceAccessLevel.read)
    # Read before anything below expires the session's rows.
    editor_id = editor.user.id
    storage = get_guild_storage(owner.guild.id)
    file_url = owner.g(f"/files/{doc['id']}")
    versions_url = f"{file_url}/versions"
    history_url = owner.g(f"/history/file/{doc['id']}")

    async def versions(headers: dict[str, str]) -> list[dict]:
        resp = await client.get(versions_url, headers=headers)
        assert resp.status_code == 200, resp.text
        return resp.json()["items"]

    def upload(headers: dict[str, str], name: str, body: bytes, kind: str):
        return client.post(
            versions_url, headers=headers, files={"file": (name, body, kind)}
        )

    [v1] = await versions(owner.headers)
    v1_id = v1["id"]
    resp = await client.delete(f"{versions_url}/{v1_id}", headers=owner.headers)
    assert resp.status_code == 400
    assert resp.json()["code"] == "CANNOT_DELETE_LAST_VERSION"
    resp = await client.get(f"{versions_url}/99999/download", headers=owner.headers)
    assert resp.status_code == 404
    assert resp.json()["code"] == "VERSION_NOT_FOUND"
    resp = await client.get(
        f"{versions_url}/{v1_id}/download", headers=outsider.headers
    )
    assert resp.status_code == 404

    resp = await upload(reader.headers, "v2.pdf", PDF_BYTES_V2, "application/pdf")
    assert resp.status_code == 403
    resp = await upload(
        owner.headers, "notes.txt", b"plain text not a pdf", "text/plain"
    )
    assert resp.status_code == 400
    assert resp.json()["code"] == "FILE_VERSION_TYPE_MISMATCH"
    resp = await upload(
        owner.headers,
        "evil.exe",
        b"MZ\x90\x00\x03 not allowed",
        "application/x-msdownload",
    )
    assert resp.status_code == 400
    assert resp.json()["code"] == "FILE_TYPE_NOT_ALLOWED"

    resp = await upload(writer.headers, "v2.pdf", PDF_BYTES_V2, "application/pdf")
    assert resp.status_code == 201, resp.text
    v2 = resp.json()
    assert (v2["version_number"], v2["is_current"]) == (2, True)
    read = await client.get(file_url, headers=writer.headers)
    assert (read.json()["file_size"], read.json()["original_filename"]) == (
        len(PDF_BYTES_V2),
        "v2.pdf",
    )
    session.expire_all()
    refreshed = await session.get(File, doc["id"])
    assert refreshed.current_version_id == v2["id"]
    rows = (
        await session.exec(select(FileVersion).where(FileVersion.file_id == doc["id"]))
    ).all()
    assert {v.version_number for v in rows} == {1, 2}
    for v in rows:
        upload_row = (
            await session.exec(
                select(Upload).where(Upload.filename == v.file_url.split("/")[-1])
            )
        ).one_or_none()
        assert upload_row is not None

    listed = await versions(reader.headers)
    assert [(v["version_number"], v["is_current"]) for v in listed] == [
        (2, True),
        (1, False),
    ]
    for version_id, body in ((v1_id, PDF_BYTES), (v2["id"], PDF_BYTES_V2)):
        resp = await client.get(
            f"{versions_url}/{version_id}/download", headers=owner.headers
        )
        assert resp.status_code == 200 and resp.content == body

    shown = await client.patch(
        file_url, headers=editor.headers, json={"current_version_id": v1_id}
    )
    assert shown.status_code == 200, shown.text
    assert shown.json()["original_filename"] == "v1.pdf"
    assert [
        (v["version_number"], v["is_current"]) for v in await versions(owner.headers)
    ] == [(2, False), (1, True)]
    history = await client.get(history_url, headers=owner.headers)
    assert history.status_code == 200, history.text
    newest = history.json()["items"][0]
    assert newest["editors"] == [editor_id]
    assert newest["changes"]["current_version_id"] == [v2["id"], v1_id]
    elsewhere = await client.patch(
        file_url, headers=editor.headers, json={"current_version_id": v1_id + 10_000}
    )
    assert elsewhere.status_code == 404, elsewhere.text

    resp = await client.delete(f"{versions_url}/{v2['id']}", headers=writer.headers)
    assert resp.status_code == 403

    v2_row = (
        await session.exec(select(FileVersion).where(FileVersion.id == v2["id"]))
    ).one()
    v2_filename = v2_row.file_url.split("/")[-1]
    assert storage.exists(v2_filename)
    resp = await client.delete(f"{versions_url}/{v2['id']}", headers=owner.headers)
    assert resp.status_code == 204
    remaining = (
        await session.exec(select(FileVersion).where(FileVersion.file_id == doc["id"]))
    ).all()
    assert [v.version_number for v in remaining] == [1]
    assert (
        await session.exec(select(Upload).where(Upload.filename == v2_filename))
    ).one_or_none() is None
    assert not storage.exists(v2_filename)
    session.expire_all()
    refreshed = await session.get(File, doc["id"])
    assert refreshed.current_version.version_number == 1

    resp = await upload(owner.headers, "v3.pdf", PDF_BYTES_V3, "application/pdf")
    assert resp.status_code == 201, resp.text
    resp = await client.delete(
        f"{versions_url}/{resp.json()['id']}", headers=owner.headers
    )
    assert resp.status_code == 204
    session.expire_all()
    refreshed = await session.get(File, doc["id"])
    assert refreshed.current_version.version_number == 1
    assert refreshed.current_version.original_filename == "v1.pdf"
    assert [
        (v["version_number"], v["is_current"]) for v in await versions(owner.headers)
    ] == [(1, True)]


def _frame(size: tuple[int, int] = (320, 180)) -> bytes:
    import io

    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", size, (20, 20, 20)).save(out, format="PNG")
    return out.getvalue()


async def _put_frame(client, actor, doc, version_id, frame):
    return await client.put(
        actor.g(f"/files/{doc['id']}/versions/{version_id}/thumbnail"),
        headers=actor.headers,
        files={"file": ("frame.png", frame, "image/png")},
    )


async def test_an_upload_from_before_its_format_had_a_type_takes_a_version(
    client: AsyncClient, session: AsyncSession, acting_user
) -> None:
    """An email kept as an unrecognized file takes the email as its next
    version, and its type with it."""
    owner = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    message = b"Received: from a by b\r\nFrom: a@example.com\r\n\r\nHi\r\n"
    doc = await _upload_initial_file_doc(
        client,
        owner,
        initiative=owner.initiative,
        content=message,
        filename="hello.eml",
        content_type="message/rfc822",
    )
    assert doc["file_type"] == "eml"
    file = await session.get(File, doc["id"])
    assert file is not None
    file.file_type = FileType.other
    session.add(file)
    await session.commit()

    url = owner.g(f"/files/{doc['id']}")
    resp = await client.post(
        f"{url}/versions",
        headers=owner.headers,
        files={"file": ("hello.eml", message, "message/rfc822")},
    )
    assert resp.status_code == 201, resp.text
    read = await client.get(url, headers=owner.headers)
    assert read.json()["file_type"] == "eml"

    # It shows to whoever may read it, and a file of another type does not.
    preview = f"{url}/versions/{resp.json()['id']}/preview"
    shown = await client.get(preview, headers=owner.headers)
    assert shown.status_code == 200, shown.text
    assert shown.json()["sender"] == "a@example.com"
    assert "Hi" in shown.json()["html"]
    outsider = await acting_user(
        "member", guild_role=CommunityRole.member, guild=owner.guild
    )
    assert (await client.get(preview, headers=outsider.headers)).status_code == 404
    pdf = await _upload_initial_file_doc(client, owner, initiative=owner.initiative)
    [version] = (
        await client.get(owner.g(f"/files/{pdf['id']}/versions"), headers=owner.headers)
    ).json()["items"]
    refused = await client.get(
        owner.g(f"/files/{pdf['id']}/versions/{version['id']}/preview"),
        headers=owner.headers,
    )
    assert refused.json()["code"] == "FILE_INVALID_FILE"


async def test_a_video_takes_one_frame_from_a_writer_as_its_thumbnail(
    client: AsyncClient, session: AsyncSession, acting_user
) -> None:
    """Drawn again on the server, so even a small frame is stored as a WebP of
    its own; a second frame is refused, as is a frame that is no picture, one
    from a reader, and one for a file that is not a video."""
    owner = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    reader = await acting_user(
        guild_role=CommunityRole.member,
        guild=owner.guild,
        initiative=owner.initiative,
        initiative_role="member",
    )
    doc = await _upload_initial_file_doc(
        client,
        owner,
        initiative=owner.initiative,
        content=_MP4,
        filename="clip.mp4",
        content_type="video/mp4",
    )
    assert doc["kind"] == "video", doc
    version_id = (
        (
            await session.exec(
                select(FileVersion).where(FileVersion.file_id == doc["id"])
            )
        )
        .one()
        .id
    )
    await _share(session, doc, reader, ResourceAccessLevel.read)

    resp = await _put_frame(client, reader, doc, version_id, _frame())
    assert resp.status_code == 403

    resp = await _put_frame(client, owner, doc, version_id, b"<svg/>" * 10)
    assert resp.status_code == 400
    assert resp.json()["code"] == "FILE_INVALID_FILE"

    resp = await _put_frame(client, owner, doc, version_id, _frame())
    assert resp.status_code == 204, resp.text
    listed = await client.get(owner.g(f"/files/{doc['id']}"), headers=owner.headers)
    name = listed.json()["thumbnail_url"].rsplit("/", 1)[-1]
    assert name.startswith(attachments_service.THUMBNAIL_PREFIX)
    assert name.endswith(".webp")
    again = await _put_frame(client, owner, doc, version_id, _frame())
    assert again.status_code == 409
    assert again.json()["code"] == "FILE_THUMBNAIL_NOT_WANTED"

    pdf = await _upload_initial_file_doc(
        client, owner, initiative=owner.initiative, name="Notes"
    )
    pdf_version = (
        await session.exec(select(FileVersion).where(FileVersion.file_id == pdf["id"]))
    ).one()
    resp = await _put_frame(client, owner, pdf, pdf_version.id, _frame())
    assert resp.status_code == 409
    assert resp.json()["code"] == "FILE_THUMBNAIL_NOT_WANTED"
