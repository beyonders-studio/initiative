from typing import Any

from fastapi import APIRouter

from app.api.deps import DirectMessagesEnabledDep
from app.api.v1.platform_endpoints import (
    access_grants,
    account_change,
    announcements,
    assistant_oauth,
    audit_exports,
    auth,
    auth_providers,
    billing,
    community_join_requests,
    config,
    demo,
    dm,
    dm_transport,
    email_otp,
    guild_provider_connections,
    guilds,
    health,
    held_changes,
    home_layouts,
    ideas,
    intake,
    legal,
    marketplace,
    native,
    notification_prefs,
    notifications,
    operator,
    passkeys,
    passwordless,
    people,
    plugin_connection_callbacks,
    plugin_consent_requests,
    plugin_hooks,
    plugin_hub,
    plugin_installation,
    plugin_oauth,
    plugin_platform,
    plugin_services,
    plugin_sign_in,
    proof,
    provider_placement,
    push,
    recurrence,
    second_factor,
    sessions,
    settings,
    sign_in_providers,
    tickets,
    user_view_preferences,
    users,
    version,
)
from app.api.v1.platform_endpoints import (
    ai_settings as platform_ai_settings,
)

# Endpoints are organized by the kind of data they touch (they must never mix —
# this mirrors the tenant/ vs platform/ split in models/, schemas/, services/):
#   platform_endpoints/  — public-schema tables (auth, users, guilds, settings,
#                          …); not tied to a single guild.
#   tenant_endpoints/    — per-guild-schema tables (projects, tasks, files,
#                          …), including the cross-guild "my" aggregates that read
#                          them — the one place tenant data is read without a
#                          single guild context (see /me routes below).
from app.api.v1.tenant_endpoints import (
    activity,
    ai,
    ai_settings,
    archive,
    attachments,
    brand,
    bulk,
    calendar_entries,
    calendar_events,
    calendars,
    collaboration,
    collections,
    comments,
    contacts,
    credits,
    custom_roles,
    dashboards,
    data_jobs,
    email,
    entry_form,
    events,
    evidence,
    exports,
    field_catalog,
    files,
    folders,
    forms,
    guild_plugins,
    history,
    holds,
    imports,
    initiative_pins,
    initiatives,
    me_tools,
    me_trash,
    moderation,
    personal_items,
    phone_widgets,
    plugin_data,
    plugin_parts,
    plugin_tools,
    posts,
    projects,
    property_definitions,
    property_values,
    query,
    reactions,
    relationships,
    resource_grants,
    resumable_uploads,
    sends,
    share_requests,
    smart_chips,
    storage,
    tags,
    task_statuses,
    task_types,
    tasks,
    tool_grants,
    tool_layouts,
    tool_lifecycle,
    tool_lists,
    tools,
    trash,
    view_preferences,
    webhooks,
    wikis,
)
from app.api.v1.tenant_endpoints import (
    marketplace as guild_marketplace,
)
from app.api.v1.tenant_endpoints import (
    search as guild_search,
)
from app.core.tools import Tool
from app.services.tenant import plugin_parts as plugin_parts_service

api_router = APIRouter()

