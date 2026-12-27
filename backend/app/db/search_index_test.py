"""The refresh trigger indexes what the registry declares.

These assert the seam between ``SEARCH_SOURCES`` and a real Postgres: that an
ordinary write lands in ``search_entries`` at all, that the row carries the
initiative and sharing identity the query layer will filter on, and that the
three shapes the design turns on — trash leaving the index, an unrelated update
costing nothing, and long text chunking — hold against the database rather than
against the rendering code.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import and_, or_, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import SQLModel, select

from app.core.search import SearchEntityType
from app.core.tool_set import BUILTIN_TOOLS
from app.core.tools import Tool
from app.db.request_context import SystemGuild
from app.db.search_index import (
    COMMENT_PREVIEW_CHARS,
    NOT_SEARCHABLE,
    SEARCH_SOURCES,
    TEXT_OVERRIDES,
    addressable_tables,
    entity_types,
    render_guild_search_ddl,
)
from app.db.session import set_rls_context
from app.db.tenancy import INITIATIVE_SCOPED_TABLES
from app.models.platform.guild import CommunityRole
from app.models.tenant.search_entry import SearchEntry
from app.testing import (
    create_comment,
    create_file,
    create_project,
    create_tag,
    create_task,
    route_system,
)


async def _entries(
    session: AsyncSession,
    guild_id: int,
    entity_type: str,
    entity_id: int,
) -> list[SearchEntry]:
    """What the index holds, read with nobody asking — the sweep's own view."""
    await route_system(session, guild_id=guild_id)
    rows = await session.exec(
        select(SearchEntry)
        .where(
            SearchEntry.entity_type == entity_type,
            SearchEntry.entity_id == entity_id,
        )
        .order_by(SearchEntry.chunk_ix.asc())
    )
    return list(rows)


# --- registry -------------------------------------------------------------


def test_every_content_table_is_placed_once_and_every_tool_is_searchable():
    """A new content table is searchable or says why not — never silently
    absent, which would ship a tool no one can find. Junctions carry no id to
    address and no text of their own, so they are out by construction.

    The enum is what the API accepts and the registry is what is indexed, so
    neither grows a member alone. A tool's own rows are indexed under the
    tool's own name because it is a tool, which is what lets the enum derive
    from ``Tool``; a tool that overrides nothing takes the shared shape, since
    only what differs is written down. Comments and form responses are the
    sources a caller has to ask for: comments are the highest-volume table in
    a busy guild, and a form's responses each carry its name.

    The declared sharing identity names the resource that governs the row — a
    task by its project, a calendar event by its calendar — checked for every
    source structurally, so a new one naming the wrong column fails here."""
    placed = set(SEARCH_SOURCES) | set(NOT_SEARCHABLE)
    addressable = addressable_tables(SQLModel.metadata)
    missing = (set(INITIATIVE_SCOPED_TABLES) & addressable) - placed
    assert not missing, (
        f"add to SEARCH_SOURCES or NOT_SEARCHABLE in app/db/search_index.py: "
        f"{sorted(missing)}"
    )
    assert not (set(SEARCH_SOURCES) & set(NOT_SEARCHABLE))
    values = [s.entity_type for s in SEARCH_SOURCES.values()]
    assert len(values) == len(set(values))
    assert set(entity_types()) == set(SearchEntityType)
    assert set(entity_types()) - set(entity_types(default_scope_only=True)) == {
        SearchEntityType.comment,
        SearchEntityType.form_response,
    }

    for tool in Tool:
        assert SearchEntityType(tool.value) in set(entity_types()), tool
    for tool in BUILTIN_TOOLS:
        source = SEARCH_SOURCES[tool.table.name]
        assert source.entity_type == tool.kind, tool
        assert source.dac_tool is tool, tool
    plain = [t for t in Tool if t not in TEXT_OVERRIDES]
    assert plain, "the derivation is pointless if every tool overrides it"
    for tool in plain:
        source = SEARCH_SOURCES[tool.plural]
        assert (source.title, source.body, source.body_sql) == (
            "name",
            ("description",),
            None,
        ), tool

    wrong = []
    for table, source in sorted(SEARCH_SOURCES.items()):
        if source.dac_tool is None:
            if source.dac_id is not None:
                wrong.append(f"{table} declares dac_id without a dac_tool")
            continue
        tool_table = source.dac_tool.plural
        if source.dac_id is None:
            # The row IS the shared resource.
            if table != tool_table:
                wrong.append(f"{table} gates on its own id but is not {tool_table}")
            continue
        column = SQLModel.metadata.tables[table].columns[source.dac_id]
        targets = {fk.column.table.name for fk in column.foreign_keys}
        if tool_table not in targets:
            wrong.append(f"{table}.{source.dac_id} does not reference {tool_table}")
    assert not wrong, wrong


