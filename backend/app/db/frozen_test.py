"""Archived and trashed content is read-only, and the database is what says so.

These run under the real ``app_user`` login with a routed context rather than the
superuser-backed ``session`` fixture: the RESTRICTIVE policies are half the
subject, and a superuser would show none of them. The triggers bind everyone, so
they would show either way — but the split is exactly what these pin down, and
mixing the two sessions would hide which half refused a write.
"""

from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel.ext.asyncio.session import AsyncSession

from app.db import gucs
from app.db.errors import dbapi_sqlstate
from app.db.frozen import FROZEN_SQLSTATE
from app.db.session import raise_flag
from app.models.platform.guild import CommunityRole
from app.models.tenant._mixins import ActorKind
from app.models.tenant.project import Project
from app.services.tenant import archive as archive_service
from app.services.tenant.soft_delete import soft_delete_entity
from app.testing import (
    create_comment,
    create_guild,
    create_guild_membership,
    create_initiative,
    create_initiative_member,
    create_project,
    create_resource_grant,
    create_task,
    create_task_status,
    create_user,
    route_as,
)


@pytest.fixture
async def workspace(session):
    """A member, a guild, an initiative, a project and a task inside it."""
    user = await create_user(session)
    guild = await create_guild(session, creator=user)
    await create_guild_membership(
        session, user=user, guild=guild, role=CommunityRole.member
    )
    initiative = await create_initiative(session, guild=guild, creator=user)
    project = await create_project(session, initiative=initiative, owner=user)
    task = await create_task(session, project=project)
    return user, guild, initiative, project, task


@pytest.fixture
async def routed(role_session, workspace):
    """The member's own session, routed into the guild — the request path."""
    user, guild, *_ = workspace
    s = await role_session("app_user")
    await route_as(s, user_id=user.id, guild_id=guild.id)
    yield s
    # Every read here opens a transaction, and an open one holds locks the
    # per-test schema teardown then waits on.
    await s.rollback()


@pytest.fixture
async def admin_routed(session, role_session, workspace):
    """The same guild, entered as its admin.

    Hard delete is purge, and ``soft_delete_admin_purge`` already admits only a
    community's administrator — so a member's DELETE never reaches the freeze
    at all. The delete half of the rule is only observable from here. The
    standing says who administers, read from the membership row, so the row is
    what this sets up.
    """
    _user, guild, initiative, *_ = workspace
    admin = await create_user(session)
    await create_guild_membership(
        session, user=admin, guild=guild, role=CommunityRole.admin
    )
    await create_initiative_member(session, initiative=initiative, user=admin)
    s = await role_session("app_user")
    await route_as(s, user_id=admin.id, guild_id=guild.id)
    yield s
    await s.rollback()


async def _frozen(
    s: AsyncSession, kind: str, rid: int, trashed_ok: bool = False
) -> bool:
    return (
        await s.exec(
            text("SELECT resource_frozen(:kind, :rid, :trashed_ok)").bindparams(
                kind=kind, rid=rid, trashed_ok=trashed_ok
            )
        )
    ).scalar()


async def _archive(session, entity) -> None:
    """Archive through the service, because the cascade is part of the state.

    Archiving stamps what is inside it, and the freeze reads that stamp rather
    than walking up to find it — so a raw UPDATE here would set up a state the
    application never produces and the tests below would be describing nothing.
    """
    await archive_service.archive_entity(session, entity)
    await session.commit()


async def _trash(session, entity, by: int) -> None:
    """Trash through the service, for the same reason as ``_archive``: the
    cascade is what puts the contents into the state being tested.

    ``by`` is not optional. A trashed row is visible to whoever deleted it, and
    leaving that unrecorded would set up a row nobody can see — which no request
    path produces, and which would make these tests describe the wrong thing.
    """
    await soft_delete_entity(
        session, entity, deleted_by_user_id=by, retention_days=None
    )
    await session.commit()


async def _refused(s: AsyncSession, sql: str, **params) -> DBAPIError:
    """Run a write the database must refuse, and clear the aborted
    transaction; the routing replays on the next one."""
    with pytest.raises(DBAPIError) as excinfo:
        await s.exec(text(sql).bindparams(**params))
    await s.rollback()
    return excinfo.value


