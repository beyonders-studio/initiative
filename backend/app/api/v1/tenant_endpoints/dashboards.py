"""Dashboard endpoints — a canvas of widgets over existing data.

Creation is gated at the initiative level (dashboards_enabled +
create_dashboards); everything after that flows from the dashboard's
resource-grant DAC (``resource_grants`` + ``PUT /{id}/grants``), like every
other tool.

A dashboard's ``definition`` is normalized on every write, so only known widget
and binding vocabulary is ever stored. The definition is a presentation spec —
it names where data comes from and never carries content or actions — and each
widget's data is fetched per viewer through that source's own gated endpoint.
Sharing a dashboard therefore shares the *view*, never the underlying data:
a viewer who cannot read a bound counter simply sees an empty widget.
"""

import logging
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func
from sqlmodel import select

from app.api import resource_access
from app.api.deps import (
    GuildContext,
    GuildContextDep,
    IncludeDeletedDep,
    RLSSessionDep,
    get_current_active_user,
)
from app.api.refusals import (
    LISTING_CODES,
    WIDGET_CODES,
    refuses,
)
from app.core.audit_events import AuditEventType
from app.core.messages import (
    AttachmentMessages,
    CommonMessages,
    DashboardMessages,
    FolderMessages,
    GuildMessages,
    InitiativeMessages,
    KindMessages,
    MarketplaceMessages,
    PluginMessages,
    PropertyMessages,
    QueryMessages,
    SharingMessages,
    TagMessages,
)
from app.core.references import format_ref
from app.core.tools import Tool
from app.db.session import routed_guild_id
from app.models.platform.marketplace import (
    MarketplaceListingVersion,
)
from app.models.platform.user import User
from app.models.tenant.dashboard import Dashboard, DashboardViewMode
from app.models.tenant.guild_plugin import GuildPlugin
from app.schemas.sql_query import ControlPicks
from app.schemas.tenant.dashboard import (
    DashboardCreate,
    DashboardDataResponse,
    DashboardInstalledListings,
    DashboardRead,
    DashboardUpdate,
    DashboardViewModeRequest,
    WidgetCatalog,
    build_widget_catalog,
)
from app.schemas.tenant.tool import serialize_tool
from app.services import audit as audit_service
from app.services.marketplace.installs import (
    count_install,
    resolve_listing_install,
)
from app.services.tenant import attachments as attachments_service
from app.services.tenant import dashboards as dashboards_service
from app.services.tenant import folders as folders_service
from app.services.tenant import guild_plugins as guild_plugins_service
from app.services.tenant import metadata as metadata_service
from app.services.tenant import ownership as ownership_service
from app.services.tenant import tags as tags_service
from app.services.tenant import view_as, widget_canvas

logger = logging.getLogger(__name__)

router = APIRouter()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _listing_canvas(version: MarketplaceListingVersion) -> dict:
    """The canvas a dashboard listing installs.

    A listing stores the dashboard's export envelope; the canvas is its
    ``definition``. Validated again by the caller on the way in: the catalog
    validated it at publish time, but this build decides what it can render
    *now*.
    """
    return dict((version.definition or {}).get("definition") or {})


# ---------------------------------------------------------------------------
# CRUD
# ---------------------------------------------------------------------------


# Declared before /{dashboard_id} so the literal path wins the match.
@router.get("/installed-listings", response_model=DashboardInstalledListings)
async def read_installed_listings(
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
) -> DashboardInstalledListings:
    """Which marketplace listings this community has installed, and how many of each.

    One row per distinct listing rather than per dashboard, so the answer is
    complete in one response — the dashboard list is paginated, and a partial
    page would mark some installs and miss others.

    RLS-scoped like every other read here: it counts the dashboards the caller
    can see.
    """
    rows = (
        await session.exec(
            select(Dashboard.listing_uid, func.count())
            .where(Dashboard.listing_uid.is_not(None))
            .group_by(Dashboard.listing_uid)
        )
    ).all()
    return DashboardInstalledListings(
        counts={uid: int(count) for uid, count in rows if uid}
    )


