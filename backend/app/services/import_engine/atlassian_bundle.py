"""The one zip an Atlassian fetch writes, whichever products it read.

Jira projects become project envelopes, their sprints calendar envelopes,
their images assets; Confluence spaces become wiki envelopes. All of it goes
into one backup-shaped bundle naming the one initiative the person picked, so
the apply is a single restore — and a link between an issue and a page read in
the same fetch has both of its ends in the same job to be joined.

The zip is written to a temporary file as the fetch goes: each attachment is
added the moment it has downloaded, and the envelopes and manifest once every
product has been read. Only the envelopes are held in memory, because the
passes that join issues, sprints and pages need all of them at once.
"""

from __future__ import annotations

import asyncio
import json
import tempfile
import zipfile
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Self

from app.core.tools import Tool, tool_envelope_type
from app.services.import_engine.backup_extras import ACTIVITY_TYPE
from app.services.import_engine.common import handle_key
from app.services.import_engine.confluence_attachments import PageFile
from app.services.import_engine.jira_attachments import StoredImage

_MANIFEST_NAME = "manifest.json"

#: Types that are already compressed, stored as they are rather than deflated
#: again for nothing.
_COMPRESSED_TYPES = frozenset(
    {
        "application/pdf",
        "application/zip",
        "application/gzip",
        "application/x-7z-compressed",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    }
)


def _compression(content_type: str) -> int:
    kind = content_type.split(";", 1)[0].strip().lower()
    if kind in _COMPRESSED_TYPES or kind.startswith(("image/", "video/", "audio/")):
        return zipfile.ZIP_STORED
    return zipfile.ZIP_DEFLATED


def _safe(name: str, fallback: str) -> str:
    return "".join(c for c in name if c.isalnum() or c in "-_") or fallback


def merge_people(
    jira: list[dict[str, Any]], confluence: Counter[str]
) -> list[dict[str, Any]]:
    """Everyone either product names, once each.

    The same person is usually in both — they wrote the pages and work the
    issues — and they are asked about once: keyed the way a handle is
    matched, Jira's spelling first, ordered by how much hangs on them.
    """
    seen: dict[str, dict[str, Any]] = {}
    weight: Counter[str] = Counter()
    for person in jira:
        key = handle_key(str(person["handle"]))
        seen.setdefault(key, dict(person))
        weight[key] += 1 + int(person.get("comment_count") or 0)
    for name, count in confluence.items():
        key = handle_key(name)
        seen.setdefault(key, {"handle": name, "name": name, "comment_count": 0})
        weight[key] += count
    return sorted(
        seen.values(),
        key=lambda person: (-weight[handle_key(person["handle"])], person["handle"]),
    )


@dataclass
class BundlePost:
    """One post and what is written about it: who wrote it, when, and the
    refs it is related to (``project:<n>``)."""

    envelope: dict[str, Any]
    author_handle: str | None = None
    created_at: str | None = None
    related_to: Sequence[str] = ()


@dataclass
class BundleInitiative:
    """One initiative of the bundle: the one the person chose
    (``target_initiative_id``), or one the apply creates under ``name``.

    ``members`` are handles the apply places in it as members, through the
    people step. ``property_definitions`` are its own, declared once for
    the values its projects carry. ``wiki_files`` are the uploaded files each
    space's pages had attached, by the space's key: each is an entry of its
    own, filed in its wiki under the page it was attached to, and named by its
    asset's path — the ref a page's mention of it carries. ``task_files`` are
    the files tasks had attached: each an entry of its own, which the task it
    came from is attached to by that same ref.
    """

    name: str
    target_initiative_id: int | None = None
    description: str | None = None
    projects: Sequence[tuple[str, dict[str, Any]]] = ()
    calendars: Sequence[dict[str, Any]] = ()
    wikis: Sequence[tuple[str, dict[str, Any]]] = ()
    wiki_files: Mapping[str, Sequence[PageFile]] = field(default_factory=dict)
    task_files: Sequence[StoredImage] = ()
    dashboards: Sequence[dict[str, Any]] = ()
    posts: Sequence[BundlePost] = ()
    members: Sequence[str] = ()
    property_definitions: Sequence[dict[str, Any]] = ()


