"""Tests for the attachment upload endpoint."""

import io
from datetime import UTC

from httpx2 import AsyncClient
from PIL import ExifTags, Image
from starlette.datastructures import UploadFile

from app.models.platform.guild import CommunityRole
from app.services.tenant.attachments import (
    MAX_IMAGE_BYTES,
    detect_document_image_type,
)
from app.testing import guild_administration

#: A real 1x1 PNG — the header reader walks IHDR, so a stub signature is not
#: enough to be identified as one.
TINY_PNG = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx"
    b"\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00"
    b"\x00\x00\x00IEND\xaeB`\x82"
)


async def test_an_upload_is_stored_as_what_its_bytes_are(
    client: AsyncClient, acting_user, monkeypatch
):
    """The stored name and type come from the bytes, not from what the client
    called the file — so the name a serve request reads back describes it.
    Bytes no detector recognizes are refused, an image past the limit is
    refused having read only one byte past it, as is one whose header names
    more pixels than a decoder takes, and a pasted picture is named as
    pasted."""
    from app.services.tenant.attachments import PASTED_IMAGE_PREFIX

    a = await acting_user(guild_role=CommunityRole.admin)
    requested: list[int] = []
    read = UploadFile.read

    async def recording_read(self: UploadFile, size: int = -1) -> bytes:
        requested.append(size)
        return await read(self, size)

    monkeypatch.setattr(UploadFile, "read", recording_read)

    async def upload(named: str, contents: bytes, declared: str):
        return await client.post(
            a.g("/attachments"),
            headers=a.headers,
            files={"file": (named, io.BytesIO(contents), declared)},
        )

    oversized = b"\x89PNG\r\n\x1a\n" + b"X" * (11 * 1024 * 1024)
    response = await upload("big.png", oversized, "image/png")
    assert response.status_code == 413
    assert response.json()["code"] == "ATTACHMENT_TOO_LARGE"
    assert requested == [MAX_IMAGE_BYTES + 1]

    # Its header says 10,000 by 10,000; nothing decodes it to find out.
    huge = TINY_PNG[:16] + (10_000).to_bytes(4, "big") * 2 + TINY_PNG[24:]
    response = await upload("huge.png", huge, "image/png")
    assert response.status_code == 413
    assert response.json()["code"] == "IMAGE_TOO_LARGE"

    program = b"MZ\x90\x00this is a program, not a picture"
    response = await upload("payload.png", program, "image/png")
    assert response.status_code == 400
    assert response.json()["code"] == "ATTACHMENT_INVALID_IMAGE"

    svg = b'<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"></svg>'
    for named, declared, contents, kind, extension in (
        ("disguised.png", "image/png", svg, "image/svg+xml", ".svg"),
        # A raster is identified before any markup is looked for.
        ("pixel.svg", "image/svg+xml", TINY_PNG, "image/png", ".png"),
    ):
        response = await upload(named, contents, declared)
        assert response.status_code == 201, (named, response.text)
        payload = response.json()
        assert payload["content_type"] == kind, named
        assert payload["url"].startswith(f"/uploads/{a.guild.id}/"), named
        assert payload["url"].endswith(extension), named

    url = await _paste(client, a)
    assert url.startswith(f"/uploads/{a.guild.id}/{PASTED_IMAGE_PREFIX}")


def test_an_svg_is_known_by_its_root_element():
    """Whatever an SVG carries ahead of its root element, the root is what
    decides; naming the element somewhere in the file is not being it."""
    svgs = [
        b'<svg xmlns="http://www.w3.org/2000/svg"></svg>',
        b"<svg/>",
        b'\xef\xbb\xbf<svg xmlns="x"></svg>',
        b'<?xml version="1.0"?>\n<svg xmlns="x"/>',
        b"<!-- drawn by a program -->\n<svg xmlns='x'/>",
        (
            b'<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" '
            b'"http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">\n<svg xmlns="x"/>'
        ),
        b'<?xml version="1.0"?><!-- one --><!-- two --><svg/>',
    ]
    not_svgs = [
        b"<!-- <svg -->not an image",
        b"<svgfoo></svgfoo>",
        b"<html><svg/></html>",
        b"<!-- a comment that never closes <svg/>",
        b"plain text mentioning <svg",
        b"",
    ]

    wrong = [c for c in svgs if detect_document_image_type(c) != "image/svg+xml"]
    wrong += [c for c in not_svgs if detect_document_image_type(c) is not None]
    assert not wrong, wrong


