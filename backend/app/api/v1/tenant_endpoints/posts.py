"""Post endpoints — an initiative's bulletin board.

Creation is gated at the initiative level (posts_enabled + create_posts);
everything after that flows from the post's resource-grant DAC
(``resource_grants`` + ``PUT /{id}/grants``), like every other tool.

Two things here are the board's own rather than the generic tool shape:

* **Order.** The default list order is the board — live pins on top, then
  newest first — rendered by ``posts_service.board_order()`` so nothing that
  shows a board can disagree about it. Passing ``sort`` opts out into the
  ordinary tool sort, which is what the guild-wide table needs.
* **Page size.** A board renders its notices, bodies and all, so the list
  returns whole posts and pages in fives rather than the hundreds every other
  tool list takes. Each body is a Lexical state the client mounts an editor
  for, and that is the cost this cap protects: the board scrolls on rather
  than paging, so a page is what it fetches ahead, not what somebody has to
  look at.
* **Pinning.** Lifting a notice above everyone else's is initiative management
  authority, not write access on the post, so ``PUT /{id}/pin`` asks for guild
  admin or an initiative manager rather than the post's own DAC. Its author
  can edit and delete it either way.
* **Publication.** A post with a ``scheduled_for`` in the future is a draft: it
  is reachable only by the people who could edit it, appears in no board, count
  or search result, and nobody has been told about it. The publication worker
  (``services/tenant/post_publication.py``) stamps ``published_at`` when its
  time comes and announces it then. Posting without a schedule stamps it here
  and announces before the commit, so the notice and the notices about it land
  together.
"""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api import resource_access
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
from app.api.refusals import (
    refuses,
)
from app.core.messages import (
    AttachmentMessages,
    CommonMessages,
    InitiativeMessages,
    KindMessages,
    PluginMessages,
    PostMessages,
    PropertyMessages,
    QueryMessages,
    SharingMessages,
    TagMessages,
    ToolLayoutMessages,
)
from app.core.search import SearchEntityType
from app.core.tools import Tool
from app.models.platform.user import User
from app.models.tenant.post import Post, board_time
from app.models.tenant.post_poll import PostPoll
from app.schemas.tenant.post import (
    PostCreate,
    PostPinUpdate,
    PostReactionSettings,
    PostRead,
    PostReaders,
    PostReadMarks,
    PostReadReceipt,
    PostUpdate,
    post_reader,
)
from app.schemas.tenant.post_poll import (
    PollOptionVoters,
    PollVoters,
    PollVoteWrite,
    PollWrite,
    poll_voter,
    serialize_poll,
)
from app.schemas.tenant.timeline import TimelineResponse
from app.schemas.tenant.tool import serialize_tool
from app.services import notifications as notifications_service
from app.services import rls as rls_service
from app.services.tenant import archive as archive_service
from app.services.tenant import attachments as attachments_service
from app.services.tenant import comments as comments_service
from app.services.tenant import (
    content_references,
    post_publication,
    required_fields,
    tool_listing,
)
from app.services.tenant import metadata as metadata_service
from app.services.tenant import post_polls as post_polls_service
from app.services.tenant import posts as posts_service
from app.services.tenant import tags as tags_service
from app.services.tenant import timeline as timeline_service
from app.services.tenant.list_conditions import (
    condition_clauses,
    condition_fields,
    read_conditions,
)
from app.services.tenant.relationships import Endpoint

#: How many notices a board hands over at once. A post carries its body and
#: the client mounts an editor per body, so this is deliberately far below the
#: 100 every other tool list defaults to — and small enough that the board can
#: fetch the next one as somebody reaches the bottom rather than making them
#: ask. The ceiling below is for the surfaces that page rather than scroll.
BOARD_PAGE_SIZE = 5
MAX_BOARD_PAGE_SIZE = 50

router = APIRouter(route_class=ActorRoute)

