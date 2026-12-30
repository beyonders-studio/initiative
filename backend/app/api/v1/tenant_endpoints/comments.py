from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, status

from app.api.actor_route import ActorRoute
from app.api.deps import (
    ActorContext,
    ActorSessionDep,
    ActorUserDep,
    GuildContextDep,
    IncludeDeletedDep,
    RLSSessionDep,
    get_current_active_user,
    plugin_scope,
)
from app.api.refusals import refuses
from app.core.messages import (
    AttachmentMessages,
    CommentMessages,
    KindMessages,
    PluginMessages,
)
from app.models.platform.user import User
from app.models.tenant.comment import CommentAudience
from app.schemas.query import ItemList
from app.schemas.tenant.comment import (
    CommentCreate,
    CommentListResponse,
    CommentRead,
    CommentUpdate,
    RecentActivityEntry,
)
from app.services import notifications as notifications_service
from app.services.tenant import attachments as attachments_service
from app.services.tenant import comments as comments_service

router = APIRouter(route_class=ActorRoute)
#: The routes an installed plug-in may call, under the comments scopes.
CommentsRead = Annotated[ActorContext, Depends(plugin_scope("comments:read"))]
CommentsWrite = Annotated[ActorContext, Depends(plugin_scope("comments:write"))]


@router.post(
    "",
    response_model=CommentRead,
    status_code=status.HTTP_201_CREATED,
    responses=refuses(
        {
            400: [
                CommentMessages.AUDIENCE_MISMATCH,
                CommentMessages.NOT_ON_A_SUGGESTION,
                CommentMessages.NOT_SAID_TO_A_FILER,
                CommentMessages.PARENT_MISMATCH,
                CommentMessages.QUOTE_NOT_ALLOWED,
            ],
            403: [
                CommentMessages.COMMENTS_DISABLED,
                CommentMessages.LOCKED,
                CommentMessages.PERMISSION_DENIED,
                KindMessages.TOOL_NOT_ENABLED,
            ],
            404: [CommentMessages.PARENT_NOT_FOUND, KindMessages.NOT_FOUND],
            422: [PluginMessages.REFERENCE_UNKNOWN],
            507: [
                AttachmentMessages.POOL_STORAGE_FULL,
                AttachmentMessages.STORAGE_QUOTA_EXCEEDED,
            ],
        }
    ),
)
async def create_comment(
    comment_in: CommentCreate,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: CommentsWrite,
) -> CommentRead:
    """Comment on something, or answer a comment by naming it in
    ``parent_comment_id``."""
    # An installed plug-in posts as itself: the comment names no author, and the
    # notices it sends name the plug-in.
    author = await notifications_service.author_of(session, guild_context, current_user)
    comment = await comments_service.create_comment(
        session,
        author=author,
        guild_id=guild_context.guild_id,
        content=comment_in.content,
        parent_comment_id=comment_in.parent_comment_id,
        audience=comment_in.audience,
        suggestion_id=comment_in.suggestion_id,
        quote=comment_in.quote,
        subject=(comment_in.subject_type, comment_in.subject_id),
    )

    await session.commit()
    response = comments_service.serialize_comment(
        comment, viewer_id=guild_context.user_id
    )
    return response


@router.get("/recent", response_model=ItemList[RecentActivityEntry])
async def recent_comments(
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
    limit: int = Query(default=10, ge=1, le=50),
) -> ItemList[RecentActivityEntry]:
    """Return the most recent comments across the community.

    Only returns comments on parents the current user has DAC permission to
    view (direct user permission or role-based). Initiative-level filtering is
    handled by RLS on the joined parent tables.
    """
    return ItemList(
        items=await comments_service.recent_activity(
            session, viewer_id=current_user.id, limit=limit
        )
    )


