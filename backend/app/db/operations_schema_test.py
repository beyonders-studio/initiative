"""A filer reads their own cases, and only what of them is theirs to read;
anybody reads the published ideas, and of their fields only the two the
board's binding names.

Every assertion here runs as the request login, routed into the operations
community's filer role through the seam — the privilege boundary production
has. A grant or a row that should not be reachable is asserted refused by the
database, not filtered by the code under test.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import select

from app.api.deps import (
    FilerAccessError,
    establish_filer_access,
    establish_ideas_access,
)
from app.core.intake import IntakeStream
from app.db import operations_schema
from app.db.request_context import SystemGuild, Unattributed
from app.db.session import set_rls_context
from app.db.tenancy import OPERATIONS_TABLES
from app.models.tenant._mixins import ActorKind
from app.models.tenant.comment import Comment, CommentAudience, said_on
from app.models.tenant.evidence import Evidence
from app.models.tenant.intake import IntakeBinding, IntakeCase
from app.models.tenant.metadata import MetadataDefinition, MetadataType, MetadataValue
from app.models.tenant.task import Task, TaskStatusCategory, TaskType
from app.services.platform.intake import CaseFiler, open_case
from app.testing import (
    create_guild,
    create_initiative,
    create_project,
    create_property_definition,
    create_property_value,
    create_task,
    create_user,
    make_operations_community,
)


@pytest.fixture
async def operations(session):
    """An operations community with support bound, its filer role in place,
    and two people's cases in it."""
    staff = await create_user(session)
    guild = await create_guild(session, creator=staff)
    initiative = await create_initiative(session, guild, staff)
    project = await create_project(session, initiative, staff)
    await make_operations_community(session, guild.id)
    await set_rls_context(session, SystemGuild(guild.id))
    session.add(IntakeBinding(stream=IntakeStream.support, project_id=project.id))
    await session.commit()

    await set_rls_context(session, Unattributed())
    asker = await create_user(session)
    other = await create_user(session)
    mine = await open_case(
        IntakeStream.support,
        title="Staff renamed this",
        body="Internal summary.",
        filer=CaseFiler(user_id=asker.id, subject="Lost my phone", words="Help."),
    )
    theirs = await open_case(
        IntakeStream.support,
        title="Someone else's",
        filer=CaseFiler(user_id=other.id, subject="Not yours", words="Private."),
    )
    assert mine is not None and theirs is not None

    await set_rls_context(session, SystemGuild(guild.id))
    session.add(
        Comment(
            subject_type="task",
            subject_id=mine.task_id,
            content="Staff only.",
            created_by=staff.id,
            created_by_kind=ActorKind.member,
        )
    )
    session.add(
        Comment(
            subject_type="task",
            subject_id=mine.task_id,
            content="Have you tried a recovery code?",
            created_by=staff.id,
            created_by_kind=ActorKind.member,
            audience=CommentAudience.filer,
        )
    )

    def attached(case_task_id: int, by: int, name: str) -> Evidence:
        return Evidence(
            case_task_id=case_task_id,
            origin_guild_id=guild.id,
            origin_id=uuid.uuid4(),
            storage_key=f"evidence-{uuid.uuid4().hex}.iev",
            size_bytes=1,
            content_type="text/plain",
            display_name=name,
            sha256="0" * 64,
            wrapped_dek=b"sealed",
            kek_version=1,
            created_by=by,
            created_by_kind=ActorKind.member,
        )

    session.add(attached(mine.task_id, asker.id, "mine.txt"))
    session.add(attached(mine.task_id, staff.id, "staff-notes.txt"))
    session.add(attached(theirs.task_id, other.id, "theirs.txt"))
    await session.commit()
    await set_rls_context(session, Unattributed())
    yield {
        "guild": guild,
        "asker": asker,
        "mine": mine.task_id,
        "theirs": theirs.task_id,
    }
    await operations_schema.deprovision_operations(guild.id)


async def _read_as_filer(role_session, user, statement):
    """Run one read routed as ``user``'s filer access, and close the session,
    so nothing it locked outlives the read."""
    routed = await role_session("app_user")
    try:
        await establish_filer_access(routed, user)
        return (await routed.exec(statement)).all()
    finally:
        await routed.close()
        await routed.bind.dispose()


async def _has_tables(session, guild_id: int) -> set[str]:
    return {
        table
        for table in OPERATIONS_TABLES
        if (
            await session.exec(
                text("SELECT to_regclass(:t) IS NOT NULL"),
                params={"t": f'"guild_{guild_id}".{table}'},
            )
        ).one()[0]
    }