# ---------------------------------------------------------------------------
# Top-level routes: unauthenticated, user-scoped, operator, and cross-guild.
# These do NOT take a guild path segment.
# ---------------------------------------------------------------------------
api_router.include_router(recurrence.router, prefix="/recurrence", tags=["recurrence"])
api_router.include_router(version.router, tags=["version"])
api_router.include_router(health.router, tags=["health"])
api_router.include_router(native.router, tags=["native"])
api_router.include_router(config.router, tags=["config"])
# This deployment's terms and privacy policy, if it has any.
# Unauthenticated: the signup form links to them.
api_router.include_router(legal.router, tags=["legal"])
api_router.include_router(ideas.router, prefix="/ideas", tags=["ideas"])
api_router.include_router(auth.router, prefix="/auth", tags=["auth"])
# The demo deployment's routes; 404 unless the deployment runs as the demo.
api_router.include_router(demo.router, prefix="/demo", tags=["demo"])
# Mounted on the same prefix: the factor routes are part of /auth, kept in
# their own module rather than growing the sign-in one.
api_router.include_router(second_factor.router, prefix="/auth", tags=["auth"])
api_router.include_router(passkeys.router, prefix="/auth", tags=["auth"])
api_router.include_router(passwordless.router, prefix="/auth", tags=["auth"])
api_router.include_router(account_change.router, prefix="/auth", tags=["auth"])
api_router.include_router(email_otp.router, prefix="/auth", tags=["auth"])
api_router.include_router(proof.router, prefix="/auth", tags=["auth"])
api_router.include_router(sessions.router, prefix="/auth", tags=["auth"])
api_router.include_router(operator.router, prefix="/operator", tags=["operator"])
api_router.include_router(guilds.router, prefix="/communities", tags=["communities"])
api_router.include_router(
    community_join_requests.router, prefix="/communities", tags=["communities"]
)
api_router.include_router(users.router, prefix="/users", tags=["users"])
# Direct messages, both halves, gated on the platform switch in one place: a
# deployment that does not offer messaging refuses the whole surface rather
# than each route deciding for itself.
api_router.include_router(
    dm_transport.user_router,
    prefix="/users",
    tags=["direct-messages"],
    dependencies=[DirectMessagesEnabledDep],
)
# What this deployment carries: the operator's catalog rescan, the signed
# registry, and the mirrored listing artwork. A property of the deployment
# rather than of any guild, so it takes no guild segment. Reading the
# marketplace is guild-addressed (see /c/{community_id}/marketplace below).
api_router.include_router(
    marketplace.router, prefix="/marketplace", tags=["marketplace"]
)
api_router.include_router(push.router, prefix="/push", tags=["push"])
# Deployment-wide notices: what changed, who should hear about it, and what
# each person has already dealt with. Platform-addressed — one announcement
# reaches every guild — so no guild segment.
api_router.include_router(
    announcements.router, prefix="/announcements", tags=["announcements"]
)
# Platform / app-wide config (owner-only) and cross-guild PAM management — NOT
# guild-scoped (SystemSessionDep / capability-gated), so they stay top-level.
api_router.include_router(
    access_grants.router, prefix="/access-grants", tags=["access-grants"]
)
api_router.include_router(settings.router, prefix="/settings", tags=["settings"])
api_router.include_router(intake.router, prefix="/settings", tags=["intake"])
# Deployment-level plug-in service wiring (plugins.manage — owner). Platform-addressed
# like the catalog: a registration belongs to the deployment, never to a guild.
api_router.include_router(
    plugin_services.router, prefix="/plugin-services", tags=["plugin-services"]
)
api_router.include_router(
    plugin_services.publishers_router,
    prefix="/plugin-publishers",
    tags=["plugin-services"],
)
# Public: plug-ins verify the context JWTs we send them against this key set. No
# credential, because requiring one to fetch a verification key is circular.
api_router.include_router(
    plugin_platform.router, prefix="/plugin-platform", tags=["plugin-platform"]
)
# The token endpoint: a plug-in authenticates with a JWT it signs and is issued a
# plug-in or installation token. The listing of its installs takes the plug-in token.
api_router.include_router(
    plugin_oauth.router, prefix="/plugin-platform", tags=["plugin-platform"]
)
# Sign in with Initiative's own page: the client asking, where a plug-in may
# open, and the code that sends the person back.
api_router.include_router(
    plugin_sign_in.router, prefix="/plugin-platform", tags=["plugin-platform"]
)
# An AI assistant's registration and sign-out (RFC 7591, RFC 7009).
api_router.include_router(assistant_oauth.router, prefix="/oauth", tags=["oauth"])
# An installed plug-in asking a member to let it act as them, on its installation
# token. The member answers on their own consent screen.
api_router.include_router(
    plugin_consent_requests.router, prefix="/plugin-platform", tags=["plugin-platform"]
)
# An installed plug-in's calls about its own installation — its configuration, its
# members' connections, its verdict on the configuration and the events it
# re-emits — on its installation token. The install comes from the token.
api_router.include_router(
    plugin_installation.router, prefix="/plugin-platform", tags=["plugin-platform"]
)
# An installed plug-in calling another plug-in's public endpoint, on its installation
# or member token. Initiative checks the call and makes it.
api_router.include_router(
    plugin_hub.router, prefix="/plugin-platform", tags=["plugin-platform"]
)
# Where a vendor returns a person during a plug-in connection's flow. The two
# addresses an operator registers with each vendor client; they act on the
# flow's sealed state alone. Beside them, where an app finishes a flow it began.
api_router.include_router(
    plugin_connection_callbacks.router,
    prefix="/plugin-connections",
    tags=["plugin-platform"],
)
api_router.include_router(
    plugin_connection_callbacks.app_router,
    prefix="/plugin-connections",
    tags=["plugin-platform"],
)
# Where a vendor sends a plug-in's webhooks, one address per plug-in. A delivery is
# admitted by its signature and routed by the install index.
api_router.include_router(
    plugin_hooks.router, prefix="/plugin-hooks", tags=["plugin-platform"]
)
api_router.include_router(
    auth_providers.router, prefix="/settings/auth/providers", tags=["auth-providers"]
)
api_router.include_router(
    provider_placement.router,
    prefix="/settings/placement",
    tags=["provider-placement"],
)
api_router.include_router(
    guild_provider_connections.router,
    prefix="/communities",
    tags=["community-provider-connections"],
)
api_router.include_router(
    audit_exports.router, prefix="/communities", tags=["communities"]
)
# Service-to-service endpoints for the external billing service.
api_router.include_router(billing.router, prefix="/billing", tags=["billing"])
api_router.include_router(
    platform_ai_settings.platform_router, prefix="/settings", tags=["ai-settings"]
)
# Notifications are user-scoped (cross-guild) — not under /c.
api_router.include_router(
    notifications.router, prefix="/notifications", tags=["notifications"]
)
# Recents tabs bar is cross-guild (GET list). The addressed delete lives under
# the guild router below.
api_router.include_router(
    user_view_preferences.router,
    prefix="/user-view-preferences",
    tags=["user-view-preferences"],
)

