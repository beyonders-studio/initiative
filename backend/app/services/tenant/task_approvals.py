"""Asking people to approve a task, and their answers.

Whoever can change a task asks people to approve it, each of whom must be able
to open its project. Only the approver answers, and only whoever asked, or
whoever may change who the project is shared with, takes an approval off. The
table's guard and policies hold both (``app.db.guild_ddl``); this answers a
refusal before the database has to. That a task waiting on an approval is not
done is ``task_completion``'s.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from datetime import UTC, datetime

from fastapi import HTTPException, status
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlmodel import delete, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.messages import GuildMessages
from app.core.tools import Tool
from app.db.query import ids_in
from app.models.platform.notification import NotificationType
from app.models.platform.user import User
from app.models.tenant._mixins import ActorKind
from app.models.tenant.project import Project
from app.models.tenant.task import ApprovalAnswer, Task, TaskApproval
from app.services import notifications as notifications_service
from app.services import permissions as permissions_service
from app.services.tenant import named_people, task_completion


async def ask(
    session: AsyncSession,
    task: Task,
    user_ids: Collection[int],
    *,
    project: Project,
    asked_by: User | notifications_service.PluginAuthor,
) -> list[int]:
    """Ask ``user_ids`` to approve ``task``, beside whoever it asks already,
    and tell each. Returns who this asked: not anyone asked before. A task
    that is done waits on nobody, so asking of one is refused as moving it to
    done would be."""
    asking = list(dict.fromkeys(user_ids))
    if not asking:
        return []
    await named_people.require_readers(
        session, named_people.Governing.of(Tool.project, project), asking
    )
    now = datetime.now(UTC)
    asked = list(
        (
            await session.exec(
                pg_insert(TaskApproval)
                .values(
                    [
                        {"task_id": task.id, "user_id": user_id, "created_at": now}
                        for user_id in asking
                    ]
                )
                .on_conflict_do_nothing(index_elements=["task_id", "user_id"])
                .returning(TaskApproval.user_id)
            )
        )
        .scalars()
        .all()
    )
    if task.completed_at is not None:
        await task_completion.refuse_waiting(session, TaskApproval.task_id == task.id)
    name = await notifications_service.actor_name(session, asked_by)
    await notifications_service.notify(
        session,
        NotificationType.task_approval_requested,
        asked,
        about=("task", task.id),
        key="task.approvalRequested",
        values={"asker": name, "title": task.title},
        data={
            "task_id": task.id,
            "task_title": task.title,
            "project_id": task.project_id,
            "requested_by_name": name,
        },
        actor=asked_by,
        email_names_line=False,
    )
    return asked


async def take_off(
    session: AsyncSession,
    task: Task,
    approval_ids: Collection[int],
    *,
    project: Project,
    user_id: int | None,
) -> None:
    """Take approvals off ``task``: each by whoever asked for it, or by whoever
    may change who its project is shared with."""
    taking = (
        await session.exec(
            select(TaskApproval).where(
                TaskApproval.task_id == task.id, ids_in(TaskApproval.id, approval_ids)
            )
        )
    ).all()
    if not taking:
        return
    shares = permissions_service.allows(project, permissions_service.Action.share)
    if not shares and any(
        approval.created_by_kind != ActorKind.member or approval.created_by != user_id
        for approval in taking
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=GuildMessages.COMMUNITY_ACCESS_DENIED,
        )
    await session.exec(
        delete(TaskApproval).where(
            ids_in(TaskApproval.id, [approval.id for approval in taking])
        )
    )


async def answer(
    session: AsyncSession, task: Task, user_id: int, given: ApprovalAnswer
) -> None:
    """The approver's answer, which they may change until the task is done.
    The page offers it to nobody else, nor once the task is done."""
    mine = (
        await session.exec(
            select(TaskApproval).where(
                TaskApproval.task_id == task.id, TaskApproval.user_id == user_id
            )
        )
    ).one_or_none()
    if mine is None or task.completed_at is not None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=GuildMessages.COMMUNITY_ACCESS_DENIED,
        )
    mine.answer = given
    mine.answered_at = datetime.now(UTC)
    session.add(mine)
    await session.flush()


async def copy(
    session: AsyncSession, copies: Mapping[int, int], *, keep_asker: bool
) -> None:
    """Ask the people asked to approve each task (``{source: copy}``) to
    approve its copy too, unanswered. ``keep_asker`` keeps who asked, for the
    next task of a series; otherwise whoever makes the copy asks."""
    if not copies:
        return
    sources = (
        await session.exec(
            select(TaskApproval)
            .where(ids_in(TaskApproval.task_id, list(copies)))
            .order_by(TaskApproval.id)
        )
    ).all()
    if not sources:
        return
    now = datetime.now(UTC)
    session.add_all(
        TaskApproval(
            task_id=copies[source.task_id],
            user_id=source.user_id,
            created_at=now,
            **(
                {
                    "created_by": source.created_by,
                    "created_by_kind": source.created_by_kind,
                }
                if keep_asker
                else {}
            ),
        )
        for source in sources
    )
    await session.flush()
