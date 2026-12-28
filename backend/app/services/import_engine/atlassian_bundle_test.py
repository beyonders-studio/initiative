"""The one bundle a connected import writes."""

import zipfile
from collections import Counter

import pytest

from app.services.import_engine.atlassian_bundle import (
    BundleInitiative,
    BundlePost,
    BundleWriter,
    merge_people,
)
from app.services.import_engine.backup import read_manifest
from app.services.import_engine.jira_attachments import StoredImage
from app.services.import_engine.zip_bounds import open_zip


def test_somebody_in_both_products_is_asked_about_once():
    people = merge_people(
        [
            {"handle": "Robin Ade", "name": "Robin Ade", "comment_count": 3},
            {"handle": "Sam Bee", "name": "Sam Bee", "comment_count": 0},
        ],
        Counter({"robin ade": 2, "Kit Cole": 5}),
    )
    assert [p["handle"] for p in people] == ["Robin Ade", "Kit Cole", "Sam Bee"]
    # Jira's spelling, and its comment count, are the ones kept.
    assert people[0]["comment_count"] == 3


def _stored(key, content_type="image/png", size=4):
    return StoredImage(
        filename=f"{key}.bin",
        storage_key=key,
        content_type=content_type,
        size_bytes=size,
    )


def _finish(writer, images=(), **initiative):
    return writer.finish(
        initiatives=[
            BundleInitiative(name="Imported", target_initiative_id=9, **initiative)
        ],
        images=images,
        people=[],
        guild_id=1,
        guild_name="acme.atlassian.net",
        app_version="0.78.0-test",
        site_url="https://acme.atlassian.net",
    )


async def test_files_are_written_as_they_arrive_and_the_bundle_is_left_whole_or_not_at_all(
    tmp_path,
):
    picture, notes, unshown = (
        _stored("k1.png"),
        _stored("k2.txt", content_type="text/plain", size=5),
        _stored("k3.png"),
    )
    png, text = tmp_path / "door.png", tmp_path / "notes.txt"
    png.write_bytes(b"\x89PNG")
    text.write_bytes(b"notes")
    with BundleWriter() as writer:
        await writer.put_asset(picture, png)
        await writer.put_asset(notes, text)
        await writer.put_asset(unshown, png)
        # The same file twice is written once.
        await writer.put_asset(picture, png)
        path = _finish(writer, images=[picture], task_files=[notes])

        archive = open_zip(path)
        manifest = read_manifest(archive)
        assert [a.storage_key for a in manifest.assets] == ["k1.png", "k2.txt"]
        assert manifest.initiatives[0].target_initiative_id == 9
        assert archive.read("assets/k2.txt") == b"notes"
        # A picture is stored as it is; text is compressed.
        assert archive.getinfo("assets/k1.png").compress_type == zipfile.ZIP_STORED
        assert archive.getinfo("assets/k2.txt").compress_type == zipfile.ZIP_DEFLATED
        # Downloaded but named by nothing: in the zip, not in the manifest.
        assert "assets/k3.png" in archive.namelist()
        archive.close()
    assert not path.exists()

    # A listed file that never arrived is refused.
    with BundleWriter() as writer, pytest.raises(RuntimeError):
        _finish(writer, images=[_stored("missing.png")])

    # An unfinished bundle leaves no file behind.
    with BundleWriter() as writer:
        path = writer.path
        assert path.exists()
    assert not path.exists()


def test_each_initiative_carries_its_own_and_projects_are_numbered_first():
    """Projects come first, numbered across the bundle, so another entry can
    name one as ``project:<n>``; a new initiative carries its members, its
    own properties, a dashboard and posts written about in its activity."""
    import json

    def project(name):
        return {"project": {"name": name}}

    post = BundlePost(
        {"name": "Week 1"},
        author_handle="Robin Ade",
        created_at="2026-03-02T09:00:00+00:00",
        related_to=["project:2"],
    )
    with BundleWriter() as writer:
        path = writer.finish(
            initiatives=[
                BundleInitiative(
                    name="Chosen",
                    target_initiative_id=9,
                    projects=[("a", project("A"))],
                ),
                BundleInitiative(
                    name="Launch",
                    projects=[("b", project("B"))],
                    posts=[post],
                    dashboards=[{"name": "Goals"}],
                    members=["Robin Ade"],
                    property_definitions=[{"name": "Budget", "type": "number"}],
                ),
            ],
            people=[],
            guild_id=1,
            guild_name="app.asana.com",
            app_version="0.78.0-test",
            site_url="https://app.asana.com",
        )
        archive = open_zip(path)
        manifest = read_manifest(archive)
        chosen, launch = manifest.initiatives
        assert (chosen.target_initiative_id, launch.target_initiative_id) == (9, None)
        assert launch.name == "Launch"
        assert set(launch.tools) == {"project", "dashboard", "post"}
        by_type = {(e.initiative_id, e.type): e for e in manifest.entries}
        assert by_type[(1, "initiative-project")].entity_id == 1
        assert by_type[(2, "initiative-project")].entity_id == 2
        structure = json.loads(archive.read(by_type[(2, "initiative-structure")].path))
        assert structure["members"] == [{"handle": "Robin Ade", "role": "member"}]
        properties = json.loads(
            archive.read(by_type[(2, "initiative-properties")].path)
        )
        assert properties["properties"][0]["name"] == "Budget"
        activity = json.loads(archive.read(by_type[(2, "initiative-activity")].path))
        post_ref = f"entry:{by_type[(2, 'initiative-post')].path}"
        assert activity["items"][post_ref]["author_handle"] == "Robin Ade"
        assert activity["relationships"] == [
            {"source": post_ref, "type": "related_to", "target": "project:2"}
        ]
        archive.close()


def test_a_bundle_opens_past_the_upload_bounds(monkeypatch):
    """A backup, a Confluence export, or a bundle this app wrote from a fetch
    is held to the bundle bounds rather than another zip's."""
    import io

    from app.services.import_engine import limits as import_limits
    from app.services.import_engine.contract import ImportEngineError

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for index in range(3):
            archive.writestr(f"assets/{index}.txt", "x")
    payload = buffer.getvalue()
    monkeypatch.setattr(import_limits, "IMPORT_MAX_ZIP_MEMBERS", 2)

    with pytest.raises(ImportEngineError):
        open_zip(payload)
    assert len(open_zip(payload, bundle=True).infolist()) == 3

    monkeypatch.setattr(import_limits, "IMPORT_MAX_BUNDLE_MEMBERS", 2)
    with pytest.raises(ImportEngineError):
        open_zip(payload, bundle=True)