@router.get(
    "",
    response_model=CommentListResponse,
    responses=refuses(
        {
            400: [CommentMessages.NOT_ON_A_SUGGESTION],
            403: [
                CommentMessages.COMMENTS_DISABLED,
                CommentMessages.PERMISSION_DENIED,
                KindMessages.TOOL_NOT_ENABLED,
            ],
            404: [KindMessages.NOT_FOUND],
        }
    ),
)
async def list_comments(
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: CommentsRead,
    subject_type: Annotated[str, Query(description="The kind of thing they are on.")],
    subject_id: Annotated[int, Query(gt=0, description="Which one.")],
    limit: int = Query(default=20, ge=1, le=100),
    cursor: str | None = Query(default=None),
    audience: Annotated[
        Literal[CommentAudience.members, CommentAudience.editors],
        Query(description="Whose thread: everyone's, or the editors' own."),
    ] = CommentAudience.members,
) -> CommentListResponse:
    """One page of the thread on one subject: ``limit`` conversations, newest
    first, each with every reply under it. Follow ``next_cursor`` for older
    conversations. ``audience`` ``editors`` reads the conversations on the
    document's suggestions and selected words instead, each naming what it is
    about: its editors' alone."""
    page = await comments_service.list_comments(
        session,
        user=current_user,
        guild_id=guild_context.guild_id,
        subject=(subject_type, subject_id),
        limit=limit,
        cursor=cursor,
        audience=audience,
    )

    return CommentListResponse(
        comments=[
            comments_service.serialize_comment(comment, viewer_id=guild_context.user_id)
            for comment in page.comments
        ],
        next_cursor=page.next_cursor,
        locked=page.locked,
        can_moderate=page.can_moderate,
    )


@router.get(
    "/{comment_id}",
    response_model=CommentRead,
    responses=refuses(
        {
            403: [
                CommentMessages.COMMENTS_DISABLED,
                CommentMessages.PERMISSION_DENIED,
                KindMessages.TOOL_NOT_ENABLED,
            ],
            404: [CommentMessages.NOT_FOUND, KindMessages.NOT_FOUND],
        }
    ),
)
async def read_comment(
    comment_id: int,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: CommentsRead,
    include_deleted: IncludeDeletedDep = False,
) -> CommentRead:
    """One comment by id — the read-back for a ``comments.*`` event."""
    comment = await comments_service.get_comment(
        session,
        comment_id=comment_id,
        user=current_user,
        guild_id=guild_context.guild_id,
    )
    return comments_service.serialize_comment(comment, viewer_id=guild_context.user_id)


@router.patch(
    "/{comment_id}",
    response_model=CommentRead,
    responses=refuses(
        {
            400: [
                CommentMessages.NOT_ON_A_SUGGESTION,
                CommentMessages.NOT_RESOLVABLE,
                CommentMessages.REMOVED,
            ],
            403: [
                CommentMessages.AUTHOR_ONLY_EDIT,
                CommentMessages.COMMENTS_DISABLED,
                CommentMessages.LOCKED,
                CommentMessages.PERMISSION_DENIED,
                KindMessages.TOOL_NOT_ENABLED,
            ],
            404: [CommentMessages.NOT_FOUND, KindMessages.NOT_FOUND],
            422: [PluginMessages.REFERENCE_UNKNOWN],
            507: [
                AttachmentMessages.POOL_STORAGE_FULL,
                AttachmentMessages.STORAGE_QUOTA_EXCEEDED,
            ],
        }
    ),
)
async def update_comment(
    comment_id: int,
    comment_in: CommentUpdate,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
) -> CommentRead:
    """Change what a comment says, which only its author can, or resolve or
    reopen the conversation on selected words it started, which anyone who can
    edit the document can."""
    comment, let_go = await comments_service.update_comment(
        session,
        comment_id=comment_id,
        user=current_user,
        guild_id=guild_context.guild_id,
        content=comment_in.content,
        resolved=comment_in.resolved,
    )
    # Note: Content validation (empty string) is handled by Pydantic schema (422).

    # No refresh here: the service already flushed the edit and loaded the
    # author, and a bare refresh() expires every attribute including that
    # relationship — serializing would then lazy-load it mid-request.
    await session.commit()
    # A picture taken out of the comment goes once the edit has landed.
    released_images = await attachments_service.release_unshown(
        guild_context.guild_id, let_go, pasted_only=True
    )
    attachments_service.delete_blobs(guild_context.guild_id, released_images)
    response = comments_service.serialize_comment(comment, viewer_id=current_user.id)
    return response


@router.delete(
    "/{comment_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=refuses(
        {
            400: [CommentMessages.REMOVED],
            403: [
                CommentMessages.AUTHOR_ONLY_DELETE,
                CommentMessages.COMMENTS_DISABLED,
                CommentMessages.PERMISSION_DENIED,
                KindMessages.TOOL_NOT_ENABLED,
            ],
            404: [CommentMessages.NOT_FOUND, KindMessages.NOT_FOUND],
        }
    ),
)
async def delete_comment(
    comment_id: int,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
) -> None:
    """Delete a comment. Only its author can; the replies to it stay."""
    await comments_service.delete_comment(
        session,
        comment_id=comment_id,
        user=current_user,
        guild_id=guild_context.guild_id,
    )

    await session.commit()
