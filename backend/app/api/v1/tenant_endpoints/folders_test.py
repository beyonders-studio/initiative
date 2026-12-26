"""Folders: shown to whoever can open a file in one, changed by the
initiative's file makers, and gone to the trash with what is in them."""

import json
from dataclasses import replace

from httpx2 import AsyncClient

from app.core.messages import CommonMessages, FileMessages, FolderMessages
from app.models.platform.guild import CommunityRole
from app.services.platform import app_settings as app_settings_service
from app.services.platform import rules
from app.testing import create_file, create_resource_grant, create_tag, get_auth_headers
from app.testing.factories import create_guest, grant_role_permission


async def _scene(session, acting_user):
    """The initiative's manager and a member, both making files."""
    owner = await acting_user(guild_role=CommunityRole.member, initiative=True)
    maker = await acting_user(
        guild_role=CommunityRole.member,
        guild=owner.guild,
        initiative=owner.initiative,
        initiative_role="member",
    )
    await grant_role_permission(session, owner.initiative, "create_files")
    return owner, maker


class _Files:
    """One person's requests."""

    def __init__(self, client: AsyncClient, session, actor):
        self.client, self.session, self.actor = client, session, actor

    async def send(self, method: str, path: str, **kwargs):
        return await self.client.request(
            method, self.actor.g(path), headers=self.actor.headers, **kwargs
        )

    async def folder(self, name: str, parent: int | None = None) -> int:
        made = await self.send(
            "POST",
            "/folders",
            json={
                "initiative_id": self.actor.initiative.id,
                "name": name,
                "parent_id": parent,
            },
        )
        assert made.status_code == 201, made.text
        return made.json()["id"]

    async def file(self, name: str, folder: int | None = None, *, shared=True) -> int:
        file = await create_file(
            self.session, self.actor.initiative, self.actor.user, name=name
        )
        if shared:
            await create_resource_grant(self.session, file, all_initiative_members=True)
        if folder is not None:
            assert (await self.move([file.id], folder)).status_code == 200
        assert file.id is not None
        return file.id

    async def move(self, files: list[int], folder: int | None):
        return await self.send(
            "PUT", "/folders/files", json={"file_ids": files, "folder_id": folder}
        )

    async def folders(self) -> dict[str, int | None]:
        """The folders shown: name -> the one it is in."""
        listed = await self.send(
            "GET", "/folders", params={"initiative_id": self.actor.initiative.id}
        )
        assert listed.status_code == 200, listed.text
        return {f["name"]: f["parent_id"] for f in listed.json()["items"]}

    async def files(self, **params) -> dict[str, int | None]:
        """The files listed: name -> the folder each is in."""
        listed = await self.send(
            "GET",
            "/files",
            params={"initiative_id": self.actor.initiative.id, **params},
        )
        assert listed.status_code == 200, listed.text
        return {f["name"]: f["folder_id"] for f in listed.json()["items"]}