_RESTORE = (
    "UPDATE {} SET deleted_at = NULL, deleted_by = NULL, purge_at = NULL WHERE id = :id"
)


async def test_resource_frozen_walks_up_from_a_row(session, routed, workspace):
    """The one walk both halves defer to. Live content is not frozen and
    takes writes, and a new resource's first grant is written by its create
    trigger rather than asked of an ancestor. An archived project freezes its
    tasks and nothing beside it, and an archived parent does not end the walk
    for a delete; a trashed parent ends the walk for a delete, since what is
    under it is being purged, not edited."""
    user, _g, initiative, project, task = workspace
    beside = await create_project(session, initiative=initiative, owner=user)
    its_task = await create_task(session, project=beside)
    trashed = await create_project(session, initiative=initiative, owner=user)
    under_trash = await create_task(session, project=trashed)

    assert await _frozen(routed, "initiatives", initiative.id) is False
    assert await _frozen(routed, "projects", project.id) is False
    assert await _frozen(routed, "tasks", task.id) is False
    assert await _frozen(routed, "nothing_like_this", 1) is False
    assert (
        await routed.exec(text("SELECT resource_frozen('tasks', NULL::bigint)"))
    ).scalar() is False
    await routed.exec(
        text("UPDATE tasks SET title = 'fine' WHERE id = :id").bindparams(id=task.id)
    )
    await routed.commit()

    # A grant is what makes a resource reachable, so the first one is written
    # while the resource still answers to nobody: asked the way every other
    # ancestor is asked, no resource could ever be created.
    routed.add(Project(name="Fresh", initiative_id=initiative.id))
    await routed.flush()
    owners = (
        await routed.exec(
            text(
                "SELECT g.user_id FROM resource_grants g "
                "JOIN projects p ON p.id = g.resource_id "
                "WHERE g.resource_type = 'project' AND g.level = 'owner' "
                "AND p.name = 'Fresh'"
            )
        )
    ).all()
    assert [row[0] for row in owners] == [user.id]
    await routed.rollback()

    await _archive(session, project)
    assert await _frozen(routed, "projects", project.id) is True
    assert await _frozen(routed, "tasks", task.id) is True
    assert await _frozen(routed, "tasks", task.id, trashed_ok=True) is True
    assert await _frozen(routed, "tasks", its_task.id) is False

    await _trash(session, trashed, by=user.id)
    assert await _frozen(routed, "tasks", under_trash.id) is True
    assert await _frozen(routed, "tasks", under_trash.id, trashed_ok=True) is False