#: The routes an installed plug-in may call, under the posts scopes. Pinning is an
#: edit of the board, so it asks the write scope.
PostsRead = Annotated[ActorContext, Depends(plugin_scope("posts:read"))]
PostsWrite = Annotated[ActorContext, Depends(plugin_scope("posts:write"))]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _validated_poll(poll_in: PollWrite) -> PollWrite:
    """A poll, or a 422 saying why it is not one.

    How many choices there may be and how long each one is stay with the
    schema — they are shape, and an import is held to the same shape. The two
    rules here are the ones a person can trip over while typing, so each
    answers with a code the composer can put into words rather than a
    validation error nobody can read.
    """
    if poll_in.closes_at is not None and poll_in.closes_at <= datetime.now(UTC):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=PostMessages.POLL_CLOSES_IN_PAST,
        )
    choices = [option.text.strip().casefold() for option in poll_in.options]
    if len(set(choices)) != len(choices):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=PostMessages.POLL_DUPLICATE_CHOICE,
        )
    return poll_in


def _poll_of(post: Post) -> PostPoll:
    """This notice's poll, or a 404. A post without one is not an error until
    somebody asks for the poll specifically."""
    poll = post.poll
    if poll is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=PostMessages.POLL_NOT_FOUND,
        )
    return poll


async def annotate_post_rows(
    session: RLSSessionDep,
    rows: list[Post],
    *,
    user_id: int | None,
) -> None:
    """Everything a post row carries beyond its columns, one grouped query each
    for the page: its tags, properties, comment count, reactions, read state and
    poll tallies.

    An installed plug-in (``user_id`` ``None``) keeps no read markers or ballots
    and reacts to nothing, so a post it reads carries only the comment count;
    the rest stay at their empty defaults.
    """
    await tags_service.annotate_tags(session, rows)
    await metadata_service.annotate_properties(session, rows)
    await comments_service.annotate_comment_counts(session, rows, kind="post")
    if user_id is None:
        return
    await posts_service.attach_reactions(session, *rows)
    await posts_service.annotate_read_state(session, rows, user_id=user_id)
    await posts_service.annotate_read_counts(session, rows)
    await post_polls_service.annotate_poll_state(session, rows, user_id=user_id)


async def read_after_write(
    session: RLSSessionDep,
    post_id: int,
    user: User | None,
    guild_context: ActorContext,
) -> PostRead:
    """The notice a write answers with: re-read after the commit and annotated
    the way a read is — count, chips, tallies and read state.

    Registered in ``tool_lists.TOOL_LISTS`` so the shared sharing route
    (``tool_grants.py``) answers in this tool's own shape.
    """
    post = await posts_service.get_post(session, post_id, populate_existing=True)
    if not post:
        raise Tool.post.not_found()
    return await _post_read(session, post, guild_context)


async def _post_read(
    session: AsyncSession, post: Post, guild_context: ActorContext
) -> PostRead:
    """One notice as its own read answers it: annotated as a read is."""
    await annotate_post_rows(session, [post], user_id=guild_context.user_id)
    return serialize_tool(
        PostRead, post, user_id=guild_context.user_id, context=guild_context
    )


def board_conditions(
    user_id: int | None,
    *,
    context: ActorContext,
    initiative_id: int | None = None,
    search: str | None = None,
    tag_ids: list[int] | None = None,
    unread: bool = False,
    archived: bool | None = None,
) -> list:
    """Which notices this reader may see on a board — the whole rule, once.

    The feed and the timeline rail beside it are two views of one set, and a
    rail that counted a different set would offer months with nothing in them
    (or, worse, hide months that do). So the gates are built here and both
    routes take them: the guild, the feature switch, sharing and the filters
    (:func:`tool_listing.base_conditions`), the archive state, then
    publication — a notice scheduled for later is on the board only for the
    people who could edit it. The caller's own ``conditions`` are not among
    them: every list applies those itself, and the timeline applies the same.

    An installed plug-in (``user_id`` ``None``) keeps no read markers, so ``unread``
    narrows nothing for it.
    """
    conditions = tool_listing.base_conditions(
        Tool.post,
        Post,
        user_id,
        context=context,
        initiative_id=initiative_id,
        search=search,
        tag_ids=tag_ids,
    )
    conditions.append(archive_service.archive_filter_clause(Post, archived))
    if unread and user_id is not None:
        conditions.append(posts_service.unread_clause(user_id))
    return conditions


