"""The community's entry form: what somebody answers on joining.

Set by holders of the ``members`` surface, beside how people join. A member
who joined after it was set has a window to answer it, and is removed when it
passes unanswered (``app.services.tenant.entry_forms``).
"""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlmodel import select

from app.api.deps import GuildContextDep, RLSSessionDep, require_surface
from app.core.messages import FormMessages
from app.db.guild_standing import GuildContext
from app.models.platform.guild import AdminSurface
from app.models.tenant.guild_setting import GuildSetting
from app.schemas.tenant.form import EntryFormOwed, EntryFormRead, EntryFormUpdate
from app.services.tenant import entry_forms as entry_forms_service
from app.services.tenant import forms as forms_service

router = APIRouter()

MembersWrite = Annotated[
    GuildContext, Depends(require_surface(AdminSurface.members, write=True))
]


async def _settings(session: RLSSessionDep) -> GuildSetting:
    """The community's settings row, which every community is made with; its
    defaults where one is missing."""
    return (await session.exec(select(GuildSetting))).first() or GuildSetting()


async def _read(
    session: RLSSessionDep, settings: GuildSetting, context: GuildContext
) -> EntryFormRead:
    owed = (
        await entry_forms_service.owed_by(session, context.guild_id, context.user_id)
        if context.user_id is not None
        else None
    )
    return EntryFormRead(
        form_id=settings.entry_form_id,
        window_hours=settings.entry_form_window_hours,
        set_at=settings.entry_form_set_at,
        owed=EntryFormOwed(form_id=owed[0], due_at=owed[1]) if owed else None,
    )


@router.get("/", response_model=EntryFormRead)
async def read_entry_form(
    session: RLSSessionDep, guild_context: GuildContextDep
) -> EntryFormRead:
    """The community's entry form, and what the reader owes it: a newcomer
    sees it before anything else until they answer."""
    return await _read(session, await _settings(session), guild_context)


@router.put("/", response_model=EntryFormRead)
async def set_entry_form(
    entry_in: EntryFormUpdate, session: RLSSessionDep, guild_context: MembersWrite
) -> EntryFormRead:
    """Set the community's entry form, or clear it, and the hours a newcomer
    has to answer it. Only people who join after a form is set are asked."""
    settings = await _settings(session)
    if entry_in.form_id is not None:
        form = await forms_service.join_form(session, entry_in.form_id)
        if (
            form is None
            or form.initiative_id is not None
            or not (
                await session.exec(select(entry_forms_service.everyone_reads(form.id)))
            ).one()
        ):
            raise forms_service.refusal(FormMessages.ENTRY_FORM_INVALID)
    if entry_in.form_id != settings.entry_form_id:
        settings.entry_form_set_at = (
            datetime.now(UTC) if entry_in.form_id is not None else None
        )
    settings.entry_form_id = entry_in.form_id
    settings.entry_form_window_hours = entry_in.window_hours
    settings.updated_at = datetime.now(UTC)
    session.add(settings)
    await session.commit()
    return await _read(session, settings, guild_context)