# ---------------------------------------------------------------------------
# Pictures pasted into a task's description or a comment
# ---------------------------------------------------------------------------


async def _paste(client: AsyncClient, a, picture: bytes = TINY_PNG) -> str:
    response = await client.post(
        a.g("/attachments/pasted"),
        headers=a.headers,
        files={"file": ("pasted.png", io.BytesIO(picture), "image/png")},
    )
    assert response.status_code == 201, response.text
    return response.json()["url"]


async def _stored(session, guild_id: int, url: str) -> bool:
    """Whether the upload's row and its bytes are both still there."""
    from pathlib import Path

    from sqlmodel import select

    from app.models.tenant.upload import Upload
    from app.services.storage import get_guild_storage
    from app.testing.schema_harness import route_session_to_guild

    name = Path(url).name
    await route_session_to_guild(session, guild_id)
    row = (await session.exec(select(Upload).where(Upload.filename == name))).first()
    return row is not None and get_guild_storage(guild_id).exists(name)


async def _set_description(client: AsyncClient, a, task_id: int, text: str) -> None:
    response = await client.patch(
        a.g(f"/tasks/{task_id}"), headers=a.headers, json={"description": text}
    )
    assert response.status_code == 200, response.text


async def _discard(client: AsyncClient, a, url: str) -> None:
    from pathlib import Path

    response = await client.delete(
        a.g(f"/attachments/pasted/{Path(url).name}"), headers=a.headers
    )
    assert response.status_code == 204, response.text


async def test_a_pasted_picture_goes_once_no_description_or_comment_shows_it(
    client: AsyncClient, session, acting_user
):
    """Taking a picture out of a description or a comment deletes it, unless
    another task — in an initiative the editor is not in too — a task type or a
    comment still shows it. A picture pasted from a file keeps its own name, so it is
    never a description's to delete. Of what a page discards, only an unsaved
    picture its uploader pasted goes."""
    from app.testing import create_comment, create_task

    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    other = await acting_user(
        guild_role=CommunityRole.member, guild=a.guild, initiative=True, project=True
    )
    guild_id = a.guild.id

    shared = await _paste(client, a)
    task = await create_task(session, a.project, description=f"![shot]({shared})")
    await create_task(session, other.project, description=f"copy ![shot]({shared})")
    await session.commit()
    await _set_description(client, a, task.id, "Never mind")
    assert await _stored(session, guild_id, shared)

    # A task type made from the task starts new ones with it.
    in_type = await _paste(client, a)
    body = f"![shot]({in_type})"
    task = await create_task(session, a.project, description=body)
    await session.commit()
    response = await client.post(
        a.g(f"/projects/{a.project.id}/task-types"),
        headers=a.headers,
        json={"name": "Report", "starting_values": {"description": body}},
    )
    assert response.status_code == 201, response.text
    await _set_description(client, a, task.id, "Never mind")
    assert await _stored(session, guild_id, in_type)
    response = await client.patch(
        a.g(f"/projects/{a.project.id}/task-types/{response.json()['id']}"),
        headers=a.headers,
        json={"starting_values": None},
    )
    assert response.status_code == 200, response.text
    assert not await _stored(session, guild_id, in_type)

    # A comment showing it keeps it, until the comment lets go of it too.
    in_comment = await _paste(client, a)
    task = await create_task(session, a.project, description=f"![shot]({in_comment})")
    comment = await create_comment(
        session, a.user, task=task, content=f"again ![shot]({in_comment})"
    )
    await session.commit()
    await _set_description(client, a, task.id, "Never mind")
    assert await _stored(session, guild_id, in_comment)
    response = await client.patch(
        a.g(f"/comments/{comment.id}"),
        headers=a.headers,
        json={"content": "Never mind"},
    )
    assert response.status_code == 200, response.text
    assert not await _stored(session, guild_id, in_comment)

    response = await client.post(
        a.g("/attachments"),
        headers=a.headers,
        files={"file": ("doc.png", io.BytesIO(TINY_PNG), "image/png")},
    )
    doc_url = response.json()["url"]
    task = await create_task(session, a.project, description=f"![doc]({doc_url})")
    await session.commit()
    await _set_description(client, a, task.id, "Never mind")
    assert await _stored(session, guild_id, doc_url)

    # The page asks about everything it pasted; the ones a description kept
    # stay, as do a file's own picture and somebody else's.
    unsaved = await _paste(client, a)
    saved = await _paste(client, a)
    await create_task(session, a.project, description=f"![shot]({saved})")
    await session.commit()
    await _discard(client, other, unsaved)
    await _discard(client, a, saved)
    await _discard(client, a, doc_url)
    assert await _stored(session, guild_id, unsaved)
    assert await _stored(session, guild_id, saved)
    assert await _stored(session, guild_id, doc_url)
    await _discard(client, a, unsaved)
    assert not await _stored(session, guild_id, unsaved)

    task = await create_task(session, a.project)
    await session.commit()
    url = await _paste(client, a)
    await _set_description(client, a, task.id, f"Look: ![shot]({url})")
    assert await _stored(session, guild_id, url)
    session.expunge_all()
    await _set_description(client, a, task.id, "Never mind")
    assert not await _stored(session, guild_id, url)


