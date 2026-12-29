"""Generic soft-delete / restore / hard-purge service.

Single source of truth for the trash lifecycle on every entity that inherits
``SoftDeleteMixin``. What a trashed row takes with it is read off the foreign
keys between the soft-deletable tables (``lifecycle_tree.CASCADE_CHILDREN``),
and restore brings back the same set.

Restore does not ask who should own the entity. Ownership is recorded in
``resource_grants`` and never sits with someone who has left the guild, so a
restored row is owned by whoever owns it or by nobody — the same as it was while
in the trash. The columns restore used to reassign name the *author*, which is a
historical fact and not reassignable at all.

A trashed row is read-only at the database — see ``app.db.frozen`` — so both
walks here are ordered against that: a stamp goes deepest-first, a restore
shallowest-first, and each level is flushed before the next so the order is the
one the database sees rather than the one the unit of work picks.

A row which holds a NAME lets go of it in the same write that bins it, and
takes it back in the same write that restores it — see
``app.db.frozen.RELEASED_NAMES``.

Hard-purge is admin-only at the DB layer on EVERY soft-delete table: the
``soft_delete_admin_purge`` RESTRICTIVE FOR DELETE policy (rendered by
``app.db.guild_ddl`` from the SoftDeleteMixin subclasses) admits only a routed
guild admin, so a non-admin DELETE is refused by Postgres, not just by app code.
The two
guild-level soft-delete tables (initiatives, tags) have RLS enabled solely to host
that guard — not a membership gate (initiative is the gate; guilds gate at the
schema). For Files (and Initiatives whose cascade includes Files), upload
cleanup runs before the DELETE so blobs on disk and ``Upload`` rows pinned only by
the doomed files are also removed.
"""

from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Table
from sqlalchemy.orm import undefer
from sqlmodel import col, delete, select, update
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.audit_events import AuditEventType
from app.core.clock import utcnow
from app.core.tool_set import ToolSet
from app.db import gucs
from app.db.base import MODELS_BY_TABLE
from app.db.frozen import PARK, RELEASED_NAMES
from app.db.query import ids_in
from app.db.session import raise_flag, routed_tools
from app.db.soft_delete_filter import select_including_deleted
from app.db.tool_rows import table_of
from app.models.tenant._mixins import ActorKind, SoftDeleteMixin
from app.models.tenant.batched_notice import BatchedNotice
from app.models.tenant.comment import Comment, said_on
from app.models.tenant.file import File
from app.models.tenant.folder import Folder
from app.models.tenant.initiative import Initiative
from app.models.tenant.project import Project
from app.models.tenant.property import PropertyDefinition
from app.models.tenant.task import Task, TaskType
from app.services.tenant.held import refuse_if_held
from app.services.tenant.lifecycle_tree import (
    CASCADE_CHILDREN,
    Level,
    cascade_children,
    delete_rows,
    record_lifecycle,
    set_columns,
    subtree_levels,
)
from app.services.tenant.names import on_community_read

__all__ = [
    "CASCADE_CHILDREN",
    "hard_purge_entities",
    "hard_purge_entity",
    "restore_entity",
    "soft_delete_entity",
    "trash",
]


def _name_limit(model: type, column: str, fallback: int) -> int:
    """How long the column lets a name be."""
    return model.__table__.c[column].type.length or fallback


def _park_name(row: SoftDeleteMixin) -> None:
    """Let go of the row's name, in the same write that stamps it."""
    spec = RELEASED_NAMES.get(type(row))
    if spec is None or not spec.parks:
        return
    current = getattr(row, spec.column, None)
    if not current or PARK in current:
        return
    suffix = f"{PARK}{row.id}"
    limit = _name_limit(type(row), spec.column, len(current) + len(suffix))
    setattr(row, spec.column, f"{current[: limit - len(suffix)]}{suffix}")