async def _filer_roles(session) -> list[str]:
    return [
        row[0]
        for row in (
            await session.exec(
                text("SELECT rolname FROM pg_roles WHERE rolname ~ :p"),
                params={"p": operations_schema.filer_role_pattern()},
            )
        ).all()
    ]


async def test_a_filer_reads_only_what_of_their_own_case_is_theirs(
    session, role_session, operations
):
    """Their own case and nobody else's; what is said to them and nothing
    else; the files they sent and not their keys; their task's status and not
    its words; and nothing else of the community."""
    asker = operations["asker"]
    cases = await _read_as_filer(
        role_session, asker, select(IntakeCase.task_id, IntakeCase.filer_subject)
    )
    assert cases == [(operations["mine"], "Lost my phone")]
    said = await _read_as_filer(
        role_session,
        asker,
        select(Comment.content).where(said_on("task", operations["mine"])),
    )
    assert sorted(said) == ["Have you tried a recovery code?", "Help."]
    sent = await _read_as_filer(role_session, asker, select(Evidence.display_name))
    assert sent == ["mine.txt"]
    (status_id,) = await _read_as_filer(
        role_session, asker, select(Task.task_status_id)
    )
    assert status_id is not None

    refused = [
        select(Evidence.wrapped_dek),
        select(Task.title),
        *(
            text(f"SELECT 1 FROM {table} LIMIT 1")
            for table in (
                "initiatives",
                "initiative_members",
                "uploads",
                "metadata_values",
                "task_assignees",
            )
        ),
    ]
    allowed = []
    for statement in refused:
        try:
            await _read_as_filer(role_session, asker, statement)
        except DBAPIError as exc:
            assert "permission denied" in str(exc), (str(statement), exc)
        else:
            allowed.append(str(statement))
    assert not allowed, allowed

    # A connection that has served the gate functions before keeps their
    # plans whole, every branch included. What a filer reads must still be
    # readable then, which forcing kept plans from the start shows.
    empty = []
    for statement in [
        "SELECT task_id, filer_subject FROM intake_cases",
        "SELECT id, task_status_id, updated_at FROM tasks",
        # As the service reads it: text, so the driver decodes no enum.
        "SELECT id, category::text FROM task_statuses",
        "SELECT id, awaiting_filer_status_id FROM intake_bindings",
        "SELECT id, content, created_by FROM comments",
        "SELECT id, case_task_id, display_name FROM evidence",
    ]:
        routed = await role_session("app_user")
        try:
            await routed.exec(text("SET plan_cache_mode = force_generic_plan"))
            await routed.commit()
            await establish_filer_access(routed, asker)
            if not (await routed.exec(text(statement))).all():
                empty.append(statement)
        finally:
            await routed.close()
            await routed.bind.dispose()
    assert not empty, empty

    # There is no filer role, and no operations table, outside the operations
    # community.
    elsewhere = await create_guild(session)
    await set_rls_context(session, Unattributed())
    assert await _has_tables(session, elsewhere.id) == set()
    await operations_schema.reconcile_operations()
    assert await _filer_roles(session) == [
        operations_schema.filer_role_name(operations["guild"].id)
    ]


async def test_the_operations_tables_and_role_follow_the_choice(
    session, role_session, operations
):
    """A moved operations community takes its tables and role with it;
    clearing the choice keeps the tables, drops the role, and leaves nothing
    to route into."""
    left = operations["guild"].id
    moved_to = await create_guild(session)
    await set_rls_context(session, Unattributed())

    await make_operations_community(session, moved_to.id)
    await operations_schema.reconcile_operations()

    assert await _has_tables(session, left) == set()
    assert await _has_tables(session, moved_to.id) == OPERATIONS_TABLES
    # The cases' files go with them; the cases' tasks stay.
    assert (
        await session.exec(text(f'SELECT count(*) FROM "guild_{left}".evidence'))
    ).one()[0] == 0
    assert await _filer_roles(session) == [
        operations_schema.filer_role_name(moved_to.id)
    ]

    await make_operations_community(session, None)
    await operations_schema.reconcile_operations()
    assert await _has_tables(session, moved_to.id) == OPERATIONS_TABLES
    assert await _filer_roles(session) == []

    routed = await role_session("app_user")
    with pytest.raises(FilerAccessError):
        await establish_filer_access(routed, operations["asker"])
    await operations_schema.deprovision_operations(moved_to.id)