def _turned_photo() -> bytes:
    """A wide JPEG whose camera recorded that it is to be turned upright,
    rather than turning it."""
    exif = Image.Exif()
    exif[ExifTags.Base.Orientation] = 6
    out = io.BytesIO()
    Image.new("RGB", (3000, 1000), (200, 40, 40)).save(out, format="JPEG", exif=exif)
    return out.getvalue()


async def test_a_photo_is_kept_as_sent_beside_its_upright_and_display_copies(
    client: AsyncClient, session, acting_user
):
    """A photo taken turned is stored byte for byte as sent, beside an
    upright copy and a display-size one, which ``?size=display`` serves; a
    small picture has none and serves itself. Whoever reads a picture reads
    its copies, a copy of it for another initiative takes copies of them,
    and discarding it deletes them."""
    from pathlib import Path

    from app.services.storage import get_guild_storage
    from app.services.tenant.attachments import picture_copies
    from app.testing import create_initiative, create_project, create_task

    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    peer = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    sent = _turned_photo()
    url = await _paste(client, a, sent)

    name = Path(url).name
    upright, display = picture_copies(name)
    kept = {u.filename: u.content_type for u in await _uploads(session, a.guild.id)}
    assert kept == {name: "image/jpeg", upright: "image/jpeg", display: "image/webp"}
    storage = get_guild_storage(a.guild.id)
    assert storage.resolve_readable(name).read_bytes() == sent
    with Image.open(storage.resolve_readable(upright)) as turned:
        assert turned.size == (1000, 3000)
    assert (await client.get(url, headers=a.headers)).content == sent
    shown = await client.get(f"{url}?size=display", headers=a.headers)
    assert shown.headers["content-type"] == "image/webp"
    assert shown.content == storage.resolve_readable(display).read_bytes()
    small = await _paste(client, a)
    served = await client.get(f"{small}?size=display", headers=a.headers)
    assert served.content == TINY_PNG

    assert await _status(client, peer, f"{url}?size=display") == 404
    task = await create_task(session, a.project)
    elsewhere = await create_initiative(session, a.guild, a.user)
    there = await create_task(session, await create_project(session, elsewhere, a.user))
    await session.commit()
    await _set_description(client, a, task.id, f"![shot]({url})")
    shown = await client.get(f"{url}?size=display", headers=peer.headers)
    assert shown.headers["content-type"] == "image/webp"

    await _set_description(client, a, there.id, f"![shot]({url})")
    response = await client.get(a.g(f"/tasks/{there.id}"), headers=a.headers)
    copy = Path(response.json()["description"].removeprefix("![shot](")[:-1]).name
    kept = {u.filename: u.initiative_id for u in await _uploads(session, a.guild.id)}
    assert {n: kept.get(n) for n in (copy, *picture_copies(copy))} == dict.fromkeys(
        (copy, *picture_copies(copy)), elsewhere.id
    )

    unsaved = await _paste(client, a, sent)
    await _discard(client, a, unsaved)
    gone = (Path(unsaved).name, *picture_copies(Path(unsaved).name))
    assert not [n for n in gone if await _stored(session, a.guild.id, n)]