# ---------------------------------------------------------------------------
# CRUD
# ---------------------------------------------------------------------------


# Declared before /{post_id} so the literal path wins the match.
@router.get(
    "/timeline",
    response_model=TimelineResponse,
    responses=refuses(
        {
            400: [QueryMessages.INVALID_CONDITIONS],
            422: [PluginMessages.REFERENCE_UNKNOWN],
        }
    ),
)
async def get_post_timeline(
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
    initiative_id: int | None = Query(default=None),
    search: str | None = Query(default=None),
    tag_ids: list[int] | None = Query(default=None),
    conditions: str | None = Query(
        default=None, description="The feed's conditions, as it takes them."
    ),
    unread: bool = Query(default=False),
    archived: bool | None = Query(
        default=None, description=archive_service.ARCHIVED_QUERY_DESCRIPTION
    ),
    tz: str | None = Query(
        default=None,
        description=(
            "IANA zone the month boundaries are cut in, e.g. Pacific/Auckland. "
            "A month is a boundary in somebody's day, so a reader gets their "
            "own. Defaults to UTC."
        ),
    ),
) -> TimelineResponse:
    """The months this board has notices in, newest first.

    What the timeline rail is drawn from: one row per month, how many notices
    fall in it, and the instant to jump to. It takes the SAME filters the feed
    does, because the rail is a picture of the feed as it currently stands —
    with the unread filter on, a month that is fully read has nothing to offer
    and should not be a stop on the rail.

    Scoped through :func:`board_conditions`, the same gates the list applies, so
    the rail can never show a month whose notices the reader cannot open.
    """
    scope = board_conditions(
        current_user.id,
        context=guild_context,
        initiative_id=initiative_id,
        search=search,
        tag_ids=tag_ids,
        unread=unread,
        archived=archived,
    )
    scope += await condition_clauses(
        session,
        Tool.post.plural,
        condition_fields(Tool.post.plural, PostRead.model_fields),
        read_conditions(conditions),
        guild_context,
    )
    return TimelineResponse(
        buckets=await timeline_service.month_buckets(
            session, date_expr=board_time(), conditions=scope, tz=tz
        )
    )


@router.get(
    "/{post_id}",
    response_model=PostRead,
    responses=refuses(
        {
            403: [KindMessages.NO_ACCESS, KindMessages.TOOL_NOT_ENABLED],
            404: [KindMessages.NOT_FOUND],
        }
    ),
)
async def read_post(
    post_id: int,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: PostsRead,
    include_deleted: IncludeDeletedDep = False,
) -> PostRead:
    """Read one notice. A scheduled one is its writers' until it goes up; to
    anyone else it is not there (the posts read policy)."""
    post = await resource_access.load_authorized(
        session, Tool.post, post_id, current_user, guild_context
    )
    return await _post_read(session, post, guild_context)