async def test_an_archived_project_and_what_is_under_it_take_no_writes(
    session, routed, admin_routed, workspace
):
    """A row whose parent is frozen takes no writes, and a frozen row may
    change only the columns that describe the freeze. Both ancestries of a
    move are asked about. A refused delete says so rather than removing
    nothing: DELETE has no WITH CHECK, so that half is a trigger, observable
    only as the community's administrator, who alone may purge.

    What the archive leaves alone: unsharing changes who can reach the
    project, not the project; a reader still records where they were; a
    lifecycle change to a task under it still goes through; and it can be
    unarchived."""
    user, guild, initiative, project, task = workspace
    elsewhere = await create_project(session, initiative=initiative, owner=user)
    loose = await create_task(session, project=elsewhere)
    binned = await create_task(session, project=project)
    other = await create_user(session)
    await create_guild_membership(session, user=other, guild=guild)
    grant = await create_resource_grant(session, project, user=other)
    await _trash(session, binned, by=user.id)
    await _archive(session, project)

    for s, sql, params in [
        (routed, "UPDATE tasks SET title = 'edited' WHERE id = :id", {"id": task.id}),
        (
            routed,
            "UPDATE tasks SET project_id = :dest WHERE id = :id",
            {"dest": project.id, "id": loose.id},
        ),
        (
            routed,
            "UPDATE tasks SET project_id = :dest WHERE id = :id",
            {"dest": elsewhere.id, "id": task.id},
        ),
        (admin_routed, "DELETE FROM tasks WHERE id = :id", {"id": task.id}),
        (
            routed,
            "UPDATE projects SET name = 'renamed' WHERE id = :id",
            {"id": project.id},
        ),
        # Unarchiving changes only the archive columns.
        (
            routed,
            "UPDATE projects SET archived_at = NULL, name = 'renamed' WHERE id = :id",
            {"id": project.id},
        ),
    ]:
        error = await _refused(s, sql, **params)
        assert dbapi_sqlstate(error) == FROZEN_SQLSTATE, (sql, params)

    error = await _refused(
        routed,
        "INSERT INTO tasks (project_id, title, task_status_id, position) "
        "SELECT :pid, 'new', task_status_id, 1 FROM tasks WHERE id = :id",
        pid=project.id,
        id=task.id,
    )
    assert "frozen_ancestor_insert" in str(error)
    # Sharing an archived thing is a change to it. The endpoint refuses this
    # too; the point here is that the table does.
    error = await _refused(
        routed,
        "INSERT INTO resource_grants "
        "(resource_type, resource_id, user_id, level, initiative_id, created_at) "
        "VALUES ('project', :pid, :uid, 'viewer', :iid, now())",
        pid=project.id,
        uid=user.id,
        iid=initiative.id,
    )
    assert "frozen_ancestor_insert" in str(error)

    await routed.exec(
        text("DELETE FROM resource_grants WHERE id = :id").bindparams(id=grant.id)
    )
    await routed.exec(
        text(
            "INSERT INTO personal_items"
            " (user_id, entity_type, entity_id, viewed_at, view_source)"
            " VALUES (:uid, 'project', :pid, now(), 'direct')"
        ).bindparams(uid=user.id, pid=project.id)
    )
    await routed.exec(text(_RESTORE.format("tasks")).bindparams(id=binned.id))
    await routed.commit()
    await routed.exec(
        text(
            "UPDATE projects SET archived_at = NULL, updated_at = now() WHERE id = :id"
        ).bindparams(id=project.id)
    )
    await routed.commit()


async def test_a_trashed_project_takes_no_sharing_but_is_purged_and_restored(
    session, role_session, admin_routed, routed, workspace
):
    """Sharing a trashed project is refused, asked by a member it is hidden
    from: sharing asks only for the initiative, and the lifecycle check
    refuses the grant. A purge under it still runs, and the project itself
    can be restored."""
    owner, guild, initiative, project, task = workspace
    await _trash(session, project, by=owner.id)

    bystander = await create_user(session)
    await create_guild_membership(
        session, user=bystander, guild=guild, role=CommunityRole.member
    )
    await create_initiative_member(session, initiative=initiative, user=bystander)
    await session.commit()

    s = await role_session("app_user")
    await route_as(s, user_id=bystander.id, guild_id=guild.id)
    hidden = await s.exec(
        text("SELECT count(*) FROM projects WHERE id = :id").bindparams(id=project.id)
    )
    assert hidden.one()[0] == 0, "the project is hidden from the bystander"
    error = await _refused(
        s,
        "INSERT INTO resource_grants "
        "(resource_type, resource_id, user_id, level, initiative_id, created_at) "
        "VALUES ('project', :pid, :uid, 'viewer', :iid, now())",
        pid=project.id,
        uid=bystander.id,
        iid=initiative.id,
    )
    assert "frozen_ancestor_insert" in str(error)

    result = await admin_routed.exec(
        text("DELETE FROM tasks WHERE id = :id").bindparams(id=task.id)
    )
    assert result.rowcount == 1
    await admin_routed.commit()

    await routed.exec(text(_RESTORE.format("projects")).bindparams(id=project.id))
    await routed.commit()


async def test_trashed_rows_are_out_of_sight_but_not_of_the_freeze(
    session, role_session, workspace
):
    """A trashed row is hidden from a member who did not delete it, and
    visible to whoever did and to the community's admin. The freeze reads it
    when deciding, whoever asks."""
    user, guild, initiative, _p, task = workspace
    task.deleted_at = datetime.now(UTC)
    task.deleted_by = user.id
    task.deleted_by_kind = ActorKind.member
    session.add(task)
    await session.commit()

    seen = {}
    for name, role in [
        ("deleter", None),
        ("member", CommunityRole.member),
        ("admin", CommunityRole.admin),
    ]:
        reader = user
        if role is not None:
            reader = await create_user(session)
            await create_guild_membership(session, user=reader, guild=guild, role=role)
            await create_initiative_member(session, initiative=initiative, user=reader)
        s = await role_session("app_user")
        await route_as(s, user_id=reader.id, guild_id=guild.id)
        rows = (
            await s.exec(
                text("SELECT id FROM tasks WHERE id = :id").bindparams(id=task.id)
            )
        ).all()
        seen[name] = len(rows)
        if name == "member":
            assert await _frozen(s, "tasks", task.id) is True
        await s.rollback()
    assert seen == {"deleter": 1, "member": 0, "admin": 1}