# ---------------------------------------------------------------------------
# Guild-scoped routes: everything that resolves a single guild's data lives
# under /c/{community_id}. The guild is taken from the path (see
# deps.get_guild_membership); a guild-scoped router mounted outside this prefix
# fails at startup (missing path param) — a useful guard.
# ---------------------------------------------------------------------------
guild_router = APIRouter(prefix="/c/{community_id}")


def _tool_mount(tool: Tool) -> dict[str, Any]:
    """Where a tool's own router is mounted: under its route segment, with the
    OpenAPI tag its list is published under."""
    return {
        "prefix": f"/{tool.route_segment}",
        "tags": [tool.plural],
    }


guild_router.include_router(webhooks.router, prefix="/webhooks", tags=["webhooks"])
# Every tool's list, mounted once per Tool at each tool's own path, and the
# one sidebar-counts route beside them (see tenant_endpoints/tool_lists.py).
# The routes carry their own tags.
guild_router.include_router(tool_lists.router)
guild_router.include_router(projects.router, **_tool_mount(Tool.project))
guild_router.include_router(task_statuses.router, tags=["task-statuses"])
guild_router.include_router(task_statuses.initiative_router, tags=["task-statuses"])
guild_router.include_router(task_types.router, tags=["task-types"])
guild_router.include_router(tool_layouts.router, tags=["layouts"])
guild_router.include_router(query.router, tags=["query"])
guild_router.include_router(field_catalog.router, tags=["fields"])
guild_router.include_router(tasks.router, prefix="/tasks", tags=["tasks"])
# A community's own moderation: its reports, and settling them. No prefix —
# the reports of an initiative lead with the initiative, and settling one leads
# with the report. Who may read any of it is the tables' RLS, not a check here.
guild_router.include_router(moderation.router, tags=["moderation"])
# Files attached to a report or a case, opened for whoever may read the one
# they hang off.
guild_router.include_router(evidence.router, prefix="/evidence", tags=["evidence"])
guild_router.include_router(holds.router, prefix="/holds", tags=["holds"])
# Asking whoever runs the deployment for help. Guild-scoped because whether
# it is offered at all is the community's own setting.
guild_router.include_router(comments.router, prefix="/comments", tags=["comments"])
guild_router.include_router(activity.router, prefix="/activity", tags=["activity"])
guild_router.include_router(reactions.router, prefix="/reactions", tags=["reactions"])
# Guild-scoped AI config (guild/user levels). Platform AI config is top-level.
guild_router.include_router(
    ai_settings.router, prefix="/settings", tags=["ai-settings"]
)
guild_router.include_router(ai.router, prefix="/ai", tags=["ai"])
# Ahead of the initiatives' routes by id, so ``/initiatives/pins`` is the list.
guild_router.include_router(
    initiative_pins.router, prefix="/initiatives", tags=["initiatives"]
)
guild_router.include_router(
    initiatives.router, prefix="/initiatives", tags=["initiatives"]
)
guild_router.include_router(files.router, **_tool_mount(Tool.file))
# A collection is part of Files, and answers under its tag.
guild_router.include_router(
    collections.router, prefix="/collections", tags=_tool_mount(Tool.file)["tags"]
)
# So is a folder.
guild_router.include_router(
    folders.router, prefix="/folders", tags=_tool_mount(Tool.file)["tags"]
)
guild_router.include_router(
    attachments.router, prefix="/attachments", tags=["attachments"]
)
# Asking for something you can't open or edit, and the answer. Every tool's
# resources, so mounted once at the community's root rather than per tool.
guild_router.include_router(
    share_requests.router, prefix="/share-requests", tags=["sharing"]
)
# Pointing somebody at a thing, in their bell. Every kind, so mounted once.
guild_router.include_router(sends.router, prefix="/sends", tags=["sharing"])
guild_router.include_router(data_jobs.router, prefix="/data-jobs", tags=["data-jobs"])
guild_router.include_router(exports.router, prefix="/exports", tags=["exports"])
guild_router.include_router(demo.community_router, prefix="/demo", tags=["demo"])
guild_router.include_router(demo.sales_router, prefix="/demo", tags=["demo"])
guild_router.include_router(imports.router, prefix="/imports", tags=["imports"])
# A container plug-in's part of a backup or a restore, reached with the part's
# own token rather than a person's session.
guild_router.include_router(
    plugin_parts.router, prefix=f"/{plugin_parts_service.PARTS_PATH}"
)
guild_router.include_router(resumable_uploads.router, prefix="/resumable-uploads")

