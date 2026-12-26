"""Unified resource-grants endpoint — set sharing on many resources at once.

Every tool's row, a built-in tool's or a tool plug-in's, replaces its sharing
the same way through ``resource_access.set_resource_grants``. This router
exposes that one flow in bulk so the client can share/unshare a multi-selection in a single request
instead of one PUT per item.

Bulk is **best-effort per item** (the caller only ever selects things it can
manage, so a stray unmanageable/deleted item shouldn't fail the batch): each item
is authorized independently and reported as ``ok`` / ``forbidden`` / ``not_found``
in the response, while the others still apply.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status

from app.api import resource_access
from app.api.deps import (
    GuildContextDep,
    RLSSessionDep,
    get_current_active_user,
)
from app.api.refusals import refuses
from app.core.errors import CodedError
from app.core.messages import KindMessages, PluginMessages, SharingMessages
from app.core.tools import Tool
from app.db.session import routed_tools
from app.models.platform.user import User
from app.schemas.kinds import require_kind
from app.schemas.tenant.resource_grant import (
    ResourceGrantBulkItemResult,
    ResourceGrantBulkRequest,
    ResourceGrantBulkResponse,
)
from app.services.content_sockets import resource_room, sockets

router = APIRouter()


def _outcome_for(status_code: int) -> str | None:
    """Map a per-item HTTPException to its result status. 404 → not_found; any
    other client error (403 no-access, 400 archived, feature-disabled, …) →
    forbidden (skipped, with the code in ``detail``). Server errors (5xx) return
    None so they propagate and fail the whole request — those are bugs, not
    "this item was skipped"."""
    if status_code == status.HTTP_404_NOT_FOUND:
        return "not_found"
    if 400 <= status_code < 500:
        return "forbidden"
    return None


@router.put(
    "/bulk",
    response_model=ResourceGrantBulkResponse,
    responses=refuses(
        {
            403: [
                KindMessages.CREATE_PERMISSION_REQUIRED,
                KindMessages.GRANT_CANNOT_MANAGE_MEMBERS,
                KindMessages.NO_ACCESS,
                KindMessages.OWNER_REQUIRED,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
                PluginMessages.SCOPE_REQUIRED,
                PluginMessages.SHARING_NOT_AVAILABLE,
            ],
            422: [
                KindMessages.GRANTEE_LACKS_ACCESS,
                PluginMessages.REFERENCE_UNKNOWN,
                SharingMessages.PLUGIN_INSTALL_GRANT_NOT_SET_HERE,
            ],
        }
    ),
)
async def bulk_set_resource_grants(
    payload: ResourceGrantBulkRequest,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
) -> ResourceGrantBulkResponse:
    """Replace sharing on each listed resource (owner always preserved). Items the
    caller can't manage or that don't exist are skipped and reported; the rest
    apply. Each successful item commits independently — a later skip never rolls
    back an earlier success (authorization is checked before any write, so a skip
    leaves the transaction clean)."""
    results: list[ResourceGrantBulkItemResult] = []
    tools = routed_tools(session)
    for item in payload.items:
        try:
            kind = require_kind(tools, item.resource_type, Tool, items=False)
            await resource_access.set_resource_grants(
                session,
                kind,
                item.resource_id,
                current_user,
                guild_context,
                item.grants,
                note=(payload.note or "").strip() or None,
            )
            # As a single replace does: whoever the new sharing leaves out is
            # closed now, and whoever stays is told to refetch.
            await sockets.recheck_room(
                resource_room(guild_context.guild_id, kind, item.resource_id)
            )
            sockets.signal(
                guild_context.guild_id,
                tools.by_kind[kind],
                item.resource_id,
                "permissions_changed",
            )
            results.append(
                ResourceGrantBulkItemResult(
                    resource_type=kind,
                    resource_id=item.resource_id,
                    status="ok",
                )
            )
        except (HTTPException, CodedError) as exc:
            outcome = _outcome_for(exc.status_code)
            if outcome is None:
                raise
            detail = exc.code if isinstance(exc, CodedError) else exc.detail
            results.append(
                ResourceGrantBulkItemResult(
                    resource_type=item.resource_type,
                    resource_id=item.resource_id,
                    status=outcome,
                    detail=detail if isinstance(detail, str) else None,
                )
            )
    return ResourceGrantBulkResponse(results=results)
