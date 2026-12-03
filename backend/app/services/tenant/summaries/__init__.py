"""A summary: one thing in full, as its reader may read it.

The summary widget's binding names one thing (``{"source": "item", "ref":
"task:12", "section": …}``). Its kind's reader (:mod:`.readers`) reads it as
the person reading, whatever the canvas it sits on runs as: the thing is
loaded and refused as its own page loads it, and the summary carries what that
page shows, less what people do there.
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from app.api import resource_access
from app.core.errors import CodedError
from app.core.messages import KindMessages
from app.core.references import parse_ref
from app.core.tools import kind_refusal
from app.db.plugin_tools import is_plugin_kind
from app.db.session import require_guild_context
from app.models.platform.user import User
from app.schemas.tenant.dashboard import DashboardWidgetData
from app.schemas.tenant.summary import SummaryRead
from app.services.tenant.summaries.parts import Asked
from app.services.tenant.summaries.readers import READERS, plugin_row

#: The built-in kinds a summary takes. Every tool has at least one but
#: dashboards, which a summary never shows.
SUMMARY_KINDS: tuple[str, ...] = tuple(READERS)


def takes(kind: str) -> bool:
    """Whether a summary may name a thing of ``kind``: a kind with a reader,
    or a tool plug-in's, which the community's tools answer for when it is
    read."""
    return kind in READERS or is_plugin_kind(kind)


async def read_summary(
    session: Any, ref: str, section: dict[str, Any] | None, user: User | None
) -> SummaryRead:
    """The summary of the thing ``ref`` names, for the reader ``session`` is
    routed as. Refused as the thing's own page refuses it."""
    parsed = parse_ref(ref)
    if parsed is None or not takes(parsed[0]):
        raise kind_refusal(ref.partition(":")[0], KindMessages.NOT_FOUND, 404)
    kind, entity_id = parsed
    context = require_guild_context(session)
    row = await resource_access.load_kind(session, kind, entity_id, user, context)
    asked = Asked(
        session=session,
        kind=kind,
        id=entity_id,
        section=section,
        user=user,
        context=context,
    )
    return await READERS.get(kind, plugin_row)(asked, row)


async def answer(
    session: Any, binding: dict[str, Any], user: User | None
) -> DashboardWidgetData:
    """A summary widget's data: its summary, or, where its reader may not
    open the thing it names, that thing, to ask for."""
    ref = binding.get("ref")
    if not isinstance(ref, str):
        return DashboardWidgetData()
    try:
        return DashboardWidgetData(
            summary=await read_summary(session, ref, binding.get("section"), user)
        )
    except (CodedError, HTTPException) as refused:
        code = refused.code if isinstance(refused, CodedError) else str(refused.detail)
        return DashboardWidgetData(
            error=code, refused=ref if refused.status_code in (403, 404) else None
        )