# Declared before /{dashboard_id} so the literal path wins the match.
@router.get("/widget-catalog", response_model=WidgetCatalog)
async def read_widget_catalog(
    guild_context: GuildContextDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> WidgetCatalog:
    """The widget vocabulary this build supports — size floors, bindable
    sources, and display options per primitive, plus the named presets.

    Static app metadata rather than community data (it reads no tables), but it
    stays on the community-scoped router because it only means anything to someone
    already inside a community, and that keeps every dashboard route addressed the
    same way. Serving it is what lets the editor's palette avoid carrying a
    second copy of the registry.
    """
    return build_widget_catalog()


@router.get(
    "/{dashboard_id}",
    response_model=DashboardRead,
    responses=refuses(
        {
            403: [KindMessages.NOT_FOUND, KindMessages.TOOL_NOT_ENABLED],
            404: [KindMessages.NOT_FOUND],
        }
    ),
)
async def read_dashboard(
    dashboard_id: int,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
    include_deleted: IncludeDeletedDep = False,
) -> DashboardRead:
    """One dashboard."""
    dashboard = await resource_access.load_authorized(
        session,
        Tool.dashboard,
        dashboard_id,
        current_user,
        guild_context,
        hydrated=True,
    )
    return serialize_tool(
        DashboardRead, dashboard, user_id=current_user.id, context=guild_context
    )


@router.post(
    "",
    response_model=DashboardRead,
    status_code=status.HTTP_201_CREATED,
    responses=refuses(
        {
            400: [
                PropertyMessages.INVALID_VALUE_FOR_TYPE,
                PropertyMessages.OPTION_NOT_IN_DEFINITION,
                TagMessages.INVALID_TAG_IDS,
            ],
            403: [
                GuildMessages.COMMUNITY_ADMIN_REQUIRED,
                KindMessages.COMMUNITY_PLUGIN_REQUIRED,
                KindMessages.CREATE_PERMISSION_REQUIRED,
                KindMessages.TOOL_NOT_ENABLED,
                PluginMessages.SCOPE_REQUIRED,
                PluginMessages.SHARING_NOT_AVAILABLE,
                PropertyMessages.SIGNER_ONLY,
            ],
            404: [
                MarketplaceMessages.LISTING_NOT_FOUND,
                FolderMessages.NOT_FOUND,
                InitiativeMessages.NOT_FOUND,
                KindMessages.NOT_FOUND,
                PropertyMessages.DEFINITION_NOT_FOUND,
            ],
            409: LISTING_CODES,
            422: [
                *WIDGET_CODES,
                CommonMessages.PERSON_CANNOT_READ,
                CommonMessages.RESERVED_SIGIL_IN_NAME,
                DashboardMessages.CONFIG_INVALID,
                KindMessages.GRANTEE_LACKS_ACCESS,
                PluginMessages.REFERENCE_UNKNOWN,
                SharingMessages.PLUGIN_INSTALL_GRANT_NOT_SET_HERE,
            ],
            507: [
                AttachmentMessages.POOL_STORAGE_FULL,
                AttachmentMessages.STORAGE_QUOTA_EXCEEDED,
            ],
        }
    ),
)
async def create_dashboard(
    dashboard_in: DashboardCreate,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
) -> DashboardRead:
    """Create a dashboard. In an initiative it takes create_dashboards there
    (or community admin), and the creator gets the owner grant. With no
    initiative it belongs to the whole community: it takes the Community
    dashboards job, and the community dashboards plug-in's install owns it."""
    initiative_id = dashboard_in.initiative_id
    plugin: GuildPlugin | None = None
    if initiative_id is None:
        plugin = await guild_plugins_service.community_holder(
            session, guild_context, Tool.dashboard
        )
    else:
        await resource_access.prepare_create(
            session, Tool.dashboard, initiative_id, current_user, guild_context
        )

    listing_id: int | None = None
    listing_version: str | None = None
    if dashboard_in.listing_uid:
        listing, version = await resolve_listing_install(
            session, dashboard_in.listing_uid, kind="dashboard"
        )
        listing_id, listing_version = listing.id, version.version
        # Validated again on the way in: the catalog validated it at publish
        # time, but this build decides what it can render *now*.
        definition, config = dashboards_service.normalize_body(
            _listing_canvas(version), dashboard_in.config, guild_context.tools
        )
    else:
        definition, config = dashboards_service.normalize_body(
            dashboard_in.definition, dashboard_in.config, guild_context.tools
        )

    dashboard = Dashboard(
        initiative_id=initiative_id,
        name=dashboard_in.name.strip(),
        description=dashboard_in.description,
        definition=definition,
        config=config,
        listing_uid=dashboard_in.listing_uid,
        listing_version=listing_version,
    )
    session.add(dashboard)
    await session.flush()
    if plugin is None:
        await resource_access.grant_initial_sharing(
            session,
            guild_context,
            Tool.dashboard,
            user=current_user,
            resource_id=dashboard.id,
            initiative_id=initiative_id,
            payload=dashboard_in,
            grants=dashboard_in.grants,
        )
    else:
        # The plug-in is the container, so it owns this.
        await ownership_service.give_to_install(
            session,
            Tool.dashboard,
            dashboard,
            install_id=plugin.id,
            guild_id=guild_context.guild_id,
            grants=dashboard_in.grants,
            actor_user_id=guild_context.user_id,
        )

    if dashboard_in.tag_ids:
        await tags_service.set_entity_tags(
            session,
            tags_service.TOOL_TAG_LINKS[Tool.dashboard],
            guild_id=guild_context.guild_id,
            entity_id=dashboard.id,
            tag_ids=dashboard_in.tag_ids,
        )

    await attachments_service.claim_uploads(session, dashboard)
    await metadata_service.write_on_create(session, dashboard, dashboard_in.properties)
    await folders_service.write_on_create(session, dashboard, dashboard_in.folder_id)
    await session.commit()
    if listing_id is not None:
        await count_install(guild_context.guild_id, listing_id)
    return await read_after_write(session, dashboard.id, current_user, guild_context)


@router.patch(
    "/{dashboard_id}",
    response_model=DashboardRead,
    responses=refuses(
        {
            403: [
                DashboardMessages.VIEW_MODE_EDIT_NOT_ALLOWED,
                KindMessages.NOT_FOUND,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [KindMessages.NOT_FOUND],
            422: [
                *WIDGET_CODES,
                CommonMessages.RESERVED_SIGIL_IN_NAME,
                DashboardMessages.CONFIG_INVALID,
            ],
            507: [
                AttachmentMessages.POOL_STORAGE_FULL,
                AttachmentMessages.STORAGE_QUOTA_EXCEEDED,
            ],
        }
    ),
)
async def update_dashboard(
    dashboard_id: int,
    dashboard_in: DashboardUpdate,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
) -> DashboardRead:
    """Update a dashboard — rename, or re-author its canvas. Requires write
    access. This is the only kind of write a dashboard has: authoring what it
    hooks up to. It never writes the data it displays."""
    dashboard = await resource_access.load_authorized(
        session,
        Tool.dashboard,
        dashboard_id,
        current_user,
        guild_context,
        access="write",
    )
    await dashboards_service.update_dashboard(
        session, dashboard, dashboard_in, user=current_user, context=guild_context
    )
    await session.commit()
    return await read_after_write(session, dashboard.id, current_user, guild_context)


@router.post(
    "/{dashboard_id}/upgrade",
    response_model=DashboardRead,
    responses=refuses(
        {
            403: [
                DashboardMessages.VIEW_MODE_EDIT_NOT_ALLOWED,
                KindMessages.NOT_FOUND,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [MarketplaceMessages.LISTING_NOT_FOUND, KindMessages.NOT_FOUND],
            409: [
                *LISTING_CODES,
                MarketplaceMessages.ALREADY_LATEST_VERSION,
                MarketplaceMessages.NOT_INSTALLED_FROM_LISTING,
            ],
            422: [*WIDGET_CODES, DashboardMessages.CONFIG_INVALID],
        }
    ),
)
async def upgrade_dashboard(
    dashboard_id: int,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
) -> DashboardRead:
    """Re-pin an installed dashboard to its listing's current version.

    Nothing is ever pushed into a community: a new version sits in the catalog until
    someone with write access here asks for it. Applying one replaces this
    instance's definition and nothing else — other instances of the same
    listing, in this community or any other, are untouched.

    The instance's own config survives. A binding slot the new version dropped
    takes its config key with it, which is the same normalization an edit does,
    so config can never outlive the widget it configured.
    """
    dashboard = await resource_access.load_authorized(
        session,
        Tool.dashboard,
        dashboard_id,
        current_user,
        guild_context,
        access="write",
    )
    if not dashboard.listing_uid:
        # Authored here, not installed — there is no listing to re-pin to.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=MarketplaceMessages.NOT_INSTALLED_FROM_LISTING,
        )

    _, version = await resolve_listing_install(
        session, dashboard.listing_uid, kind="dashboard"
    )
    if version.version == dashboard.listing_version:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=MarketplaceMessages.ALREADY_LATEST_VERSION,
        )

    definition, config = dashboards_service.normalize_body(
        _listing_canvas(version), dashboard.config, guild_context.tools
    )
    # A new version replaces what this dashboard asks, which is the same act as
    # editing it.
    dashboards_service.check_view_mode_allows(dashboard, guild_context)
    dashboard.definition = definition
    dashboard.config = config
    dashboard.listing_version = version.version
    dashboard.updated_at = datetime.now(UTC)
    session.add(dashboard)
    await session.commit()

    return await read_after_write(session, dashboard.id, current_user, guild_context)


@router.get(
    "/{dashboard_id}/data",
    response_model=DashboardDataResponse,
    responses=refuses(
        {
            400: [QueryMessages.CONTROL_PICK_INVALID, QueryMessages.MISSING_RELATION],
            403: [KindMessages.NOT_FOUND, KindMessages.TOOL_NOT_ENABLED],
            404: [InitiativeMessages.NOT_FOUND, KindMessages.NOT_FOUND],
            429: [QueryMessages.BUSY],
        }
    ),
)
async def load_dashboard_data(
    dashboard_id: int,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
    picks: Annotated[ControlPicks, Query()],
) -> DashboardDataResponse:
    """Answer every query widget on this dashboard at once, its controls set
    as *picks* say or as it starts.

    The canvas is one unit of work: its gates are asked once, its widgets'
    statements run as one statement in one transaction, and every tile reads
    the same moment. A widget whose statement is refused says so in its own
    entry; the rest still answer. What runs is each widget's own stored
    statement, never one the request supplies: a pick only sets the values
    of the controls it follows.
    """
    canvas = await widget_canvas.load_canvas(
        session, format_ref(Tool.dashboard, dashboard_id), current_user, guild_context
    )
    return await widget_canvas.canvas_widget_data(session, canvas, picks)


@router.put(
    "/{dashboard_id}/view-mode",
    response_model=DashboardRead,
    responses=refuses(
        {
            403: [
                DashboardMessages.VIEW_MODE_NOT_ALLOWED,
                KindMessages.NOT_FOUND,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [KindMessages.NOT_FOUND],
        }
    ),
)
async def set_view_mode(
    dashboard_id: int,
    payload: DashboardViewModeRequest,
    session: RLSSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    guild_context: GuildContextDep,
) -> DashboardRead:
    """Choose whose access this dashboard's query widgets answer from.

    ``individual`` is each viewer's own. ``initiative`` is full read access to
    the dashboard's initiative, the same for everyone who can open it — the
    dashboard's access, not the caller's. Either takes write access to the
    dashboard; turning ``initiative`` on also takes the initiative role
    permission for it, which managers always hold. Choosing ``initiative``
    saves the caller's zone, which its statements then read in for everyone.
    """
    dashboard = await resource_access.load_authorized(
        session,
        Tool.dashboard,
        dashboard_id,
        current_user,
        guild_context,
        access="write",
    )
    wanted = payload.mode.value
    if wanted == DashboardViewMode.initiative.value and not (
        view_as.may_run_as_initiative(guild_context, dashboard.initiative_id)
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=DashboardMessages.VIEW_MODE_NOT_ALLOWED,
        )
    zone = (
        current_user.timezone if wanted == DashboardViewMode.initiative.value else None
    )
    changed = dashboard.view_mode != wanted or dashboard.time_zone != zone
    dashboard.time_zone = zone
    if dashboard.view_mode != wanted:
        previous = dashboard.view_mode
        dashboard.view_mode = wanted
        dashboard.updated_at = datetime.now(UTC)
        await audit_service.record(
            session,
            event_type=AuditEventType.SHARING_GRANT_CHANGED,
            actor_user_id=current_user.id,
            guild_id=routed_guild_id(session),
            target_type=Tool.dashboard.value,
            target_id=dashboard_id,
            detail={
                "initiative_id": dashboard.initiative_id,
                "view_mode": {"from": previous, "to": wanted},
            },
        )
    if changed:
        session.add(dashboard)
        await session.commit()

    return await read_after_write(session, dashboard_id, current_user, guild_context)


# ---------------------------------------------------------------------------
# Sharing (resource grants)
# ---------------------------------------------------------------------------


async def read_after_write(
    session: RLSSessionDep,
    dashboard_id: int,
    user: User,
    guild_context: GuildContext,
) -> DashboardRead:
    """The dashboard a write answers with: re-read after the commit, serialized.

    Registered in ``tool_lists.TOOL_LISTS`` so the shared sharing route
    (``tool_grants.py``) answers in this tool's own shape.
    """
    dashboard = await dashboards_service.get_dashboard_hydrated(
        session, dashboard_id, populate_existing=True
    )
    if not dashboard:
        raise Tool.dashboard.not_found()
    return serialize_tool(
        DashboardRead, dashboard, user_id=user.id, context=guild_context
    )