guild_router.include_router(calendars.router, **_tool_mount(Tool.calendar))
guild_router.include_router(dashboards.router, **_tool_mount(Tool.dashboard))
guild_router.include_router(posts.router, **_tool_mount(Tool.post))
guild_router.include_router(wikis.router, **_tool_mount(Tool.wiki))
guild_router.include_router(wikis.pages_router, tags=_tool_mount(Tool.wiki)["tags"])
guild_router.include_router(contacts.router, **_tool_mount(Tool.contact))
guild_router.include_router(forms.router, **_tool_mount(Tool.form))
guild_router.include_router(entry_form.router, prefix="/entry-form", tags=["forms"])
guild_router.include_router(brand.router, prefix="/brand", tags=["communities"])
guild_router.include_router(email.router, prefix="/email", tags=["communities"])
guild_router.include_router(forms.responses_router, tags=_tool_mount(Tool.form)["tags"])
# Every tool plug-in's tool and items, by kind (tenant_endpoints/plugin_tools.py).
guild_router.include_router(
    plugin_tools.router, prefix="/plugin-tools", tags=["plugin-tools"]
)
# Plug-ins installed at guild scope. Every member reads them (the sidebar needs to
# know what is there); installing and removing are guild-admin actions.
#
# The data plane is included FIRST so its literal ``/plugins/widget-catalog`` wins
# the match against ``/plugins/{plugin_id}`` below — the same ordering rule the
# dashboards router uses for its own widget catalog.
guild_router.include_router(plugin_data.router, prefix="/plugins", tags=["plugins"])
guild_router.include_router(guild_plugins.router, prefix="/plugins", tags=["plugins"])
# The same installs reached from inside one initiative. Its own router because
# the initiative leads the path: it is what the request is scoped to.
guild_router.include_router(guild_plugins.initiative_router, tags=["plugins"])
guild_router.include_router(
    calendar_events.router, prefix="/calendar-events", tags=["calendar-events"]
)
# Aggregate view: events + task markers in one request (calendar surfaces).
guild_router.include_router(
    calendar_entries.router, prefix="/calendar-entries", tags=["calendar-entries"]
)
# Reading the marketplace — the shelf and a listing's page. Guild-addressed
# because what a guild is offered depends on which plug-ins it has: a dashboard
# bundled with a plug-in appears only where that plug-in is installed. Maintaining
# the catalog stays platform-addressed (top-level /marketplace).
guild_router.include_router(
    guild_marketplace.router, prefix="/marketplace", tags=["marketplace"]
)
guild_router.include_router(
    resource_grants.router, prefix="/resource-grants", tags=["resource-grants"]
)
guild_router.include_router(storage.router, prefix="/storage", tags=["storage"])
guild_router.include_router(credits.router, prefix="/credits", tags=["credits"])
guild_router.include_router(
    custom_roles.router, prefix="/custom-roles", tags=["custom-roles"]
)
guild_router.include_router(
    relationships.router, prefix="/relationships", tags=["relationships"]
)
guild_router.include_router(tags.router, prefix="/tags", tags=["tags"])
# Generic per-tool surfaces addressed by the Tool enum ({tool} path param).
guild_router.include_router(tools.router, prefix="/tools", tags=["tools"])
# Sharing: PUT /{tool}/{id}/grants, mounted once per Tool at each tool's own
# path. The routes carry their own tags (see tenant_endpoints/tool_grants.py),
# so none is added here.
guild_router.include_router(tool_grants.router)
# Deleting: DELETE /{tool}/{id}, the same way (tenant_endpoints/tool_lifecycle.py).
guild_router.include_router(tool_lifecycle.router)
guild_router.include_router(guild_search.router, prefix="/search", tags=["search"])
guild_router.include_router(
    smart_chips.router, prefix="/smart-chips", tags=["smart-chips"]
)
guild_router.include_router(
    property_definitions.router,
    prefix="/property-definitions",
    tags=["property-definitions"],
)
guild_router.include_router(
    property_values.router, prefix="/properties", tags=["properties"]
)
guild_router.include_router(trash.router, prefix="/trash", tags=["trash"])
# No prefix: the two routes are /archive/{kind}/{id} and /unarchive/{kind}/{id},
# one pair for every archivable kind (see tenant_endpoints/archive.py).
guild_router.include_router(archive.router, tags=["archive"])
# No prefix either: /edit/{kind}/bulk and /delete/{kind}/bulk, one pair for
# every kind (see tenant_endpoints/bulk.py).
guild_router.include_router(bulk.router, tags=["bulk"])
# An item's history: /history/{kind}/{id}, one pair for every kind.
guild_router.include_router(history.router, prefix="/history", tags=["history"])
# Guild member management (guild-admin). The signed-in account's own routes are
# under /me below; users.router keeps the routes about other people.
guild_router.include_router(users.guild_router, prefix="/users", tags=["users"])
guild_router.include_router(users.members_router, prefix="/members", tags=["users"])
guild_router.include_router(
    personal_items.guild_router, prefix="/personal-items", tags=["personal-items"]
)
# A person's views of this community's lists. The account's own views are the
# top-level /user-view-preferences; both answer under one tag.
guild_router.include_router(
    view_preferences.router,
    prefix="/view-preferences",
    tags=["user-view-preferences"],
)
# WebSockets (guild-scoped). Mounting under /c fixes the URL shape now; the
# handlers are rewired to read the path guild in a follow-up step.
guild_router.include_router(events.router, prefix="/events", tags=["events"])
guild_router.include_router(
    collaboration.router, prefix="/collaboration", tags=["collaboration"]
)
api_router.include_router(guild_router)