class BundleWriter:
    """The zip the applier reads, written to a temporary file as it is read.

    Used as a context manager: the file is removed on the way out, once the
    caller has staged it. :meth:`put_asset` is the :data:`AssetSink` the
    downloaders are given; :meth:`finish` writes the envelopes and the
    manifest and closes the zip, after which :attr:`path` is the bundle.
    """

    def __init__(self) -> None:
        with tempfile.NamedTemporaryFile(
            prefix="import-bundle-", suffix=".zip", delete=False
        ) as handle:
            self.path = Path(handle.name)
        self._archive: zipfile.ZipFile | None = zipfile.ZipFile(
            self.path, "w", zipfile.ZIP_DEFLATED
        )
        self._assets: set[str] = set()
        self._lock = asyncio.Lock()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.discard()

    def discard(self) -> None:
        """Close the zip if it is still open and remove the file."""
        if self._archive is not None:
            self._archive.close()
            self._archive = None
        self.path.unlink(missing_ok=True)

    def _open(self) -> zipfile.ZipFile:
        if self._archive is None:
            raise RuntimeError("bundle already finished")
        return self._archive

    async def put_asset(self, stored: StoredImage, source: Path) -> None:
        """Add one downloaded file under ``assets/``, from the file on disk it
        was downloaded to, a chunk at a time. A key already written is not
        written twice."""
        path = f"assets/{stored.storage_key}"
        if path in self._assets:
            return
        self._assets.add(path)
        async with self._lock:
            await asyncio.to_thread(
                self._open().write,
                source,
                path,
                compress_type=_compression(stored.content_type),
            )

    def finish(
        self,
        *,
        initiatives: Sequence[BundleInitiative],
        images: Sequence[StoredImage] = (),
        people: list[dict[str, Any]],
        guild_id: int,
        guild_name: str,
        app_version: str,
        site_url: str,
    ) -> Path:
        """Write the envelopes and the manifest, close the zip, and return
        where it is. Blocking; run it in a thread.

        Each of ``initiatives`` is one initiative of the manifest, numbered
        from 1 in order (see :class:`BundleInitiative`). Their projects are
        the bundle's first entries, numbered from 1 in the order given, across
        every initiative: a dashboard's statement or a task's link names one
        as ``project:<n>``.

        Only the files listed here are in the manifest. Anything else put in
        ``assets/`` — a picture no page ended up showing — stays in the zip
        unlisted, and the restore, which reads the manifest, passes over it.
        """
        archive = self._open()
        entries: list[dict[str, Any]] = []
        files: list[StoredImage] = []

        def add(
            number: int,
            tool: str,
            envelope_type: str,
            path: str,
            title: str,
            envelope: dict,
        ) -> str:
            archive.writestr(path, json.dumps(envelope))
            entries.append(
                {
                    "path": path,
                    "tool": tool,
                    "type": envelope_type,
                    "schema_version": 1,
                    "entity_id": len(entries) + 1,
                    "title": title,
                    "initiative_id": number,
                    "tags": [],
                    "properties": [],
                    "asset": None,
                }
            )
            return path

        def add_file(number: int, file: StoredImage, **attach: Any) -> None:
            files.append(file)
            entries.append(
                {
                    "path": f"assets/{file.storage_key}",
                    "tool": Tool.file.value,
                    "type": "file",
                    "schema_version": None,
                    "entity_id": len(entries) + 1,
                    "title": file.filename,
                    "initiative_id": number,
                    "tags": [],
                    "properties": [],
                    "asset": f"assets/{file.storage_key}",
                    **attach,
                }
            )

        def folder(number: int) -> str:
            return f"initiatives/{number}-imported"

        for number, initiative in enumerate(initiatives, start=1):
            for index, (key, envelope) in enumerate(initiative.projects, start=1):
                add(
                    number,
                    Tool.project.value,
                    tool_envelope_type(Tool.project),
                    f"{folder(number)}/projects/{index}-{_safe(key, 'project')}"
                    ".initiative-project.json",
                    envelope["project"]["name"],
                    envelope,
                )
        for number, initiative in enumerate(initiatives, start=1):
            base = folder(number)
            if initiative.members:
                add(
                    number,
                    "initiative",
                    "initiative-structure",
                    f"{base}/structure.json",
                    initiative.name,
                    {
                        "roles": [],
                        "members": [
                            {"handle": handle, "role": "member"}
                            for handle in initiative.members
                        ],
                    },
                )
            if initiative.property_definitions:
                add(
                    number,
                    "initiative",
                    "initiative-properties",
                    f"{base}/properties.json",
                    initiative.name,
                    {"properties": list(initiative.property_definitions)},
                )
            for index, calendar in enumerate(initiative.calendars, start=1):
                add(
                    number,
                    Tool.calendar.value,
                    tool_envelope_type(Tool.calendar),
                    f"{base}/calendars/{index}-{_safe(calendar['name'], 'sprints')}"
                    ".initiative-calendar.json",
                    calendar["name"],
                    calendar,
                )
            for index, (key, envelope) in enumerate(initiative.wikis, start=1):
                wiki_path = add(
                    number,
                    Tool.wiki.value,
                    tool_envelope_type(Tool.wiki),
                    f"{base}/wikis/{index}-{_safe(key, 'space')}.initiative-wiki.json",
                    envelope["name"],
                    envelope,
                )
                for page_file in initiative.wiki_files.get(key, ()):
                    add_file(
                        number,
                        page_file.stored,
                        attach_to={
                            "kind": "wiki",
                            "ref": wiki_path,
                            "page": page_file.page_slug,
                        },
                    )
            for file in initiative.task_files:
                add_file(number, file)
            for index, dashboard in enumerate(initiative.dashboards, start=1):
                add(
                    number,
                    Tool.dashboard.value,
                    tool_envelope_type(Tool.dashboard),
                    f"{base}/dashboards/{index}.initiative-dashboard.json",
                    dashboard["name"],
                    dashboard,
                )
            items: dict[str, dict[str, Any]] = {}
            relationships: list[dict[str, str]] = []
            for index, post in enumerate(initiative.posts, start=1):
                ref = "entry:" + add(
                    number,
                    Tool.post.value,
                    tool_envelope_type(Tool.post),
                    f"{base}/posts/{index}.initiative-post.json",
                    post.envelope["name"],
                    post.envelope,
                )
                items[ref] = {
                    "author_handle": post.author_handle,
                    "created_at": post.created_at,
                    "published_at": post.created_at,
                }
                relationships.extend(
                    {"source": ref, "type": "related_to", "target": target}
                    for target in post.related_to
                )
            if items:
                add(
                    number,
                    "initiative",
                    ACTIVITY_TYPE,
                    f"{base}/activity.json",
                    initiative.name,
                    {"items": items, "relationships": relationships},
                )

        assets = []
        listed: set[str] = set()
        for image in (*images, *files):
            path = f"assets/{image.storage_key}"
            if path not in self._assets:
                raise RuntimeError(f"asset listed but never written: {path}")
            if path in listed:
                continue
            listed.add(path)
            assets.append(
                {
                    "path": path,
                    "storage_key": image.storage_key,
                    "original_filename": image.filename,
                    "content_type": image.content_type,
                    "size_bytes": image.size_bytes,
                }
            )

        manifest = {
            "type": "initiative-backup",
            "schema_version": 1,
            "app_version": app_version,
            "exported_at": datetime.now(UTC).isoformat(),
            "source_instance_url": site_url,
            "guild": {"id": guild_id, "name": guild_name},
            "include_uploads": bool(assets),
            "initiatives": [
                {
                    "id": number,
                    "name": initiative.name,
                    "description": initiative.description,
                    "tools": {
                        entry["tool"]: "included"
                        for entry in entries
                        if entry["initiative_id"] == number
                        and entry["tool"] != "initiative"
                    },
                    # Apply into the initiative the person chose rather than
                    # a new one named after the source: they already said
                    # where it goes.
                    "target_initiative_id": initiative.target_initiative_id,
                }
                for number, initiative in enumerate(initiatives, start=1)
            ],
            "entries": entries,
            "assets": assets,
            "skipped": [],
            "people": people,
        }
        archive.writestr(_MANIFEST_NAME, json.dumps(manifest))
        archive.close()
        self._archive = None
        return self.path