def test_update_trigger_carries_a_when_clause():
    """The clause is the write-path design: an update touching none of the
    indexed columns never enters the function."""
    ddl = render_guild_search_ddl(None, BUILTIN_TOOLS)
    block = next(b for b in ddl.split("\n\n") if "search_task_upd" in b)
    assert "FOR EACH ROW WHEN (" in block
    assert "OLD.title IS DISTINCT FROM NEW.title" in block
    # ...and the insert trigger cannot carry one (OLD is not bound on INSERT).
    ins = next(b for b in ddl.split("\n\n") if "search_task_ins" in b)
    assert "WHEN (" not in ins


# --- the trigger ----------------------------------------------------------


async def test_the_trigger_indexes_writes_as_the_registry_declares(
    session, acting_user
):
    """Creating a task indexes it, gated by its project's sharing rather than
    its own id, and the entry is full-text searchable; renaming reindexes in
    place; moving it to another project regates it, since the sharing
    identity is stored; and trash is browsed through the trash surface, not
    found by searching.

    A comment hangs off exactly one parent and is reached by whoever can
    reach that parent: on a task it is shared as the task's project, on a file
    as that file. The whole comment is searchable, and it is shown by its
    opening — storing the whole of a long one would put an essay where a name
    goes. Its task moving moves it too, though the comment row does not
    change.

    Chunking is a length rule: a long description is split, every chunk
    carrying the title so a title match ranks the entity whichever chunk it
    lands in; a short one is exactly one chunk."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    guild_id = a.guild.id
    elsewhere = await create_project(session, a.initiative, a.user, name="Elsewhere")

    task = await create_task(session, a.project, title="vendor renewal terms")
    rows = await _entries(session, guild_id, "task", task.id)
    assert rows, "creating a task produced no search entry"
    row = rows[0]
    assert row.title == "vendor renewal terms"
    assert row.initiative_id == a.initiative.id
    assert (row.dac_tool, row.dac_id) == ("project", a.project.id)

    comment = await create_comment(
        session, a.user, task=task, content="the renewal terms changed in March"
    )
    rows = await _entries(session, guild_id, "comment", comment.id)
    assert rows, "commenting produced no search entry"
    row = rows[0]
    assert (row.dac_tool, row.dac_id) == (Tool.project.value, a.project.id)
    assert row.initiative_id == a.initiative.id
    assert "renewal terms changed" in (row.body or "")
    assert row.title == "the renewal terms changed in March"

    long_comment = await create_comment(session, a.user, task=task, content="x" * 500)
    rows = await _entries(session, guild_id, "comment", long_comment.id)
    assert len(rows[0].title) == COMMENT_PREVIEW_CHARS
    assert "x" * 500 in (rows[0].body or "")

    file = await create_file(session, a.initiative, a.user)
    on_file = await create_comment(
        session, a.user, file=file, content="second draft reads better"
    )
    rows = await _entries(session, guild_id, "comment", on_file.id)
    assert rows
    assert (rows[0].dac_tool, rows[0].dac_id) == (Tool.file.value, file.id)

    await create_task(session, a.project, title="quarterly vendor renewal")
    await set_rls_context(session, SystemGuild(guild_id))
    found = await session.exec(
        text(
            "SELECT title FROM search_entries "
            "WHERE tsv @@ websearch_to_tsquery('simple', :q)"
        ).bindparams(q="quarterly vendor renewal")
    )
    assert [r[0] for r in found] == ["quarterly vendor renewal"]

    task.title = "after"
    session.add(task)
    await session.commit()
    assert [r.title for r in await _entries(session, guild_id, "task", task.id)] == [
        "after"
    ]

    task.project_id = elsewhere.id  # ty: ignore[invalid-assignment] — persisted
    session.add(task)
    await session.commit()
    assert (await _entries(session, guild_id, "task", task.id))[0].dac_id == (
        elsewhere.id
    )
    rows = await _entries(session, guild_id, "comment", comment.id)
    assert rows, "the comment lost its entry when its task moved"
    assert rows[0].dac_id == elsewhere.id

    task.deleted_at = datetime.now(UTC)
    session.add(task)
    await session.commit()
    assert await _entries(session, guild_id, "task", task.id) == []

    body = " ".join(f"word{n}" for n in range(6000))
    big = await create_project(
        session, a.initiative, a.user, name="big", description=body
    )
    rows = await _entries(session, guild_id, "project", big.id)
    assert len(rows) > 1, "a long description produced a single chunk"
    assert [r.chunk_ix for r in rows] == list(range(len(rows)))
    assert {r.title for r in rows} == {"big"}
    small = await create_project(
        session, a.initiative, a.user, name="small", description="one line"
    )
    rows = await _entries(session, guild_id, "project", small.id)
    assert [r.chunk_ix for r in rows] == [0]


async def test_the_index_answers_to_the_initiative_gate(
    session, acting_user, reading_as
):
    """A guild member who is not in the initiative gets no rows — the same
    answer the content tables give, from the same ``initiative_access`` call.
    Guild-level vocabulary is indexed with no initiative and no sharing gate,
    and every member, in the initiative or not, already sees it in every
    picker, so it is not hidden from them in search."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    # Both actors up front: reading routes the session into a guild role, which
    # the factories cannot run under.
    outsider = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    task = await create_task(session, a.project, title="quarterly vendor renewal")
    tag = await create_tag(session, a.guild, name="urgent")

    assert await _entries(session, a.guild.id, "task", task.id)
    rows = await _entries(session, a.guild.id, "tag", tag.id)
    assert rows, "creating a tag produced no search entry"
    assert (rows[0].initiative_id, rows[0].dac_tool) == (None, None)

    reader = await reading_as(outsider.user.id, a.guild.id)
    visible = [
        (r.entity_type, r.title)
        for r in await reader.exec(
            select(SearchEntry).where(
                or_(
                    and_(
                        SearchEntry.entity_type == "task",
                        SearchEntry.entity_id == task.id,
                    ),
                    and_(
                        SearchEntry.entity_type == "tag",
                        SearchEntry.entity_id == tag.id,
                    ),
                )
            )
        )
    ]
    assert visible == [("tag", "urgent")]


async def test_recents_are_read_through_their_index(session, acting_user):
    """A request's plan is generic, so it uses an index only where no parameter
    has to prove it may: a partial one on ``chunk_ix`` is never used."""
    a = await acting_user(guild_role=CommunityRole.admin)
    await route_system(session, guild_id=a.guild.id)
    for statement in (
        "SET LOCAL plan_cache_mode = force_generic_plan",
        # The table is empty: only a plan that needs no sort is the index's.
        "SET LOCAL enable_sort = off",
        (
            "PREPARE recents AS SELECT entity_id FROM search_entries"
            " WHERE chunk_ix = $1"
            " ORDER BY updated_at DESC, entity_type, entity_id LIMIT $2"
        ),
    ):
        await session.exec(text(statement))
    plan = (await session.exec(text("EXPLAIN EXECUTE recents(0, 10)"))).scalars().all()
    await session.exec(text("DEALLOCATE recents"))
    assert "ix_search_entries_recent" in "\n".join(plan)
