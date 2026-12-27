"""What one import job knows that no single envelope does.

Two facts, and both exist for the same reason: an envelope is written without
knowing where it will land. It names the far end of a link by a string the
source chose, and it names people by the handles they had somewhere else.
Neither can be resolved by the importer reading that envelope — the far end is
usually in another entry, and who somebody is here was answered by a person in
the wizard, not by the file.

So both are held for the length of the job and handed to every importer. An
importer reads what it needs and ignores the rest; most ignore both.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.core.references import parse_ref
from app.services.import_engine.links import LinkCollector
from app.services.import_engine.people import PeopleMap


@dataclass
class ImportContext:
    """The job's shared state, passed to every ``apply``.

    Defaults are the empty versions rather than ``None``, so an importer can
    always ask without checking first: a job with nothing mapped and nothing
    linked behaves exactly as one that was never given either.
    """

    links: LinkCollector = field(default_factory=LinkCollector)
    people: PeopleMap = field(default_factory=PeopleMap)
    #: Property names somebody unticked on the review. Their definitions are
    #: not created, and every value naming one falls away with it — the
    #: review lists the properties an import would add to an initiative
    #: somebody else runs, and this is the answer to that list. A project's
    #: properties are the project's, made with it, and no name here touches it.
    excluded_properties: frozenset[str] = frozenset()
    #: The site the bundle was read from — an Atlassian site, for a fetch. A
    #: link in a task to a page there becomes a mention of the page, once the
    #: page has been written in the same job.
    source_url: str | None = None
    #: Files to file under a page of a wiki once both exist, as
    #: ``(file ref, wiki ref, page slug)``: the wiki's own importer knows
    #: its pages by slug, and the file is applied before the wiki is.
    placements: list[tuple[str, str, str]] = field(default_factory=list)
    #: The folder made here for each thing that was in one, by its tool and the
    #: id it had where it was exported; and the folder of the one being applied.
    folders: dict[tuple[str, int], int | None] = field(default_factory=dict)
    folder_id: int | None = None
    #: The initiatives the job wrote into, by the id each had where it was
    #: exported: what a plug-in's placements and rules name.
    initiatives: dict[int, int] = field(default_factory=dict)
    #: Whether what is being imported was exported from this community on this
    #: server. A reference to something the export did not carry still names
    #: the thing it named then, so it keeps pointing at it rather than being
    #: reduced to its title.
    same_community: bool = False
    #: Whether the initiative being written takes its sharing from the
    #: archive (``backup_extras.restore_sharing``). While it does, naming
    #: somebody on an item lets nobody in: the sharing the item had decides
    #: who may open it, and whoever it names who cannot is taken off it once
    #: that sharing is in place.
    sharing_carried: bool = False
    #: The archive stamps to put on what the job wrote, as ``(kind, id,
    #: archived_at)``. Archived content takes no writes, so they go on last,
    #: once nothing else is left to write under them.
    archives: list[tuple[str, int, datetime]] = field(default_factory=list)
    #: What only the platform may write about the rows the job wrote, put on
    #: once they are all in (``backup_extras.finish``): each row's history as
    #: ``(kind, id, columns)`` — who wrote it, and when — and each reaction as
    #: ``(kind, id, user id, emoji, when)``.
    history: list[tuple[str, int, dict[str, Any]]] = field(default_factory=list)
    reactions: list[tuple[str, int, int, str, datetime | None]] = field(
        default_factory=list
    )
    #: Reactions to a ref the job had not written yet when they were read, as
    #: ``(ref, user id, emoji, when)``: a comment in a later part of the
    #: scope's activity. ``backup_extras.finish`` places those it wrote by then.
    reaction_refs: list[tuple[str, int, str, datetime | None]] = field(
        default_factory=list
    )

    def resolve(self, ref: str) -> int | None:
        """The id here of what ``ref`` named where it was exported: the row
        it became in this job; the thing it named, when the export came from
        this community and did not carry it; otherwise nothing, never
        whatever holds that id here."""
        parsed = parse_ref(ref)
        if parsed is None:
            return None
        kind, source_id = parsed
        endpoint = self.links.lookup(ref)
        if endpoint is not None and endpoint.kind == kind:
            return endpoint.id
        return source_id if self.same_community else None

    def archive_later(self, kind: str, entity_id: int | None, when: Any) -> None:
        """Say that the row ``entity_id`` of ``kind`` was archived at
        ``when`` where it came from."""
        if entity_id is not None and isinstance(when, datetime):
            self.archives.append((kind, entity_id, when))


def exported_from_here(
    source_instance_url: Any, source_guild_id: Any, *, guild_id: int | None
) -> bool:
    """Whether an export names this server and this community as where it was
    taken. Both have to match: a community id is only unique on its own
    server, and an export that says nothing about either is from elsewhere."""
    from app.core.config import settings

    if not isinstance(source_guild_id, int) or source_guild_id != guild_id:
        return False
    if not isinstance(source_instance_url, str) or not source_instance_url.strip():
        return False
    return source_instance_url.strip().rstrip("/") == settings.APP_URL.strip().rstrip(
        "/"
    )


def excluded_property_names(raw: Any) -> frozenset[str]:
    """What a confirm recorded as unticked, read back defensively.

    It round-tripped through a request into the job's params, so anything
    that is not a list of non-empty strings is treated as nothing unticked.
    """
    if not isinstance(raw, list):
        return frozenset()
    return frozenset(name for name in raw if isinstance(name, str) and name)