async def test_a_folder_is_shown_by_what_its_reader_can_open_in_it(
    client: AsyncClient, session, acting_user
):
    owner, maker = await _scene(session, acting_user)
    mine, theirs = _Files(client, session, owner), _Files(client, session, maker)
    hr = await mine.folder("People")
    layoffs = await mine.folder("Layoffs", hr)
    inner = await mine.folder("Drafts", layoffs)
    empty = await mine.folder("Empty")
    await mine.file("List", inner, shared=False)

    assert await mine.folders() == {
        "People": None,
        "Layoffs": hr,
        "Drafts": layoffs,
        "Empty": None,
    }
    # An empty folder shows to everyone; one holding only what they can't open
    # does not, nor does the folder it is in.
    assert await theirs.folders() == {"Empty": None}
    # Every route answers as it would for a folder that is not there.
    theirs_file = await theirs.file("Mine")
    absent = [
        await theirs.send("PATCH", f"/folders/{layoffs}", json={"name": "Found"}),
        await theirs.send("PATCH", f"/folders/{empty}", json={"parent_id": layoffs}),
        await theirs.send("DELETE", f"/folders/{layoffs}"),
        await theirs.send("GET", "/files", params={"folder_id": layoffs}),
        await theirs.move([theirs_file], layoffs),
        await theirs.send(
            "POST",
            "/folders",
            json={
                "initiative_id": owner.initiative.id,
                "name": "In it",
                "parent_id": layoffs,
            },
        ),
        await theirs.send(
            "POST",
            "/files",
            json={
                "initiative_id": owner.initiative.id,
                "name": "In it",
                "folder_id": layoffs,
            },
        ),
    ]
    assert [(r.status_code, r.json()["code"]) for r in absent] == [
        (404, FolderMessages.NOT_FOUND)
    ] * len(absent)

    async def found(actor: _Files, query: str) -> tuple[int, list[str]]:
        response = await actor.send(
            "GET", "/search", params={"search": query, "types": "folder"}
        )
        assert response.status_code == 200, response.text
        body = response.json()
        return body["total_count"], [hit["title"] for hit in body["items"]]

    assert await found(mine, "Layoffs") == (1, ["Layoffs"])
    assert await found(theirs, "Layoffs") == (0, [])
    assert await found(theirs, "Empty") == (1, ["Empty"])
    # A name only a hidden folder has is free.
    await theirs.folder("People")

    # One file they can open shows the folder it is in and those above.
    opened = await mine.file("Notice", layoffs)
    assert {"Layoffs"} <= (await theirs.folders()).keys()
    assert "Drafts" not in await theirs.folders()
    # The file still there, but in the trash, does not make it an empty one.
    await mine.send("DELETE", f"/files/{opened}")
    assert "Layoffs" not in await theirs.folders()


async def test_a_role_that_makes_no_files_changes_no_folder(
    client: AsyncClient, session, acting_user
):
    owner = await acting_user(guild_role=CommunityRole.member, initiative=True)
    reader = await acting_user(
        guild_role=CommunityRole.member,
        guild=owner.guild,
        initiative=owner.initiative,
        initiative_role="member",
    )
    mine, theirs = _Files(client, session, owner), _Files(client, session, reader)
    folder = await mine.folder("Plans")
    assert await theirs.folders() == {"Plans": None}
    refused = [
        await theirs.send("PATCH", f"/folders/{folder}", json={"name": "Mine"}),
        await theirs.send("DELETE", f"/folders/{folder}"),
    ]
    assert [r.status_code for r in refused] == [403, 403]
    # Nor does a file maker move a file they may only read.
    await grant_role_permission(session, owner.initiative, "create_files")
    file = await mine.file("Read only")
    assert (await theirs.move([file], folder)).status_code == 403


async def test_a_name_is_free_in_another_folder_and_numbered_on_a_move(
    client: AsyncClient, session, acting_user
):
    owner, _ = await _scene(session, acting_user)
    mine = _Files(client, session, owner)
    a, b = await mine.folder("A"), await mine.folder("B")

    async def make(name: str, folder: int | None):
        return await mine.send(
            "POST",
            "/files",
            json={
                "initiative_id": owner.initiative.id,
                "name": name,
                "folder_id": folder,
            },
        )

    first, second, loose = [await make("Notes", f) for f in (a, b, None)]
    assert [r.status_code for r in (first, second, loose)] == [201] * 3
    assert first.json()["folder_id"] == a
    again = await make("notes", a)
    assert (again.status_code, again.json()["code"]) == (
        409,
        FileMessages.NAME_ALREADY_EXISTS,
    )
    ids = [r.json()["id"] for r in (second, loose)]
    assert (await mine.move(ids, a)).status_code == 200
    assert await mine.files(folder_id=a) == {
        "Notes": a,
        "Notes (1)": a,
        "Notes (2)": a,
    }

    # A name with no room for its number is cut short, each to its own.
    long = "n" * 255
    for _ in range(3):
        await mine.move([(await make(long, None)).json()["id"]], b)
    assert (await mine.files(folder_id=b)).keys() == {
        long,
        f"{long[:251]} (1)",
        f"{long[:251]} (2)",
    }

    # A copy stays in its source's folder.
    copied = await mine.send("POST", f"/files/{ids[0]}/duplicate", json={})
    assert copied.status_code == 201, copied.text
    assert copied.json()["folder_id"] == a

    # Folders the same: a typed name is refused, a moved one is numbered.
    inside = await mine.folder("b", a)
    typed = await mine.send("PATCH", f"/folders/{inside}", json={"name": "A"})
    assert typed.status_code == 200
    taken = await mine.send(
        "PATCH", f"/folders/{inside}", json={"name": "B", "parent_id": None}
    )
    assert (taken.status_code, taken.json()["code"]) == (
        409,
        FolderMessages.NAME_ALREADY_EXISTS,
    )
    moved = await mine.send("PATCH", f"/folders/{inside}", json={"parent_id": None})
    assert moved.json()["name"] == "A (1)"