@router.post(
    "",
    response_model=PostRead,
    status_code=status.HTTP_201_CREATED,
    responses=refuses(
        {
            400: [
                PropertyMessages.INVALID_VALUE_FOR_TYPE,
                PropertyMessages.OPTION_NOT_IN_DEFINITION,
                TagMessages.INVALID_TAG_IDS,
                ToolLayoutMessages.REQUIRED_FIELDS_MISSING,
            ],
            403: [
                KindMessages.CREATE_PERMISSION_REQUIRED,
                KindMessages.TOOL_NOT_ENABLED,
                PluginMessages.SHARING_NOT_AVAILABLE,
                PropertyMessages.SIGNER_ONLY,
            ],
            404: [
                InitiativeMessages.NOT_FOUND,
                KindMessages.NOT_FOUND,
                PropertyMessages.DEFINITION_NOT_FOUND,
            ],
            422: [
                CommonMessages.PERSON_CANNOT_READ,
                CommonMessages.RESERVED_SIGIL_IN_NAME,
                KindMessages.GRANTEE_LACKS_ACCESS,
                PluginMessages.REFERENCE_UNKNOWN,
                PostMessages.BODY_TOO_LONG,
                PostMessages.POLL_CLOSES_IN_PAST,
                PostMessages.POLL_DUPLICATE_CHOICE,
                SharingMessages.PLUGIN_INSTALL_GRANT_NOT_SET_HERE,
            ],
            507: [
                AttachmentMessages.POOL_STORAGE_FULL,
                AttachmentMessages.STORAGE_QUOTA_EXCEEDED,
            ],
        }
    ),
)
async def create_post(
    post_in: PostCreate,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: PostsWrite,
) -> PostRead:
    """Post a notice to an initiative's board.

    It takes the initiative's permission to make posts, or an administrator. Whoever
    writes it owns it.
    """
    resource_access.refuse_plugin_sharing(guild_context, post_in, "grants")
    initiative = await resource_access.prepare_create(
        session, Tool.post, post_in.initiative_id, current_user, guild_context
    )

    now = datetime.now(UTC)
    # A schedule in the past is somebody asking for it now, which is what an
    # omitted one means too — so both take the same branch rather than one of
    # them being an error.
    scheduled = (
        post_in.scheduled_for
        if post_in.scheduled_for is not None and post_in.scheduled_for > now
        else None
    )
    post = Post(
        initiative_id=initiative.id,
        name=post_in.name.strip(),
        body=post_publication.validated_body(post_in.body),
        scheduled_for=scheduled,
        published_at=None if scheduled else now,
    )
    session.add(post)
    await session.flush()
    await metadata_service.write_on_create(session, post, post_in.properties)

    await resource_access.grant_initial_sharing(
        session,
        guild_context,
        Tool.post,
        user=current_user,
        resource_id=post.id,
        initiative_id=initiative.id,
        payload=post_in,
        grants=post_in.grants,
    )

    # What the new body points at becomes `references` edges.
    await content_references.sync_for_entity(
        session,
        Endpoint(SearchEntityType.post, post.id),
        body=post.body,
        author_id=guild_context.user_id,
    )
    await attachments_service.claim_uploads(session, post)

    if post_in.tag_ids:
        await tags_service.set_entity_tags(
            session,
            tags_service.TOOL_TAG_LINKS[Tool.post],
            guild_id=guild_context.guild_id,
            entity_id=post.id,
            tag_ids=post_in.tag_ids,
        )

    if post_in.poll is not None:
        session.add(post_polls_service.write_poll(post, _validated_poll(post_in.poll)))
    await required_fields.refuse_missing(session, guild_context, post)

    if post.published_at is not None:
        author = await notifications_service.author_of(
            session, guild_context, current_user
        )
        await post_publication.announce_written(session, post, author)

    await session.commit()
    return await read_after_write(session, post.id, current_user, guild_context)