async def _reclaim_name(session: AsyncSession, row: SoftDeleteMixin) -> None:
    """Take the name back, in the same write that restores the row.

    The one it parked, or the one it kept, if it is still free; the same with
    ``-2``, ``-3``, … if a row written since has it, whatever its case. Live
    siblings only — the query goes through the session's soft-delete filter —
    so two rows in the bin never argue over a name neither of them is using.
    Asked before the row is written, while it is still in the bin and so not
    one of its own siblings.
    """
    spec = RELEASED_NAMES.get(type(row))
    if spec is None:
        return
    wanted = getattr(row, spec.column, None) or ""
    if spec.parks:
        if PARK not in wanted:
            return
        wanted = wanted.rsplit(PARK, 1)[0]
    if not wanted:
        return
    model = type(row)
    statement = select(getattr(model, spec.column))
    if spec.scope is not None:
        statement = statement.where(
            getattr(model, spec.scope) == getattr(row, spec.scope)
        )
    found = list((await session.exec(statement)).all())
    if model is Initiative:
        # A private one reads as absent to anybody not in it, and still holds
        # its name.
        found += await on_community_read(session, statement)
    taken = {name.lower() for name in found}

    candidate = wanted
    suffix = 2
    while candidate.lower() in taken:
        tail = f"-{suffix}"
        limit = _name_limit(model, spec.column, len(wanted) + len(tail))
        candidate = f"{wanted[: limit - len(tail)]}{tail}"
        suffix += 1
    setattr(row, spec.column, candidate)


def _compute_purge_at(
    deleted_at: datetime, retention_days: int | None
) -> datetime | None:
    if retention_days is None:
        return None
    return deleted_at + timedelta(days=retention_days)


async def _write_level(
    session: AsyncSession,
    level: Level,
    values: dict[str, object],
    *,
    park: bool = False,
) -> None:
    """Write ``values`` onto every row of one level, a statement per table.

    A table that holds a name is loaded instead, because each of its rows parks
    (``park=True``) or reclaims its own name in the same write. Those rows are
    written one at a time, so a sibling reclaiming after it sees the name it
    took. The level is flushed before this returns.
    """
    for table, ids in level.items():
        model = MODELS_BY_TABLE.get(table.name)
        if model not in RELEASED_NAMES:
            await set_columns(session, table, ids, values)
            continue
        rows = (
            await session.exec(
                select_including_deleted(model).where(ids_in(model.id, ids))
            )
        ).all()
        for row in rows:
            if not park:
                await _reclaim_name(session, row)
            for column, value in values.items():
                setattr(row, column, value)
            if park:
                _park_name(row)
            session.add(row)
            await session.flush()


async def trash(
    session: AsyncSession,
    entity: Any,
    *,
    deleted_by_user_id: int | None,
) -> int | None:
    """Put ``entity`` in the bin under the retention of the guild the session
    is routed to, and return that retention in days (``None``: kept until
    purged by hand). Caller commits."""
    from app.services.platform import guilds as guilds_service

    retention_days = await guilds_service.get_guild_retention_days(session)
    await soft_delete_entity(
        session,
        entity,
        deleted_by_user_id=deleted_by_user_id,
        retention_days=retention_days,
    )
    return retention_days


def _live_and_not_held(table: Table):
    """What trashing a parent takes with it: what is not in the trash already,
    and not held. A held row stays where it is when its parent goes
    (``app.db.holds``)."""
    live = table.c.deleted_at.is_(None)
    if "held_at" in table.c:
        return live & table.c.held_at.is_(None)
    return live


async def soft_delete_entity(
    session: AsyncSession,
    entity: Any,
    *,
    deleted_by_user_id: int | None,
    retention_days: int | None,
) -> None:
    """Stamp the entity and every active descendant as soft-deleted. The
    entity is a model's instance or a tool plug-in's row
    (``app.db.tool_rows.ToolRow``).

    Idempotent: re-stamping an already-soft-deleted entity is a no-op so
    callers can safely retry. The caller is responsible for committing.
    """
    if entity.deleted_at is not None:
        return
    await session.flush()
    deleted_at = utcnow()
    values = {
        "deleted_at": deleted_at,
        "deleted_by": deleted_by_user_id,
        "deleted_by_kind": None if deleted_by_user_id is None else ActorKind.member,
        "purge_at": _compute_purge_at(deleted_at, retention_days),
    }

    # Deepest first, with a flush per level. A trashed row freezes everything
    # under it at the database, so a child written after its parent was stamped
    # would be refused. Collected before anything is stamped, while the walk's
    # own queries still see an untouched tree.
    levels = await subtree_levels(session, [entity], where=_live_and_not_held)
    for level in reversed(levels):
        await _write_level(session, level, values, park=True)
    _settle_collections(session, levels, "left_files")
    await record_lifecycle(session, AuditEventType.CONTENT_TRASHED, [entity])


def _settle_collections(
    session: AsyncSession, levels: list[Level], files_did: str
) -> None:
    """Files leaving the bin or going into it may empty or refill the
    collections they are in, which settle once the change commits."""
    from app.services.tenant.collections import settle_after_commit

    files = [i for level in levels for i in level.get(File.__table__, ())]
    if files:
        settle_after_commit(session, **{files_did: files})


