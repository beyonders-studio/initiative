"""AI work on text a member sends, mounted under ``/c/{community_id}/ai``.

Work on something in the community — a task, a file, a page — is a route of
that thing. These take only the text in the request, and read nothing else of
the community's: a dashboard query is written from the shape of its datasets,
never their rows. The text is from an initiative AI has to reach, or from the
community's own content.
"""

from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import (
    AIRequestDep,
    GuildContextDep,
    RLSSessionDep,
    get_current_active_user,
)
from app.api.refusals import AI_PROVIDER_CODES, AI_SETUP_CODES, refuses
from app.core.messages import AIMessages, InitiativeMessages
from app.models.platform.user import User
from app.schemas.ai_generation import (
    AIQueryRequest,
    AIQueryResponse,
    AIStreamEvent,
    AIWriteRequest,
)
from app.services import ai_generation

router = APIRouter(dependencies=[AIRequestDep])


@router.post(
    "/write",
    response_class=ai_generation.AIStreamResponse,
    responses={
        200: {"model": AIStreamEvent},
        **refuses(
            {
                400: [*AI_SETUP_CODES, AIMessages.SELECTION_TOO_LONG],
                402: [AIMessages.NO_CREDITS],
                404: [InitiativeMessages.NOT_FOUND],
                429: [AIMessages.BUSY],
                502: AI_PROVIDER_CODES,
            }
        ),
    },
)
async def write_with_ai(
    request: AIWriteRequest,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
) -> ai_generation.AIStreamResponse:
    """Writing help for a selection in a document, streamed as it is
    written: rewritten, shortened, corrected, translated, or written on from."""
    await ai_generation.require_reach(session, guild_context, request.initiative_id)
    return ai_generation.AIStreamResponse(
        await ai_generation.write(
            session, current_user, guild_context.guild_id, request
        )
    )


@router.post(
    "/query",
    response_model=AIQueryResponse,
    responses=refuses(
        {
            400: AI_SETUP_CODES,
            402: [AIMessages.NO_CREDITS],
            404: [InitiativeMessages.NOT_FOUND],
            429: [AIMessages.BUSY],
            502: AI_PROVIDER_CODES,
        }
    ),
)
async def write_query_with_ai(
    request: AIQueryRequest,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
) -> AIQueryResponse:
    """A dashboard widget's statement, written from what it should show and
    checked as the widget's own check would check it."""
    await ai_generation.require_reach(session, guild_context, request.initiative_id)
    return AIQueryResponse(
        sql=await ai_generation.write_query(
            session, current_user, guild_context.guild_id, request
        )
    )