@router.patch(
    "/{post_id}",
    response_model=PostRead,
    responses=refuses(
        {
            403: [
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [KindMessages.NOT_FOUND],
            409: [PostMessages.ALREADY_PUBLISHED],
            422: [
                CommonMessages.RESERVED_SIGIL_IN_NAME,
                PluginMessages.REFERENCE_UNKNOWN,
                PostMessages.BODY_TOO_LONG,
            ],
            507: [
                AttachmentMessages.POOL_STORAGE_FULL,
                AttachmentMessages.STORAGE_QUOTA_EXCEEDED,
            ],
        }
    ),
)
async def update_post(
    post_id: int,
    post_in: PostUpdate,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: PostsWrite,
) -> PostRead:
    """Edit a notice — its headline, its body, or a schedule not yet reached.
    Requires write access.

    ``scheduled_for`` moves a pending schedule; sending it as ``null`` publishes
    the draft immediately, which is how "post it now" is expressed. Sending it
    at all on a notice that is already up is a 409: publication is not
    reversible, because the people it was announced to have already been told.

    Pinning is deliberately not here: it is a different authority, and lives on
    its own route below.
    """
    post = await resource_access.load_authorized(
        session,
        Tool.post,
        post_id,
        current_user,
        guild_context,
        access="write",
    )
    await post_publication.update_post(
        session, post, post_in, user=current_user, context=guild_context
    )
    await session.commit()
    return await read_after_write(session, post.id, current_user, guild_context)


@router.put(
    "/{post_id}/pin",
    response_model=PostRead,
    responses=refuses(
        {
            403: [
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
                PostMessages.PIN_MANAGER_REQUIRED,
            ],
            404: [KindMessages.NOT_FOUND],
            422: [PostMessages.PIN_EXPIRY_IN_PAST],
        }
    ),
)
async def set_post_pin(
    post_id: int,
    pin_in: PostPinUpdate,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: PostsWrite,
) -> PostRead:
    """Pin a notice to the top of the board, or take it back down.

    It takes an administrator or a manager of the initiative who can read the post,
    since a pin puts one notice above everyone else's. An installed plug-in manages no
    initiative, so it pins the notices it may write.

    ``expires_at`` ends the pin on its own: the notice goes back to its place in the
    feed. Sending ``pinned`` on a live pin changes only the expiry and keeps its time
    and author.
    """
    post = await resource_access.load_authorized(
        session,
        Tool.post,
        post_id,
        current_user,
        guild_context,
        access="read" if current_user is not None else "write",
    )
    if current_user is not None and not guild_context.is_admin:
        is_manager = await rls_service.is_initiative_manager(
            session, initiative_id=post.initiative_id
        )
        if not is_manager:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=PostMessages.PIN_MANAGER_REQUIRED,
            )

    now = datetime.now(UTC)
    if pin_in.pinned:
        if pin_in.expires_at is not None and pin_in.expires_at <= now:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=PostMessages.PIN_EXPIRY_IN_PAST,
            )
        # Pinning something already pinned is a change to the expiry, not a new
        # pin: keep who pinned it and when, so putting an end date on a
        # three-day-old pin does not vault it over the pins made since.
        if not post.is_pinned_now(now):
            post.pinned_at = now
            post.pinned_by = guild_context.user_id
        post.pin_expires_at = pin_in.expires_at
    else:
        post.pinned_at = None
        post.pinned_by = None
        post.pin_expires_at = None

    post.updated_at = now
    session.add(post)
    await session.commit()
    return await read_after_write(session, post.id, current_user, guild_context)


# ---------------------------------------------------------------------------
# Sharing (resource grants)
# ---------------------------------------------------------------------------