def _lexical(*urls: str) -> dict:
    """A file body showing these pictures."""
    return {"root": {"children": [{"type": "image", "src": url} for url in urls]}}


async def test_a_picture_goes_with_the_last_task_or_file_that_shows_it(
    client: AsyncClient, session, acting_user
):
    """Purging a task deletes its description's and its comments' pictures, and
    purging a project its task types';
    in the trash it still pins them, as it may come back. Editing a file lets
    go of a picture it stopped showing, but only once nothing else shows it,
    and only a file this community stores — a body naming another community's
    file leaves that file alone. A duplicate shows its own copy, stored at the
    same size, so it is not what keeps the original."""
    from pathlib import Path

    from sqlmodel import select

    from app.models.tenant.upload import Upload
    from app.services.tenant.soft_delete import hard_purge_entity, soft_delete_entity
    from app.testing import create_comment, create_file, create_project, create_task
    from app.testing.schema_harness import route_session_to_guild

    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    b = await acting_user(guild_role=CommunityRole.admin, initiative=True)

    in_description = await _paste(client, a)
    in_comment = await _paste(client, a)
    task = await create_task(
        session, a.project, description=f"![shot]({in_description})"
    )
    await create_comment(session, a.user, task=task, content=f"![shot]({in_comment})")
    await session.commit()

    await route_session_to_guild(session, a.guild.id)
    await soft_delete_entity(
        session, task, deleted_by_user_id=a.user.id, retention_days=30
    )
    await session.commit()
    assert await _stored(session, a.guild.id, in_description)
    assert await _stored(session, a.guild.id, in_comment)

    await hard_purge_entity(session, task)
    await session.commit()
    assert not await _stored(session, a.guild.id, in_description)
    assert not await _stored(session, a.guild.id, in_comment)

    # A project takes the pictures its task types start tasks with.
    in_type = await _paste(client, a)
    doomed = await create_project(session, a.initiative, a.user)
    body = f"![shot]({in_type})"
    await create_task(session, doomed, description=body)
    await session.commit()
    response = await client.post(
        a.g(f"/projects/{doomed.id}/task-types"),
        headers=a.headers,
        json={"name": "Report", "starting_values": {"description": body}},
    )
    assert response.status_code == 201, response.text
    await route_session_to_guild(session, a.guild.id)
    await hard_purge_entity(session, doomed)
    await session.commit()
    assert not await _stored(session, a.guild.id, in_type)

    url = await _paste(client, a)
    elsewhere = await _paste(client, b)
    first = await create_file(session, a.initiative, a.user, content=_lexical(url))
    second = await create_file(
        session, a.initiative, a.user, content=_lexical(url, elsewhere)
    )
    await session.commit()

    duplicate = await client.post(
        a.g(f"/files/{first.id}/duplicate"), headers=a.headers, json={"name": "C"}
    )
    assert duplicate.status_code == 201, duplicate.text
    copy = duplicate.json()["content"]["root"]["children"][0]["src"]
    assert copy != url and await _stored(session, a.guild.id, copy)
    sizes = await session.exec(
        select(Upload.size_bytes).where(
            Upload.filename.in_([Path(url).name, Path(copy).name])
        )
    )
    assert set(sizes.all()) == {len(TINY_PNG)}

    async def clear(file_id: int) -> None:
        response = await client.patch(
            a.g(f"/files/{file_id}"),
            headers=a.headers,
            json={"content": _lexical()},
        )
        assert response.status_code == 200, response.text

    await clear(first.id)
    assert await _stored(session, a.guild.id, url), "the second one still shows it"

    await clear(second.id)
    assert not await _stored(session, a.guild.id, url)
    assert await _stored(session, b.guild.id, elsewhere)