async def test_a_folder_goes_neither_into_itself_nor_too_deep(
    client: AsyncClient, session, acting_user, monkeypatch
):
    monkeypatch.setattr("app.services.tenant.folders.MAX_DEPTH", 3)
    owner, _ = await _scene(session, acting_user)
    mine = _Files(client, session, owner)
    top = await mine.folder("Top")
    middle = await mine.folder("Middle", top)
    low = await mine.folder("Low", middle)
    other = await mine.folder("Other")

    async def into(folder: int, parent: int):
        moved = await mine.send(
            "PATCH", f"/folders/{folder}", json={"parent_id": parent}
        )
        return moved.status_code, moved.json().get("code")

    assert await into(top, top) == (422, FolderMessages.INSIDE_ITSELF)
    assert await into(top, low) == (422, FolderMessages.INSIDE_ITSELF)
    assert await into(other, low) == (422, FolderMessages.TOO_DEEP)
    assert await into(top, other) == (422, FolderMessages.TOO_DEEP)
    assert await into(other, middle) == (200, None)


async def test_deleting_a_folder_leaves_what_is_not_the_deleters_to_delete(
    client: AsyncClient, session, acting_user
):
    """The file they can't delete and the folder they are not shown move up,
    the rest goes as one line of the trash, and comes back as it was."""
    owner, maker = await _scene(session, acting_user)
    mine, theirs = _Files(client, session, owner), _Files(client, session, maker)
    parent = await theirs.folder("Parent")
    folder = await theirs.folder("Folder", parent)
    sub = await theirs.folder("Sub", folder)
    hidden = await mine.folder("Hidden", folder)
    secret = await mine.file("Secret", shared=False)
    await mine.move([secret], hidden)
    kept = await mine.file("Kept", sub)
    gone = await theirs.file("Gone", sub)

    deleted = await theirs.send("DELETE", f"/folders/{folder}")
    assert deleted.status_code == 204, deleted.text
    assert await theirs.folders() == {"Parent": None}
    assert await theirs.files() == {"Kept": parent}
    assert await mine.folders() == {"Parent": None, "Hidden": parent}
    assert await mine.files() == {"Kept": parent, "Secret": hidden}

    async def trash(actor: _Files) -> list[tuple[str, int]]:
        response = await client.get("/api/v1/me/trash", headers=actor.actor.headers)
        assert response.status_code == 200, response.text
        return [(i["entity_type"], i["entity_id"]) for i in response.json()["items"]]

    assert await trash(theirs) == [("folder", folder)]
    assert await trash(mine) == []

    restored = await theirs.send("POST", f"/trash/folder/{folder}/restore")
    assert restored.status_code == 200, restored.text
    assert await theirs.folders() == {"Parent": None, "Folder": parent, "Sub": folder}
    assert await theirs.files() == {"Kept": parent, "Gone": sub}
    assert gone and kept


async def test_what_comes_out_of_the_trash_alone_goes_to_a_folder_still_there(
    client: AsyncClient, session, acting_user
):
    owner, _ = await _scene(session, acting_user)
    mine = _Files(client, session, owner)
    top = await mine.folder("Top")
    middle = await mine.folder("Middle", top)
    low = await mine.folder("Low", middle)
    file = await mine.file("File", low)
    for path in (f"/files/{file}", f"/folders/{low}", f"/folders/{middle}"):
        assert (await mine.send("DELETE", path)).status_code == 204
    # Their names were taken since.
    await mine.file("File", top)
    await mine.folder("Low", top)
    for kind, row in (("file", file), ("folder", low)):
        restored = await mine.send("POST", f"/trash/{kind}/{row}/restore")
        assert restored.status_code == 200, restored.text
    assert await mine.files() == {"File": top, "File (1)": top}
    assert await mine.folders() == {"Top": None, "Low": top, "Low (1)": top}