@router.put(
    "/{post_id}/reactions",
    response_model=PostReactionSettings,
    responses=refuses(
        {
            403: [
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [KindMessages.NOT_FOUND],
        }
    ),
)
async def set_post_reaction_settings(
    post_id: int,
    settings_in: PostReactionSettings,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
) -> PostReactionSettings:
    """Turn reactions on a notice on or off.

    The counterpart to the generic comment switch, and it asks the same level:
    write access on the post, which is what putting the notice up took. There
    is no generic route for it because a post is the only thing that takes
    reactions of its own — everywhere else they hang off a comment, and that
    thread's own switch already answers.

    Turning it off keeps the reactions already there, the same way turning a
    thread off keeps its comments: the board stops showing the bar and the API
    stops serving or adding to it until the switch goes back on.
    """
    post = await resource_access.load_authorized(
        session, Tool.post, post_id, current_user, guild_context, access="write"
    )
    post.reactions_enabled = settings_in.reactions_enabled
    post.updated_at = datetime.now(UTC)
    session.add(post)
    await session.commit()
    return PostReactionSettings(reactions_enabled=post.reactions_enabled)


# ---------------------------------------------------------------------------
# Read receipts
# ---------------------------------------------------------------------------


@router.post("/read", status_code=status.HTTP_200_OK, response_model=PostReadReceipt)
async def mark_posts_read(
    body: PostReadMarks,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
) -> PostReadReceipt:
    """Record that the caller has read these notices.

    A batch, because the board marks a notice read once it has been on screen
    and a page is twenty of them — one request per card would be twenty
    requests per scroll. Idempotent: sending the same page again inserts
    nothing and answers the same way.

    A receipt is recorded for the notices among these the caller can see, and
    the service applies the board's own sharing and publication conditions to
    decide which those are.
    """
    marked = await posts_service.mark_read(
        session,
        body.post_ids,
        user_id=current_user.id,
    )
    await session.commit()
    return PostReadReceipt(marked=marked)


@router.delete(
    "/{post_id}/read",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=refuses(
        {
            403: [KindMessages.NO_ACCESS, KindMessages.TOOL_NOT_ENABLED],
            404: [KindMessages.NOT_FOUND],
        }
    ),
)
async def mark_post_unread(
    post_id: int,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
) -> None:
    """Put one notice back to unread for the caller.

    Read access, not write: this is the reader's own state, and it says nothing
    about the notice. Silent when there was no receipt — asking for a state a
    thing is already in is not an error.
    """
    await resource_access.load_authorized(
        session, Tool.post, post_id, current_user, guild_context
    )
    await posts_service.mark_unread(session, post_id, user_id=current_user.id)
    await session.commit()


@router.get(
    "/{post_id}/reads",
    response_model=PostReaders,
    responses=refuses(
        {
            403: [KindMessages.NO_ACCESS, KindMessages.TOOL_NOT_ENABLED],
            404: [KindMessages.NOT_FOUND],
        }
    ),
)
async def list_post_readers(
    post_id: int,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
) -> PostReaders:
    """Who has read this notice, and who it is still waiting on.

    Offered to anyone who can read the post rather than only its author: a
    board is where things are said out loud, and whether a notice landed is the
    point of saying it there. What it discloses is bounded by the sharing —
    the roster is the people the notice went to, who already know of each other
    through the initiative they share.
    """
    post = await resource_access.load_authorized(
        session, Tool.post, post_id, current_user, guild_context
    )
    receipts, waiting_ids = await posts_service.list_readers(session, post)
    waiting = await posts_service.load_member_profiles(session, waiting_ids)
    return PostReaders(
        read=[
            post_reader(receipt.reader, read_at=receipt.read_at)
            for receipt in receipts
            if receipt.reader is not None
        ],
        unread=[post_reader(profile) for profile in waiting],
    )


# ---------------------------------------------------------------------------
# Polls
# ---------------------------------------------------------------------------


@router.put(
    "/{post_id}/poll",
    response_model=PostRead,
    responses=refuses(
        {
            403: [
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [KindMessages.NOT_FOUND],
            409: [
                PostMessages.POLL_ANONYMITY_LOCKED,
                PostMessages.POLL_HAS_VOTES,
                PostMessages.POLL_MULTIPLE_LOCKED,
            ],
            422: [PostMessages.POLL_CLOSES_IN_PAST, PostMessages.POLL_DUPLICATE_CHOICE],
        }
    ),
)
async def set_post_poll(
    post_id: int,
    poll_in: PollWrite,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
) -> PostRead:
    """Give a notice its question, or rewrite the one it has.

    Write access, the same as the body: a poll is part of what the notice says.
    One route rather than a create and an update, because a poll is written and
    read as a whole — "the third choice" only means anything beside the other
    two.

    Three things are refused once somebody has answered, and each protects a
    vote already cast rather than the author's convenience:

    * **Changing the choices.** A ballot cast for "Tuesday" must not silently
      become a ballot for whatever took third place. The question, the close
      time and the switches below stay editable.
    * **Switching anonymity off.** People answered on the understanding that
      their names were not attached, and that cannot be revoked afterwards.
    * **Switching multiple choice off.** Somebody who ticked three answers
      would otherwise be left holding three ballots on a poll that takes one,
      and the roster would list one voter under several choices.

    Both switches can always be turned *on* — each only ever tightens what
    happens next, and neither rewrites an answer already given.

    The poll's row is taken before any of that is asked and held until the edit
    commits, so "has anybody answered?" and the write that acts on the answer
    are one step.
    """
    post = await resource_access.load_authorized(
        session, Tool.post, post_id, current_user, guild_context, access="write"
    )
    data = _validated_poll(poll_in)
    existing = post.poll
    if existing is not None:
        await post_polls_service.lock_poll(
            session, existing, guild_id=guild_context.guild_id
        )
        if await post_polls_service.has_votes(session, existing):
            if not post_polls_service.options_match(existing, data):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=PostMessages.POLL_HAS_VOTES,
                )
            if existing.is_anonymous and not data.is_anonymous:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=PostMessages.POLL_ANONYMITY_LOCKED,
                )
            if existing.allows_multiple and not data.allows_multiple:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=PostMessages.POLL_MULTIPLE_LOCKED,
                )
    session.add(post_polls_service.write_poll(post, data, poll=existing))
    post.updated_at = datetime.now(UTC)
    session.add(post)
    await session.commit()
    return await read_after_write(session, post_id, current_user, guild_context)