async def test_the_sweep_takes_pictures_nobody_saved_once_their_grace_is_over(
    client: AsyncClient, session, acting_user
):
    """A tab closed rather than left never discards what it pasted. A saved
    one is claimed for the initiative that shows it and not looked at again;
    one two initiatives show stays with the oldest showing row's initiative,
    and the other gets a copy of its own that its row shows."""
    from datetime import datetime, timedelta

    from sqlmodel import select

    from app.models.tenant.task import Task
    from app.models.tenant.upload import Upload
    from app.services.tenant.attachments import (
        UNCLAIMED_PASTED_IMAGE_GRACE,
        release_unclaimed_pasted_images,
    )
    from app.testing import create_initiative, create_project, create_task
    from app.testing.schema_harness import route_session_to_guild

    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    elsewhere = await create_initiative(session, a.guild, a.user)
    other = await create_project(session, elsewhere, a.user)
    unsaved = await _paste(client, a)
    saved = await _paste(client, a)
    shared = await _paste(client, a)
    task = await create_task(session, a.project, description=f"![shot]({saved})")
    await create_task(session, a.project, description=f"![shot]({shared})")
    later_task = await create_task(session, other, description=f"![shot]({shared})")
    await session.commit()

    await route_session_to_guild(session, a.guild.id)
    now = datetime.now(UTC)
    # Within the grace period, all stay: the draft may still be saved.
    assert await release_unclaimed_pasted_images(session, now=now) == set()

    later = now + UNCLAIMED_PASTED_IMAGE_GRACE + timedelta(minutes=1)
    released = await release_unclaimed_pasted_images(session, now=later)

    assert released == {unsaved.rsplit("/", 1)[1]}
    saved_name = saved.rsplit("/", 1)[1]
    shared_name = shared.rsplit("/", 1)[1]
    kept = {
        u.filename: (u.initiative_id, u.claimed_at is not None)
        for u in await session.exec(
            select(Upload).execution_options(populate_existing=True)
        )
    }
    [copy] = set(kept) - {saved_name, shared_name}
    assert {name: initiative for name, (initiative, _) in kept.items()} == {
        saved_name: a.initiative.id,
        shared_name: a.initiative.id,
        copy: elsewhere.id,
    }
    assert kept[saved_name][1], "claimed"
    description = (
        await session.exec(
            select(Task.description)
            .where(Task.id == later_task.id)
            .execution_options(populate_existing=True)
        )
    ).one()
    assert description == f"![shot](/uploads/{a.guild.id}/{copy})"
    assert await _stored(session, a.guild.id, f"/uploads/{a.guild.id}/{copy}")

    # Once claimed, the sweep leaves it alone even when nothing shows it.
    task.description = "No picture"
    session.add(task)
    await session.commit()
    assert await release_unclaimed_pasted_images(session, now=later) == set()
    assert await _stored(session, a.guild.id, saved)


async def _status(client: AsyncClient, a, url: str) -> int:
    return (await client.get(url, headers=a.headers)).status_code


async def _uploads(session, guild_id: int) -> list:
    from sqlmodel import select

    from app.models.tenant.upload import Upload
    from app.testing.schema_harness import route_session_to_guild

    await route_session_to_guild(session, guild_id)
    rows = await session.exec(select(Upload).execution_options(populate_existing=True))
    return list(rows.all())


