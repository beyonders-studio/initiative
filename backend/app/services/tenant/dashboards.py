"""Dashboard service — loaders and helpers for the dashboard tool.

A dashboard is a shareable DAC resource (``resource_type='dashboard'``) whose
``definition`` is a validated presentation spec. It owns no child content: the
data it displays lives in other tools and is fetched per viewer through those
tools' own gated endpoints, so the loaders here only need what serialization
and the permission engine read.
"""

from datetime import UTC, datetime

from fastapi import HTTPException, status
from sqlalchemy.orm import selectinload, undefer
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.messages import DashboardMessages
from app.core.tool_set import ToolSet
from app.db.guild_standing import GuildContext
from app.models.platform.user import User
from app.models.tenant.dashboard import Dashboard
from app.schemas.tenant.dashboard import DashboardUpdate
from app.services.tenant import attachments as attachments_service
from app.services.tenant import properties as properties_service
from app.services.tenant import tags as tags_service
from app.services.tenant import view_as
from app.services.tenant.dashboard_definition import (
    normalize_dashboard_config,
    normalize_dashboard_definition,
)


def dashboard_loader_options() -> list:
    """Eager-load what a dashboard *list* row needs: its sharing, its
    initiative and the level the request holds on it."""
    return [
        selectinload(Dashboard.grants),
        selectinload(Dashboard.initiative),
        undefer(Dashboard.actions),
        undefer(Dashboard.folder_id),
    ]


async def get_dashboard(
    session: AsyncSession,
    dashboard_id: int,
    *,
    populate_existing: bool = False,
) -> Dashboard | None:
    """Fetch a dashboard as a list row carries it: what authorizing it and the
    grant flow read. RLS scopes the row to the request's guild."""
    stmt = (
        select(Dashboard)
        .where(Dashboard.id == dashboard_id)
        .options(*dashboard_loader_options())
        .execution_options(populate_existing=populate_existing)
    )
    return (await session.exec(stmt)).one_or_none()


async def get_dashboard_hydrated(
    session: AsyncSession,
    dashboard_id: int,
    *,
    populate_existing: bool = False,
) -> Dashboard | None:
    """:func:`get_dashboard` plus the tags and properties a serialized
    ``DashboardRead`` carries."""
    dashboard = await get_dashboard(
        session, dashboard_id, populate_existing=populate_existing
    )
    if dashboard is not None:
        await tags_service.annotate_tags(session, [dashboard])
        await properties_service.annotate_properties(session, [dashboard])
    return dashboard


def normalize_body(definition: dict, config: dict, tools: ToolSet) -> tuple[dict, dict]:
    """Validate a definition + its config together, for the community with
    ``tools``. Raises 422 with the validator's machine code so the client can
    localize it."""
    clean_definition = normalize_dashboard_definition(definition or {}, tools)
    clean_config = normalize_dashboard_config(config or {}, clean_definition, tools)
    return clean_definition, clean_config


def check_view_mode_allows(dashboard: Dashboard, context: GuildContext) -> None:
    """Whether the caller may change what this dashboard's widgets ask.

    A dashboard that runs as its initiative reads everything in it, so what its
    statements ask is what everybody who opens it sees. Changing them takes
    the same permission as turning it on; anybody else with write access can
    switch it back to Individual first.
    """
    if view_as.runs_as_initiative(dashboard) and not view_as.may_run_as_initiative(
        context, dashboard.initiative_id
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=DashboardMessages.VIEW_MODE_EDIT_NOT_ALLOWED,
        )


async def update_dashboard(
    session: AsyncSession,
    dashboard: Dashboard,
    changes: DashboardUpdate,
    *,
    user: User | None,
    context: GuildContext,
) -> Dashboard:
    """Write ``changes`` to ``dashboard``, which the caller commits: its name,
    or what its canvas hooks up to. It never writes the data it displays."""
    updated = False
    update_data = changes.model_dump(exclude_unset=True)

    if "name" in update_data and update_data["name"] is not None:
        dashboard.name = update_data["name"].strip()
        updated = True
    if "description" in update_data:
        dashboard.description = update_data["description"]
        updated = True

    # Definition and config are validated as a pair even when only one is sent,
    # so config can never outlive the widgets it configures.
    if "definition" in update_data or "config" in update_data:
        definition = update_data.get("definition", dashboard.definition)
        config = update_data.get("config", dashboard.config)
        normalized, normalized_config = normalize_body(
            definition, config, context.tools
        )
        if (normalized, normalized_config) != (dashboard.definition, dashboard.config):
            check_view_mode_allows(dashboard, context)
        dashboard.definition, dashboard.config = normalized, normalized_config
        updated = True

    if updated:
        dashboard.updated_at = datetime.now(UTC)
        session.add(dashboard)
        await attachments_service.claim_uploads(session, dashboard)
    return dashboard
