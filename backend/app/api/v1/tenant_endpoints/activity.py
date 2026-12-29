"""The community's activity feed."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api import resource_access
from app.api.deps import (
    AIRequestDep,
    GuildContextDep,
    RLSSessionDep,
    get_current_active_user,
)
from app.api.refusals import AI_PROVIDER_CODES, AI_SETUP_CODES, refuses
from app.core.messages import AIMessages, KindMessages
from app.core.user_input_validators import resolve_zone
from app.models.platform.user import User
from app.schemas.ai_generation import AIStreamEvent
from app.schemas.tenant.activity import (
    ActivityFeedPage,
    ActivityQuery,
    CatchUpRequest,
)
from app.services import ai_generation
from app.services.tenant import activity_details, activity_feed

router = APIRouter()


@router.get("", response_model=ActivityFeedPage)
async def read_activity(
    session: RLSSessionDep,
    guild_context: GuildContextDep,
    query: Annotated[ActivityQuery, Query()],
) -> ActivityFeedPage:
    """What people and plug-ins changed lately in what the reader can open, one entry per
    item: the newest day first, and each day by what is recent and matters most to
    the reader."""
    entries, has_next = await activity_feed.feed(
        session,
        reader_id=guild_context.user_id,
        view=query.view,
        initiative_id=query.initiative_id,
        tool=query.tool,
        tool_id=query.tool_id,
        days_in=resolve_zone(query.tz),
        page=query.page,
        page_size=query.page_size,
    )
    return ActivityFeedPage(
        items=await activity_details.cards(
            session, entries, reader_id=guild_context.user_id
        ),
        page=query.page,
        page_size=query.page_size,
        has_next=has_next,
    )


@router.post(
    "/catch-up",
    response_class=ai_generation.AIStreamResponse,
    dependencies=[AIRequestDep],
    responses={
        200: {"model": AIStreamEvent},
        **refuses(
            {
                400: AI_SETUP_CODES,
                402: [AIMessages.NO_CREDITS],
                403: [KindMessages.NO_ACCESS, KindMessages.TOOL_NOT_ENABLED],
                404: [KindMessages.NOT_FOUND],
                429: [AIMessages.BUSY],
                502: AI_PROVIDER_CODES,
            }
        ),
    },
)
async def catch_up(
    request: CatchUpRequest,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
) -> ai_generation.AIStreamResponse:
    """What changed that the reader can see since they were last here, in the
    community or in one tool, streamed as it is written."""
    initiative_id = None
    if request.tool is not None and request.tool_id is not None:
        tool = await resource_access.load_authorized(
            session, request.tool, request.tool_id, current_user, guild_context
        )
        initiative_id = tool.initiative_id
    return ai_generation.AIStreamResponse(
        await ai_generation.catch_up(
            session,
            current_user,
            guild_context.guild_id,
            since=request.since,
            tool=request.tool,
            tool_id=request.tool_id,
            initiative_id=initiative_id,
        )
    )