async def test_a_saved_picture_is_one_file_only_its_initiative_reads(
    client: AsyncClient, session, acting_user
):
    """Until it is saved a picture is its uploader's; once a task shows it,
    the task's initiative reads it and the rest of the guild does not. A file
    of that initiative showing it too shares the one stored file, and a member
    who cannot read it saving it elsewhere leaves it as written."""
    from app.testing import create_file, create_task

    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    peer = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    outsider = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    c = await acting_user(
        guild_role=CommunityRole.member, guild=a.guild, initiative=True, project=True
    )
    url = await _paste(client, a)
    task = await create_task(session, a.project)
    file = await create_file(session, a.initiative, a.user)
    theirs = await create_task(session, c.project)
    await session.commit()

    assert await _status(client, a, url) == 200
    assert await _status(client, peer, url) == 404

    await _set_description(client, a, task.id, f"![shot]({url})")

    assert await _status(client, peer, url) == 200
    assert await _status(client, outsider, url) == 404

    response = await client.patch(
        a.g(f"/files/{file.id}"),
        headers=a.headers,
        json={"content": _lexical(url)},
    )
    assert response.status_code == 200, response.text
    assert response.json()["content"]["root"]["children"][0]["src"] == url
    [upload] = await _uploads(session, a.guild.id)
    assert upload.initiative_id == a.initiative.id

    await _set_description(client, c, theirs.id, f"![shot]({url})")

    response = await client.get(c.g(f"/tasks/{theirs.id}"), headers=c.headers)
    assert response.json()["description"] == f"![shot]({url})"
    assert len(await _uploads(session, a.guild.id)) == 1
    assert await _status(client, c, url) == 404


async def test_a_files_versions_are_its_own_where_a_page_shows_them(
    client: AsyncClient, session, acting_user
):
    """The stored file of each version an uploaded file is given, a
    duplicate's included, is kept for that file and read by its readers
    alone. A page of the same initiative showing one shows it as it is, no
    copy made: read by the file's readers alone."""
    from pathlib import Path

    from app.models.tenant.file import File
    from app.testing import create_file, strip_non_owner_grants
    from app.testing.schema_harness import route_session_to_guild

    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    peer = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )

    async def upload(path: str, **data: str) -> dict:
        response = await client.post(
            a.g(path),
            headers=a.headers,
            data=data,
            files={"file": ("dawn.png", io.BytesIO(TINY_PNG), "image/png")},
        )
        assert response.status_code == 201, response.text
        return response.json()

    first = await upload(
        "/files/upload", name="Dawn", initiative_id=str(a.initiative.id)
    )
    await route_session_to_guild(session, a.guild.id)
    file = await session.get(File, first["id"])
    assert await _status(client, peer, first["file_url"]) == 200
    await strip_non_owner_grants(session, file, a.user.id)
    await session.commit()
    await upload(f"/files/{file.id}/versions")
    latest = (await client.get(a.g(f"/files/{file.id}"), headers=a.headers)).json()
    duplicate = await client.post(a.g(f"/files/{file.id}/duplicate"), headers=a.headers)
    assert duplicate.status_code == 201, duplicate.text

    kept = {u.filename: u.file_id for u in await _uploads(session, a.guild.id)}
    assert [
        kept[Path(f["file_url"]).name] for f in (first, latest, duplicate.json())
    ] == [file.id, file.id, duplicate.json()["id"]]
    assert await _status(client, peer, first["file_url"]) == 404
    assert await _status(client, peer, latest["file_url"]) == 404

    page = await create_file(session, a.initiative, a.user)
    await session.commit()
    response = await client.patch(
        a.g(f"/files/{page.id}"),
        headers=a.headers,
        json={"content": _lexical(latest["file_url"])},
    )

    assert response.status_code == 200, response.text
    assert (
        response.json()["content"]["root"]["children"][0]["src"] == latest["file_url"]
    )
    assert len(await _uploads(session, a.guild.id)) == len(kept)
    assert await _status(client, a, latest["file_url"]) == 200
    assert await _status(client, peer, latest["file_url"]) == 404