async def test_purging_a_folder_takes_what_went_with_it_and_nothing_else(
    client: AsyncClient, session, acting_user
):
    admin = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    mine = _Files(client, session, admin)
    folder = await mine.folder("Folder")
    before = await mine.file("Before", folder)
    sub = await mine.folder("Sub", folder)
    await mine.file("In sub", sub)
    await mine.file("With it", folder)
    await mine.send("DELETE", f"/files/{before}")
    await mine.send("DELETE", f"/folders/{sub}")
    await mine.send("DELETE", f"/folders/{folder}")
    purged = await mine.send("DELETE", f"/trash/folder/{folder}/purge")
    assert purged.status_code == 204, purged.text
    left = await mine.send("GET", "/trash")
    assert {i["name"] for i in left.json()["items"]} == {"Before", "Sub"}
    await mine.send("POST", f"/trash/file/{before}/restore")
    await mine.send("POST", f"/trash/folder/{sub}/restore")
    assert await mine.files() == {"Before": None, "In sub": sub}
    assert await mine.folders() == {"Sub": None}


async def test_the_counts_beside_the_list_narrow_each_other(
    client: AsyncClient, session, acting_user
):
    owner, maker = await _scene(session, acting_user)
    mine, theirs = _Files(client, session, owner), _Files(client, session, maker)
    top = await mine.folder("Top")
    sub = await mine.folder("Sub", top)
    tagged, _, _, _ = [
        await mine.file("Tagged", sub),
        await mine.file("Plain", top),
        await mine.file("Loose"),
        await mine.file("Private", top, shared=False),
    ]
    tag = await create_tag(session, owner.guild, name="Tag")
    await mine.send("PUT", f"/tools/file/{tagged}/tags", json={"tag_ids": [tag.id]})

    assert (await theirs.files(folder_id=top)).keys() == {"Tagged", "Plain"}
    assert (await theirs.files(unfiled=True)).keys() == {"Loose"}

    async def counts(**filters) -> dict:
        response = await theirs.send(
            "GET",
            "/tools/file/counts",
            params={
                "initiative_id": owner.initiative.id,
                "include_tags": True,
                "include_folders": True,
                "filters": json.dumps(filters),
            },
        )
        assert response.status_code == 200, response.text
        return response.json()

    whole = await counts()
    assert whole["folder_counts"] == {str(top): 1, str(sub): 1}
    assert whole["unfiled_count"] == 1
    narrowed = await counts(tag_ids=[tag.id], folder_id=top)
    assert narrowed["folder_counts"] == {str(sub): 1}
    assert narrowed["unfiled_count"] == 0
    assert narrowed["tag_counts"] == {str(tag.id): 1}
    assert narrowed["untagged_count"] == 1


async def test_a_guest_given_one_file_sees_no_folder(
    client: AsyncClient, session, acting_user
):
    owner, _ = await _scene(session, acting_user)
    await app_settings_service.ensure_settings_row(session)
    await rules.put(session, "guests_enabled", True)
    await session.commit()
    given = await create_guest(session, owner.guild)
    guest = replace(owner, user=given, headers=get_auth_headers(given))
    mine, theirs = _Files(client, session, owner), _Files(client, session, guest)
    folder = await mine.folder("Folder")
    file = await create_file(session, owner.initiative, owner.user, name="Given")
    await create_resource_grant(session, file, user=guest.user)
    await mine.move([file.id], folder)
    assert await theirs.folders() == {}
    opened = await theirs.send("GET", f"/files/{file.id}")
    assert opened.status_code == 200, opened.text
    assert opened.json()["folder_id"] is None


async def test_an_archived_initiative_keeps_its_folders_as_they_are(
    client: AsyncClient, session, acting_user
):
    owner = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    mine = _Files(client, session, owner)
    folder = await mine.folder("Folder")
    archived = await mine.send("POST", f"/archive/initiative/{owner.initiative.id}")
    assert archived.status_code < 300, archived.text
    renamed = await mine.send("PATCH", f"/folders/{folder}", json={"name": "New"})
    assert (renamed.status_code, renamed.json()["code"]) == (
        409,
        CommonMessages.CONTENT_IS_FROZEN,
    )