@router.delete(
    "/{post_id}/poll",
    response_model=PostRead,
    responses=refuses(
        {
            403: [
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [KindMessages.NOT_FOUND, PostMessages.POLL_NOT_FOUND],
        }
    ),
)
async def delete_post_poll(
    post_id: int,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
) -> PostRead:
    """Take the question off a notice.

    Write access, and it takes the answers with it — which is why it is a
    deliberate act on its own route rather than a side effect of an edit. The
    notice itself stays; only the question goes.
    """
    post = await resource_access.load_authorized(
        session, Tool.post, post_id, current_user, guild_context, access="write"
    )
    poll = _poll_of(post)
    await session.delete(poll)
    post.poll = None
    post.updated_at = datetime.now(UTC)
    session.add(post)
    await session.commit()
    return await read_after_write(session, post_id, current_user, guild_context)


@router.put(
    "/{post_id}/poll/vote",
    response_model=PostRead,
    responses=refuses(
        {
            403: [KindMessages.NO_ACCESS, KindMessages.TOOL_NOT_ENABLED],
            404: [KindMessages.NOT_FOUND, PostMessages.POLL_NOT_FOUND],
            409: [PostMessages.POLL_CLOSED, PostMessages.POLL_NOT_PUBLISHED],
            422: [PostMessages.POLL_OPTION_UNKNOWN, PostMessages.POLL_SINGLE_CHOICE],
        }
    ),
)
async def vote_on_post_poll(
    post_id: int,
    vote_in: PollVoteWrite,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
) -> PostRead:
    """Answer a notice's question.

    Read access — answering is a reader's gesture, like reacting, not an edit
    of the notice. A PUT rather than a POST because a ballot is replaced rather
    than added to: sending it again is changing your mind, and sending it twice
    leaves the same answer.

    Answers the whole post, so a card that has just voted re-renders from one
    response with the new tallies in it.
    """
    post = await resource_access.load_authorized(
        session, Tool.post, post_id, current_user, guild_context
    )
    if not post.is_published:
        # A draft reaches only the people who could edit it, and a question
        # nobody has been asked yet has no answers to collect.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=PostMessages.POLL_NOT_PUBLISHED,
        )
    poll = _poll_of(post)
    # Takes the poll's row and asks whether it still takes votes in one
    # statement, against the wall clock at that moment. The row is held until
    # this ballot commits, so one voter's ballots are written one after another
    # and each is measured by the deadline in force as it lands.
    if not await post_polls_service.lock_open_poll(
        session, poll, guild_id=guild_context.guild_id
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=PostMessages.POLL_CLOSED,
        )
    if not poll.allows_multiple and len(vote_in.option_ids) > 1:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=PostMessages.POLL_SINGLE_CHOICE,
        )
    known = {option.id for option in poll.options or []}
    if not set(vote_in.option_ids) <= known:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=PostMessages.POLL_OPTION_UNKNOWN,
        )
    await post_polls_service.cast_vote(
        session, poll, user_id=current_user.id, option_ids=vote_in.option_ids
    )
    await session.commit()
    return await read_after_write(session, post_id, current_user, guild_context)