async def test_a_picture_shown_in_another_initiative_is_copied_there(
    client: AsyncClient, session, acting_user
):
    """Saving a picture kept for another initiative makes one copy for this
    one, which its members read, and leaves the original where it was. A task
    moved to another initiative takes one copy for itself and its
    conversation. In a file, the copy's address is written into the stored
    Yjs state as well as its content, so a live session merges it in rather
    than writing the original's back."""
    from sqlalchemy.orm import undefer
    from sqlmodel import select

    from app.models.tenant.file import File
    from app.services.tenant.body_states import LEXICAL
    from app.testing import (
        create_comment,
        create_file,
        create_initiative,
        create_project,
        create_task,
        lexical_body,
    )

    a = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    stay = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    elsewhere = await create_initiative(session, a.guild, a.user)
    project = await create_project(session, elsewhere, a.user)
    there = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=elsewhere,
        initiative_role="member",
    )
    url = await _paste(client, a)
    first = await create_task(session, a.project)
    second = await create_task(session, project)
    await session.commit()
    await _set_description(client, a, first.id, f"![shot]({url})")

    await _set_description(client, a, second.id, f"![shot]({url}) and ![again]({url})")

    response = await client.get(a.g(f"/tasks/{second.id}"), headers=a.headers)
    copy = response.json()["description"].split("(")[1].split(")")[0]
    assert copy != url
    assert response.json()["description"] == f"![shot]({copy}) and ![again]({copy})"
    kept = {u.filename: u.initiative_id for u in await _uploads(session, a.guild.id)}
    assert kept == {
        url.rsplit("/", 1)[1]: a.initiative.id,
        copy.rsplit("/", 1)[1]: elsewhere.id,
    }
    assert await _status(client, there, copy) == 200
    assert await _status(client, there, url) == 404

    moving = await _paste(client, a)
    task = await create_task(session, a.project)
    await session.commit()
    await _set_description(client, a, task.id, f"![shot]({moving})")
    comment = await create_comment(
        session, a.user, task=task, content=f"See ![shot]({moving})"
    )
    await session.commit()

    response = await client.post(
        a.g(f"/tasks/{task.id}/move"),
        headers=a.headers,
        json={"target_project_id": project.id},
    )

    assert response.status_code == 200, response.text
    moved = response.json()["description"].removeprefix("![shot](").removesuffix(")")
    assert moved != moving
    await session.refresh(comment)
    assert comment.content == f"See ![shot]({moved})"
    assert await _status(client, there, moved) == 200
    assert await _status(client, there, moving) == 404
    assert await _status(client, stay, moving) == 200

    live = await _paste(client, a)
    body = lexical_body("A picture")
    body["root"]["children"][0]["children"].append(
        {"type": "image", "src": live, "altText": "shot", "version": 1}
    )
    here = await create_file(session, a.initiative, a.user)
    doc = await create_file(
        session,
        elsewhere,
        a.user,
        content=lexical_body("Nothing yet"),
        yjs_state=await LEXICAL.bootstrap(lexical_body("Nothing yet")),
    )
    await session.commit()
    kept_here = await client.patch(
        a.g(f"/files/{here.id}"), headers=a.headers, json={"content": body}
    )
    assert kept_here.status_code == 200, kept_here.text

    response = await client.patch(
        a.g(f"/files/{doc.id}"), headers=a.headers, json={"content": body}
    )

    assert response.status_code == 200, response.text
    saved = (
        await session.exec(
            select(File)
            .where(File.id == doc.id)
            .options(undefer(File.content), undefer(File.yjs_state))
            .execution_options(populate_existing=True)
        )
    ).one()
    [image] = [
        node
        for node in saved.content["root"]["children"][0]["children"]
        if node["type"] == "image"
    ]
    assert image["src"] != live
    rendered = await LEXICAL.render(saved.yjs_state or b"")
    assert rendered is not None
    assert image["src"] in str(rendered) and live not in str(rendered)