async def restore_entity(
    session: AsyncSession,
    entity: Any,
) -> None:
    """Restore the entity and its cascaded descendants.

    Idempotent on already-active rows. Caller commits.
    """
    if entity.deleted_at is None:
        return
    await session.flush()
    from app.services.tenant import folders

    await folders.rehome(session, entity)

    matching = entity.deleted_at
    # The mirror of the stamp above: shallowest first, so a child is never
    # written while its parent is still trashed. Collected before anything is
    # cleared, because the set is defined by the timestamp being cleared.
    levels = await subtree_levels(
        session, [entity], where=lambda table: table.c.deleted_at == matching
    )
    cleared = {
        "deleted_at": None,
        "deleted_by": None,
        "deleted_by_kind": None,
        "purge_at": None,
    }
    for level in levels:
        await _write_level(session, level, cleared)
    _settle_collections(session, levels, "restored_files")
    await record_lifecycle(session, AuditEventType.CONTENT_RESTORED, [entity])


async def _purge_references(
    session: AsyncSession, doomed: Level, tools: ToolSet
) -> None:
    """Drop every row that names one of these by ``(kind, id)``: edges,
    reactions, recent views, engagement levels, batched notices, property
    values (plug-ins' among them), tags, a tool's views and the comments said
    on them.

    Nothing carries those out with the row they name, and once it is gone
    their policies have nothing to ask, so they go first. Each kind is read
    from the registry that lets the table name it, in the community with
    ``tools``, whose tool plug-ins' kinds are named as a built-in tool's are.
    The comments go last, once the reactions on them have gone with the rest.
    """
    from app.core.reactions import ReactionTarget
    from app.core.tools import KINDS, LAYOUT_INSTANCE_TABLES
    from app.db.initiative_rls import comment_parents
    from app.services.tenant import (
        engagement_levels,
        folders,
        personal_items,
        pins,
        reactions,
        relationships,
        revisions,
        tags,
        tool_layouts,
    )
    from app.services.tenant import properties as properties_service

    content_kinds_by_kind = tools.kind_tables
    content_kinds = {table: kind for kind, table in content_kinds_by_kind.items()}
    installed = {table.name for table in tools.installed_tables}
    # What an edge may name that has a row: everything in a tool, and a tag.
    edge_codes = {
        table: tools.endpoint_codes[kind]
        for table, kind in {**content_kinds, KINDS["tag"].table: "tag"}.items()
    }
    reaction_targets = {target.table: target for target in ReactionTarget}
    # The layouts each row lays out: an instance's, and a tool plug-in's row's
    # item tables', each its own target under the row.
    layout_tools = {table: [target] for target, table in LAYOUT_INSTANCE_TABLES.items()}
    for item, parent in tools.item_parents.items():
        layout_tools.setdefault(content_kinds_by_kind[parent], []).append(item)
    commented = {parent.table: kind for kind, parent in comment_parents(tools).items()}
    tagged = {spec.table.name: spec for spec in tags.tag_links(tools).values()}
    for table, ids in doomed.items():
        name = table.name
        if not ids:
            continue
        if (code := edge_codes.get(name)) is not None:
            await relationships.purge_for_entities(session, code, ids)
        if (target := reaction_targets.get(name)) is not None:
            await reactions.purge_reactions_for(session, target=target, target_ids=ids)
        if (content := content_kinds.get(name)) is not None:
            await personal_items.purge_for_entities(session, content, ids)
            await engagement_levels.purge_for_entities(session, content, ids)
            await pins.purge_for_entities(session, content, ids)
            await folders.purge_for_entities(session, content, ids)
            # A queued line about it would point at nothing.
            await session.exec(
                delete(BatchedNotice).where(
                    col(BatchedNotice.target_type) == content,
                    ids_in(col(BatchedNotice.target_id), ids),
                )
            )
        if content in tools.property_owners:
            # Its properties, which no key ties to it; their values go first
            # (``tr_properties_values_first``).
            await session.exec(
                delete(PropertyDefinition)
                .where(
                    col(PropertyDefinition.owner) == content,
                    ids_in(col(PropertyDefinition.owner_id), ids),
                )
                .execution_options(synchronize_session=False)
            )
        model = MODELS_BY_TABLE.get(name)
        if (spec := properties_service.PROPERTY_LINKS_BY_MODEL.get(model)) is not None:
            await properties_service.drop_values(session, spec.target, ids)
        elif name in installed:
            await properties_service.drop_values(session, content_kinds[name], ids)
        if (spec := tagged.get(name)) is not None:
            await tags.purge_for_entities(session, spec, ids)
        for tool in layout_tools.get(name, ()):
            await tool_layouts.drop_for_instances(session, tool, ids)
    for table, ids in doomed.items():
        kind = commented.get(table.name)
        if ids and kind is not None:
            await session.exec(
                delete(Comment)
                .where(said_on(kind, ids))
                .execution_options(synchronize_session=False)
            )
    # Their history last: everything above that removes a row filed on one of
    # them records that change on it, and it goes too.
    for table, ids in doomed.items():
        if ids and (content := content_kinds.get(table.name)) is not None:
            await revisions.purge_for_entities(session, content, ids)