# ---------------------------------------------------------------------------
# Everything about the signed-in account: its profile and settings, and the
# cross-guild "my X" aggregates for the personal pages, which route per the
# user's member guilds. No guild context. Tagged per DOMAIN so Orval generates
# each hook into its existing domain file.
# ---------------------------------------------------------------------------
me_router = APIRouter(prefix="/me")
me_router.include_router(tasks.me_router, tags=["tasks"])
me_router.include_router(tickets.me_router, tags=["tickets"])
# The My Tools page: every tool's cross-guild list, mounted once per tool from
# MY_TOOL_LISTS, plus the tab counts. One tag, because they are one page rather
# than nine domains reaching across guilds for their own reasons.
me_router.include_router(me_tools.me_router, tags=["my-tools"])
me_router.include_router(personal_items.me_router, tags=["personal-items"])
me_router.include_router(calendar_entries.me_router, tags=["calendar-entries"])
me_router.include_router(phone_widgets.me_router, tags=["phone-widgets"])
me_router.include_router(me_trash.me_router, tags=["trash"])
me_router.include_router(notification_prefs.me_router, tags=["notifications"])
me_router.include_router(people.me_router, tags=["people"])
me_router.include_router(
    dm.me_router, tags=["direct-messages"], dependencies=[DirectMessagesEnabledDep]
)
me_router.include_router(
    dm_transport.me_router,
    tags=["direct-messages"],
    dependencies=[DirectMessagesEnabledDep],
)
api_router.include_router(me_router)
# The account itself (GET/PATCH /me): mounted with its own prefix, since a
# router included without one cannot carry an empty path.
api_router.include_router(users.me_router, prefix="/me", tags=["users"])
api_router.include_router(held_changes.me_router, prefix="/me", tags=["users"])
api_router.include_router(sign_in_providers.me_router, prefix="/me", tags=["users"])
api_router.include_router(home_layouts.me_router, prefix="/me", tags=["home-layouts"])