@pytest.fixture
async def ideas(session):
    """An operations community whose Ideas board names its category and
    release fields and its shipped status, with a shipped idea, an open one
    and a draft, each with a category and the first two with a release, and
    the shipped one with a field of the team's own."""
    staff = await create_user(session)
    guild = await create_guild(session, creator=staff)
    initiative = await create_initiative(session, guild, staff)
    project = await create_project(session, initiative, staff)
    await make_operations_community(session, guild.id)
    shipped = await create_task(
        session, project, title="Shipped", status_category=TaskStatusCategory.done
    )
    open_idea = await create_task(session, project, title="Open")
    await set_rls_context(session, SystemGuild(guild.id))
    draft_type = (
        await session.exec(
            select(TaskType.id)
            .where(TaskType.project_id == project.id)
            .where(TaskType.id != shipped.task_type_id)
        )
    ).first()
    draft = await create_task(session, project, title="Draft", task_type_id=draft_type)
    category = await create_property_definition(
        session,
        initiative,
        name="Category",
        type=MetadataType.select,
        options=[{"value": "files", "label": "Files"}],
        project=project,
    )
    release = await create_property_definition(
        session, initiative, name="Release", project=project
    )
    secret = await create_property_definition(
        session, initiative, name="Secret", project=project
    )
    for task in (shipped, open_idea, draft):
        await create_property_value(session, task, category, value_text="files")
    for task in (shipped, open_idea):
        await create_property_value(session, task, release, value_text="1.0.0")
    await create_property_value(session, shipped, secret, value_text="Internal.")
    await set_rls_context(session, SystemGuild(guild.id))
    session.add(
        IntakeBinding(
            stream=IntakeStream.ideas,
            project_id=project.id,
            task_type_id=shipped.task_type_id,
            category_field_id=category.id,
            release_field_id=release.id,
            shipped_status_id=shipped.task_status_id,
        )
    )
    await session.commit()
    await set_rls_context(session, Unattributed())
    yield {
        "staff": staff,
        "shipped": shipped.id,
        "open": open_idea.id,
        "category": category.id,
        "release": release.id,
    }
    await operations_schema.deprovision_operations(guild.id)


async def _read_as_idea_reader(role_session, user, statement, *, kept=False):
    """Run one read routed as ``user`` reading the published ideas, or nobody
    signed in; with ``kept``, on a connection that keeps every plan whole."""
    routed = await role_session("app_user")
    try:
        if kept:
            await routed.exec(text("SET plan_cache_mode = force_generic_plan"))
            await routed.commit()
        await establish_ideas_access(routed, user)
        return (await routed.exec(statement)).all()
    finally:
        await routed.close()
        await routed.bind.dispose()


async def test_anybody_reads_an_ideas_category_and_shipped_release_alone(
    role_session, ideas
):
    """The category of each published idea, the release of the one in the
    shipped status, and the category field's options; no draft's, and no
    other field's, on a fresh connection and on one that keeps every plan
    whole. Every other column is refused, and the tables its policies only
    consult read no row, even for a member of the community."""
    for kept in (False, True):
        values = await _read_as_idea_reader(
            role_session,
            None,
            select(
                MetadataValue.entity_id,
                MetadataValue.property_id,
                MetadataValue.value_text,
            ),
            kept=kept,
        )
        assert sorted(values) == sorted(
            [
                (ideas["shipped"], ideas["category"], "files"),
                (ideas["shipped"], ideas["release"], "1.0.0"),
                (ideas["open"], ideas["category"], "files"),
            ]
        ), kept
    fields = await _read_as_idea_reader(
        role_session, None, select(MetadataDefinition.id, MetadataDefinition.options)
    )
    assert fields == [(ideas["category"], [{"value": "files", "label": "Files"}])]

    allowed = []
    for statement in [
        "SELECT value_number FROM metadata_values",
        "SELECT value_user_id FROM metadata_values",
        "SELECT name FROM metadata_definitions",
        "SELECT name FROM files",
        "SELECT role_id FROM initiative_members",
    ]:
        try:
            await _read_as_idea_reader(role_session, None, text(statement))
        except DBAPIError as exc:
            assert "permission denied" in str(exc), (statement, exc)
        else:
            allowed.append(statement)
    assert not allowed, allowed

    # Granted so the community's own policies can be evaluated.
    read = {}
    for table in sorted(
        set(operations_schema.IDEAS_POLICY_READS)
        - set(operations_schema.IDEAS_TABLE_ACCESS)
    ):
        column = operations_schema.IDEAS_POLICY_READS[table][0]
        rows = await _read_as_idea_reader(
            role_session, ideas["staff"], text(f"SELECT {column} FROM {table}")
        )
        if rows:
            read[table] = rows
    assert not read, read