#: The tables whose rows the purge hooks read, not just their ids, with the
#: deferred columns those hooks read.
_PURGE_LOADS: dict[type, tuple] = {
    Comment: (),
    Task: (),
    File: (undefer(File.content),),
}


def _doomed(level: Level, model: type) -> list[int]:
    """The ids of ``model``'s rows among these."""
    return level.get(model.__table__, [])  # type: ignore[attr-defined]


def _is_comment(row: Any) -> bool:
    return table_of(row) is Comment.__table__


async def _answered(session: AsyncSession, comments: list[Any]) -> set[int]:
    """Which of these comments have a reply under them, at any depth, that is
    not in the trash. Asked as the platform when ``session`` is a person's: a
    reply held for the platform reads as absent to them, and is still there.
    """
    from sqlalchemy.orm import aliased

    from app.db import cohorts
    from app.db.request_context import SystemGuild
    from app.db.session import guild_context, set_rls_context

    ids = [int(c.id) for c in comments if c.id is not None]
    if not ids:
        return set()
    reply = aliased(Comment)
    tree = select_including_deleted(
        Comment.id.label("id"),  # type: ignore[union-attr]
        Comment.parent_comment_id.label("root"),
        Comment.deleted_at.label("gone"),
    ).where(ids_in(Comment.parent_comment_id, ids))
    walk = tree.cte("answers", recursive=True)
    walk = walk.union_all(
        select_including_deleted(reply.id, walk.c.root, reply.deleted_at).where(
            reply.parent_comment_id == walk.c.id
        )
    )
    query = (
        select_including_deleted(walk.c.root).where(walk.c.gone.is_(None)).distinct()
    )
    context = guild_context(session)
    if context is None:
        return {int(r) for r in (await session.exec(query)).all()}
    async with cohorts.system_session(context.guild_id) as system:
        await set_rls_context(system, SystemGuild(context.guild_id, read_only=True))
        found = {int(r) for r in (await system.exec(query)).all()}
        await system.rollback()
    return found


async def _leave_tombstones(session: AsyncSession, ids: set[int]) -> set[str]:
    """Turn these trashed comments into tombstones their authors left, and
    return the stored names of the pictures pasted into them that nothing
    else shows. Their words, reactions and links go as a purge's would."""
    from app.core.reactions import ReactionTarget
    from app.services.tenant import content_references
    from app.services.tenant.attachments import purge_pasted_images
    from app.services.tenant.reactions import purge_reactions_for

    comments = list(
        (
            await session.exec(
                select_including_deleted(Comment).where(ids_in(Comment.id, ids))
            )
        ).all()
    )
    released = await purge_pasted_images(session, comments)
    await purge_reactions_for(
        session, target=ReactionTarget.comment, target_ids=sorted(ids)
    )
    now = utcnow()
    for comment in comments:
        comment.content = ""
        comment.removed_at = now
        comment.removed_reason = None
        comment.removal_id = None
        comment.deleted_at = None
        comment.deleted_by = None
        comment.deleted_by_kind = None
        comment.purge_at = None
        session.add(comment)
    await session.flush()
    for comment in comments:
        await content_references.sync_for_comment(session, comment)
    return released


async def hard_purge_entity(session: AsyncSession, entity: Any) -> set[str]:
    """Hard-delete the entity and every descendant. See ``hard_purge_entities``."""
    return await hard_purge_entities(session, [entity])