async def test_a_plugin_copies_only_a_picture_it_reads_through_content(
    client: AsyncClient, session, acting_user, role_session
):
    """An install placed in two initiatives copies a picture into the second
    only when content it may read shows it: a file does here, and a task,
    under a scope it was not granted, does not."""
    from sqlmodel import select

    from app.models.tenant.file import File
    from app.models.tenant.plugin_placement import PluginPlacement
    from app.testing import (
        create_file,
        create_project,
        create_resource_grant,
        create_task,
        guild_url,
        route_session_to_guild,
    )
    from app.testing.plugin_clients import install_headers, install_plugin

    scopes = ["files:read", "files:write"]
    installed = await install_plugin(session, acting_user, role_session, granted=scopes)
    seat = installed.seat
    in_task, in_file = await _paste(client, seat), await _paste(client, seat)
    task = await create_task(
        session, await create_project(session, installed.placed, seat.user)
    )
    file = await create_file(session, installed.placed, seat.user)
    await create_resource_grant(session, file, all_initiative_members=True)
    await route_session_to_guild(session, installed.guild.id)
    session.add(
        PluginPlacement(
            install_id=installed.plugin.id, initiative_id=installed.unplaced.id
        )
    )
    await session.commit()
    await _set_description(client, seat, task.id, f"![shot]({in_task})")
    saved = await client.patch(
        seat.g(f"/files/{file.id}"),
        headers=seat.headers,
        json={"content": _lexical(in_file)},
    )
    assert saved.status_code == 200, saved.text

    response = await client.post(
        guild_url(installed.guild.id, "/files"),
        headers=install_headers(installed, scopes),
        json={
            "name": "Elsewhere",
            "initiative_id": installed.unplaced.id,
            "content": _lexical(in_task, in_file),
        },
    )

    assert response.status_code == 201, response.text
    # An install reads no stored file's path back, so the saved body is read
    # where it is kept.
    saved_body = (
        await session.exec(
            select(File.content)
            .where(File.id == response.json()["id"])
            .execution_options(populate_existing=True)
        )
    ).one()
    shown = [c["src"] for c in saved_body["root"]["children"]]
    assert shown[0] == in_task
    assert shown[1] != in_file


async def test_a_plugin_moving_a_task_carries_its_picture(
    client: AsyncClient, session, acting_user, role_session
):
    """A task an install moves into another initiative it is placed in takes a
    copy of the picture only it shows: the content came with the task."""
    from app.models.tenant.plugin_placement import PluginPlacement
    from app.models.tenant.resource_grant import ResourceAccessLevel
    from app.testing import (
        create_project,
        create_resource_grant,
        create_task,
        guild_url,
        route_session_to_guild,
    )
    from app.testing.plugin_clients import install_headers, install_plugin

    scopes = ["projects:read", "projects:write"]
    installed = await install_plugin(session, acting_user, role_session, granted=scopes)
    seat = installed.seat
    here = await create_project(session, installed.placed, seat.user)
    there = await create_project(session, installed.unplaced, seat.user)
    for project in (here, there):
        await create_resource_grant(
            session,
            project,
            all_initiative_members=True,
            level=ResourceAccessLevel.write,
        )
    task = await create_task(session, here)
    await route_session_to_guild(session, installed.guild.id)
    session.add(
        PluginPlacement(
            install_id=installed.plugin.id, initiative_id=installed.unplaced.id
        )
    )
    await session.commit()
    url = await _paste(client, seat)
    await _set_description(client, seat, task.id, f"![shot]({url})")

    moved = await client.post(
        guild_url(installed.guild.id, f"/tasks/{task.id}/move"),
        headers=install_headers(installed, scopes),
        json={"target_project_id": there.id},
    )

    assert moved.status_code == 200, moved.text
    assert url not in moved.json()["description"]


async def test_the_quota_counts_files_the_uploader_cannot_read(
    client: AsyncClient, session, acting_user, tmp_path, monkeypatch
):
    """Checked once the picture is written, so a refusal takes it back."""
    from app.core.config import settings
    from app.testing import create_upload

    monkeypatch.setattr(settings, "UPLOADS_DIR", str(tmp_path))
    a = await acting_user(guild_role=CommunityRole.member)
    other = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    await create_upload(session, a.guild, other.user, size_bytes=1000)
    await guild_administration(
        session, a.guild, max_storage_bytes=1000 + len(TINY_PNG) - 1
    )

    response = await client.post(
        a.g("/attachments/pasted"),
        headers=a.headers,
        files={"file": ("pasted.png", io.BytesIO(TINY_PNG), "image/png")},
    )

    assert response.status_code == 507
    assert response.json()["code"] == "ATTACHMENT_STORAGE_QUOTA_EXCEEDED"
    assert [path for path in tmp_path.rglob("*") if path.is_file()] == []