async def test_a_comment_follows_the_task_it_is_on(session, routed, workspace):
    """A comment under an archived task is still read-only: inheriting the
    archive is not being exempt from it. It carries no ``archived_at``, so
    coming out of the trash with its task has to put it back unstamped
    inside the archive. It cannot come out alone from under a trashed task.
    A reply is its writer's words: the comment it answers going to the trash
    leaves the reply writable, and a reply thrown away comes back on its
    own."""
    user, _g, initiative, project, task = workspace
    comment = await create_comment(session, user, task=task)
    await _archive(session, task)
    error = await _refused(
        routed, "UPDATE comments SET content = 'edited' WHERE id = :id", id=comment.id
    )
    assert dbapi_sqlstate(error) == FROZEN_SQLSTATE

    second = await create_task(session, project=project)
    answered = await create_comment(session, user, task=second)
    reply = await create_comment(
        session, user, task=second, parent_comment_id=answered.id
    )
    await _trash(session, answered, by=user.id)
    await routed.exec(
        text("UPDATE comments SET content = 'edited' WHERE id = :id").bindparams(
            id=reply.id
        )
    )
    await routed.commit()
    await _trash(session, reply, by=user.id)
    await routed.exec(text(_RESTORE.format("comments")).bindparams(id=reply.id))
    await routed.commit()

    stranded = await create_comment(session, user, task=second)
    await _trash(session, second, by=user.id)
    error = await _refused(routed, _RESTORE.format("comments"), id=stranded.id)
    assert dbapi_sqlstate(error) == FROZEN_SQLSTATE

    await _trash(session, initiative, by=user.id)
    # Shallowest first, the order ``restore_entity`` writes in: each level is
    # out of the trash before the one under it is written, so what the walk
    # still sees above the comment is the archive on its task.
    for table, rid in (
        ("initiatives", initiative.id),
        ("projects", project.id),
        ("tasks", task.id),
        ("comments", comment.id),
    ):
        await routed.exec(text(_RESTORE.format(table)).bindparams(id=rid))
    await routed.commit()
    still_archived = (
        await routed.exec(
            text("SELECT archived_at FROM tasks WHERE id = :id").bindparams(id=task.id)
        )
    ).scalar()
    assert still_archived is not None


async def test_a_board_restructure_moves_an_archived_task_with_its_column(
    session, routed, workspace
):
    """An archived task is read-only. The column is what changes in a
    restructure; the task keeps its stamp and follows, and the restructure
    ends with its transaction. An archived initiative then freezes
    everything under it, which is still read: reading frozen content is the
    point of keeping it."""
    _u, _g, initiative, project, task = workspace
    other = await create_task_status(session, project, name="Elsewhere")
    live = await create_task(session, project=project)
    await _archive(session, task)
    edit = "UPDATE tasks SET title = 'edited' WHERE id = :id"
    error = await _refused(routed, edit, id=task.id)
    assert dbapi_sqlstate(error) == FROZEN_SQLSTATE

    await raise_flag(routed, gucs.RESTRUCTURING)
    await routed.exec(
        text("UPDATE tasks SET task_status_id = :status WHERE id = :id").bindparams(
            status=other.id, id=task.id
        )
    )
    await routed.commit()
    error = await _refused(routed, edit, id=task.id)
    assert dbapi_sqlstate(error) == FROZEN_SQLSTATE

    assert await _frozen(routed, "tasks", live.id) is False
    await _archive(session, initiative)
    assert await _frozen(routed, "projects", project.id) is True
    assert await _frozen(routed, "tasks", live.id) is True
    rows = (
        await routed.exec(
            text("SELECT id FROM tasks WHERE id = :id").bindparams(id=live.id)
        )
    ).all()
    assert len(rows) == 1