async def hard_purge_entities(
    session: AsyncSession,
    entities: Iterable[Any],
    *,
    tools: ToolSet | None = None,
) -> set[str]:
    """Hard-delete these entities and every descendant, and return the stored
    names of the uploads that went with them. The entities are models'
    instances or tool plug-ins' rows, in a community with ``tools``: the tools
    of the community the session is routed into when not given.

    The caller's ``session`` must be able to clear the RESTRICTIVE FOR DELETE
    policies on these tables — either a routed **guild-admin** RLS session (the
    interactive purge endpoint) or a guild-admin-routed ``app_admin`` session (the
    background auto-purge worker, which has no guild context). The caller is also
    responsible for locking the targets against a concurrent restore and for
    committing, and for deleting the returned blobs after its commit
    (``attachments.delete_blobs``), so a rolled-back purge leaves the files.

    Descendants are walked through the same tree the soft-delete path uses,
    in the bin or not, then deleted a level at a time from the bottom up, one
    statement per table, so no foreign key is left pointing at a row that went
    first. For Files anywhere in the set, upload cleanup runs before the
    DELETEs so ``Upload`` rows pinned only by the doomed files go too. The
    stored names returned include the evidence objects of doomed cases and
    reports, which live in the same storage.
    """
    from app.services.tenant.attachments import (
        purge_file_uploads,
        purge_initiative_uploads,
        purge_pasted_images,
    )
    from app.services.tenant.files import unlink_references_to_file

    roots = list(entities)
    if not roots:
        return set()
    await session.flush()

    # Purge is the one lifecycle step that writes frozen content instead of only
    # removing it — unlinking the references below reaches files that are
    # themselves in the trash. Transaction-local (see app.db.gucs.PURGING).
    await raise_flag(session, gucs.PURGING)

    # A comment its author deleted with replies still under it keeps its
    # place for them: the trash lets go of its words, not of it.
    released: set[str] = set()
    kept = await _answered(session, [r for r in roots if _is_comment(r)])
    if kept:
        released |= await _leave_tombstones(session, kept)
        roots = [r for r in roots if not (_is_comment(r) and r.id in kept)]
        if not roots:
            return released

    if tools is None:
        tools = routed_tools(session)
    tree = cascade_children(tools)
    levels = await subtree_levels(session, roots, tree=tree)
    doomed: Level = {}
    for level in levels:
        for table, ids in level.items():
            doomed.setdefault(table, []).extend(ids)
    # Held content is never destroyed by a purge of what it sits in: the purge
    # waits until the platform releases it (app.db.holds).
    await refuse_if_held(session, roots, doomed, tree=tree)

    loaded: dict[type, list] = {}
    for model, options in _PURGE_LOADS.items():
        if ids := _doomed(doomed, model):
            loaded[model] = list(
                (
                    await session.exec(
                        select_including_deleted(model)
                        .where(ids_in(model.id, ids))
                        .options(*options)
                    )
                ).all()
            )

    # Pictures pasted into a task's description or a comment go with it, as do
    # those a doomed project's task types start tasks with, unless something
    # that stays still shows them.
    pasted_into = [*loaded.get(Task, ()), *loaded.get(Comment, ())]
    if projects := _doomed(doomed, Project):
        pasted_into += (
            await session.exec(
                select(TaskType).where(ids_in(col(TaskType.project_id), projects))
            )
        ).all()
    released |= await purge_pasted_images(session, pasted_into)

    if loaded.get(File):
        released |= await purge_file_uploads(session, loaded[File])
        # References in surviving files that point at a doomed one become
        # their words before the row disappears, rather than pointing at
        # nothing. Runs before the DELETEs, while the edges naming it are
        # still there to find the files carrying those references.
        for doc in loaded[File]:
            await unlink_references_to_file(session, deleted_file_id=doc.id)

    # What is left of an initiative's files goes with it.
    initiatives = _doomed(doomed, Initiative)
    if initiatives:
        released |= await purge_initiative_uploads(session, initiatives)

    # Files attached to a doomed case or report, which go with their rows.
    tasks = _doomed(doomed, Task)
    if tasks or initiatives:
        from app.services.platform.evidence import released_by_purge

        released |= await released_by_purge(
            session, task_ids=tasks, initiative_ids=initiatives
        )

    # Tombstones go with the edges: what one remembers is a link between two
    # things, and one of them is about to stop existing. Last of the sweeps,
    # because the step above reads the edges pointing at a doomed file to
    # find the files whose links have to be blanked.
    await _purge_references(session, doomed, tools)
    await session.flush()

    # A folder sent to the trash before the one it was in stays there.
    if folders := _doomed(doomed, Folder):
        await session.exec(
            update(Folder)
            .where(
                ids_in(col(Folder.parent_id), folders),
                ~ids_in(col(Folder.id), folders),
            )
            .values(parent_id=None)
            .execution_options(include_deleted=True)
        )

    # Leaves before parents: most of the keys between these tables do not
    # cascade in the database.
    for level in reversed(levels):
        for model, ids in level.items():
            await delete_rows(session, model, ids)
    return released