@router.delete(
    "/{post_id}/poll/vote",
    response_model=PostRead,
    responses=refuses(
        {
            403: [KindMessages.NO_ACCESS, KindMessages.TOOL_NOT_ENABLED],
            404: [KindMessages.NOT_FOUND, PostMessages.POLL_NOT_FOUND],
            409: [PostMessages.POLL_CLOSED],
        }
    ),
)
async def retract_post_poll_vote(
    post_id: int,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
) -> PostRead:
    """Take back this reader's answer.

    Allowed while the poll is open, for the same reason changing it is: until
    voting stops, an answer is what somebody currently thinks. Silent when
    there was none.
    """
    post = await resource_access.load_authorized(
        session, Tool.post, post_id, current_user, guild_context
    )
    poll = _poll_of(post)
    if not await post_polls_service.lock_open_poll(
        session, poll, guild_id=guild_context.guild_id
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=PostMessages.POLL_CLOSED,
        )
    await post_polls_service.retract_vote(session, poll, user_id=current_user.id)
    await session.commit()
    return await read_after_write(session, post_id, current_user, guild_context)


@router.get(
    "/{post_id}/poll/voters",
    response_model=PollVoters,
    responses=refuses(
        {
            403: [
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                PostMessages.POLL_IS_ANONYMOUS,
                PostMessages.POLL_RESULTS_HIDDEN,
            ],
            404: [KindMessages.NOT_FOUND, PostMessages.POLL_NOT_FOUND],
        }
    ),
)
async def list_post_poll_voters(
    post_id: int,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
) -> PollVoters:
    """Who chose what, and who has not answered.

    Offered to anyone who can read the notice, like its read roster: the people
    named are the people it went to, who already know of each other through the
    initiative they share.

    Refused in the two cases where the poll itself says not to — an anonymous
    poll, which has no roster by design, and one whose results are still
    withheld from this reader.
    """
    post = await resource_access.load_authorized(
        session, Tool.post, post_id, current_user, guild_context
    )
    poll = _poll_of(post)
    if poll.is_anonymous:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=PostMessages.POLL_IS_ANONYMOUS,
        )
    await post_polls_service.annotate_poll_state(
        session, [post], user_id=current_user.id
    )
    if not serialize_poll(poll).results_visible:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=PostMessages.POLL_RESULTS_HIDDEN,
        )
    by_option, waiting_ids = await post_polls_service.list_voters(session, post, poll)
    waiting = await posts_service.load_member_profiles(session, waiting_ids)
    return PollVoters(
        options=[
            PollOptionVoters(
                option_id=option.id,
                voters=[
                    poll_voter(profile) for profile in by_option.get(option.id, [])
                ],
            )
            for option in sorted(poll.options or [], key=lambda o: (o.position, o.id))
        ],
        not_voted=[poll_voter(profile) for profile in waiting],
    )
