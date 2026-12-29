/**
 * THE tool registry — the single human-readable place a tool is defined.
 *
 * The canonical tool set is the backend `Tool` enum (mirrored into the
 * generated types). Every derived name follows one rule set, so a tool's
 * entry here is just its icon:
 *
 *   value            "calendar_event"         (the enum / resource_type)
 *   plural           "calendar_events"        → permission keys, member flags
 *   kebab plural     "calendar-events"        → route segment, API path
 *   camel plural     "calendarEvents"         → i18n namespace, palette group
 *   camel singular   "calendarEvent"          → route param name
 *   pascal singular  "CalendarEvent"          → nav create-label key
 *
 * ## Adding a tool
 * 1. Backend: add the `Tool` enum member + wire the registries there
 *    (`app/core/tools.py` — its drift tests walk you through the rest).
 * 2. Regenerate types (`pnpm generate:api`).
 * 3. Add ONE entry to `TOOL_ICONS` below.
 * 4. Add the i18n namespace file + nav keys, the route files, and a data
 *    hook — `src/lib/tools.test.ts` fails with a list of exactly what is
 *    missing until every surface exists.
 *
 * There is deliberately NO per-tool capability matrix. Every tool is
 * recentable, taggable, shareable, has a command-palette group, and has a
 * settings page. A tool that genuinely differs is named in ONE exception set
 * below with its reason — the same way `app/core/tools.py` states these facts
 * — so a new tool gets every surface by default and an omission has to be
 * written down to happen.
 *
 * What the backend knows about a tool (its default switch, what it exports
 * to, the kinds inside it) is its record there, which `pnpm generate:api`
 * writes beside the API types; the facts here are the ones only the frontend
 * has.
 */

import type { ParseKeys } from "i18next";
import {
  BookText,
  BookUser,
  CalendarDays,
  ClipboardList,
  Files,
  LayoutDashboard,
  ListTodo,
  type LucideIcon,
  Megaphone,
} from "lucide-react";

import type { AdminSurface, FileType, InitiativeRead } from "@/api/generated/initiativeAPI.schemas";
import { ListingKind, Tool } from "@/api/generated/initiativeAPI.schemas";
import records from "@/api/generated/tools.json";

/**
 * The icon each tool renders with everywhere (sidebar, recents, palette,
 * settings). The one fact about a tool that cannot be derived from its name.
 */
export const TOOL_ICONS: Record<Tool, LucideIcon> = {
  [Tool.project]: ListTodo,
  [Tool.file]: Files,
  [Tool.calendar]: CalendarDays,
  [Tool.dashboard]: LayoutDashboard,
  [Tool.post]: Megaphone,
  [Tool.wiki]: BookText,
  [Tool.contact]: BookUser,
  [Tool.form]: ClipboardList,
};

/** Every tool, in canonical enum order. */
export const TOOLS = Object.values(Tool) as Tool[];

/** Whether a kind is a built-in tool's, rather than a tool plug-in's. */
export const isBuiltInTool = (kind: string): kind is Tool => (TOOLS as string[]).includes(kind);

/** A tool's record, as the backend's `ToolSpec` declares it. */
interface ToolRecord {
  /** Switched on in an initiative that says nothing about its tools. */
  on_by_default: boolean;
  /** What a selection of it exports to, in the order offered: null where it
   *  depends on each row (a file's, on its type), empty for none. */
  export_formats: string[] | null;
  /** What an initiative or community report may write it in, in the order
   *  offered; empty where it rides as its envelope. */
  report_formats: string[];
  /** How it lays out what it holds, if it does. */
  layouts: { per_instance: boolean; lists: string[]; detail: string | null } | null;
}

const TOOL_RECORDS = records.tools as Record<Tool, ToolRecord>;

/** On unless an initiative says otherwise. */
export const DEFAULT_ENABLED_TOOLS: ReadonlySet<Tool> = new Set(
  TOOLS.filter((tool) => TOOL_RECORDS[tool].on_by_default)
);

/**
 * Tools WITHOUT an export-engine source. Export and import are ONE capability
 * (a tool's JSON envelope round-trips through both), so this set governs each.
 */
export const NON_EXPORTABLE_TOOLS: ReadonlySet<Tool> = new Set(
  TOOLS.filter((tool) => TOOL_RECORDS[tool].export_formats?.length === 0)
);

/** What a selection of a tool's rows exports to, in the order offered; null
 *  for a tool whose formats depend on each row (files). */
export const toolExportFormats = (tool: Tool): readonly string[] | null =>
  TOOL_RECORDS[tool].export_formats;

/** What a report may write a tool's rows in, in the order offered. */
export const toolReportFormats = (tool: Tool): readonly string[] =>
  TOOL_RECORDS[tool].report_formats;

/** What a file of this type exports as, in the order offered: the editor's
 *  formats for its own types, the stored file itself (`file`) for the rest. */
export const fileTypeExportFormats = (type: FileType): readonly string[] =>
  records.file_types[type].export_formats;

/** What a report may write each type of file in, in the order offered. */
export const FILE_TYPE_REPORT_FORMATS = records.tools.file.type_report_formats;

/** The tools whose every instance lays out its own items (a project's). */
export const INSTANCE_LAYOUT_TOOLS: ReadonlySet<Tool> = new Set(
  TOOLS.filter((tool) => {
    const layouts = TOOL_RECORDS[tool].layouts;
    return layouts?.per_instance && (layouts.lists.length > 0 || layouts.detail !== null);
  })
);

/** The tools the whole initiative shares one page of (its calendar, its
 *  posts), whose layouts are the initiative's. */
export const SHARED_LAYOUT_TOOLS: ReadonlySet<Tool> = new Set(
  TOOLS.filter((tool) => TOOL_RECORDS[tool].layouts?.per_instance === false)
);

/** The tools whose rows are kept in folders, each in folders of its own: every
 *  one that lists them, which a tool with one shared page does not. */
export const FOLDER_TOOLS: ReadonlySet<Tool> = new Set(
  TOOLS.filter((tool) => !SHARED_LAYOUT_TOOLS.has(tool))
);

/** Tools with an export-engine source (single + bulk selection export), and
 *  equally the tools whose envelope can be imported. */
export const BULK_EXPORT_TOOLS = TOOLS.filter((t) => !NON_EXPORTABLE_TOOLS.has(t));

/**
 * Tools the marketplace has a shelf for, and the listing kind that carries
 * them. Stated as an inclusion — a tool has nothing to browse until the
 * catalog can hold its content — and as a map rather than a set so a browse
 * link addresses that tool's own shelf instead of the default one.
 *
 * The kinds mirror backend `LISTING_KINDS`. Not every kind belongs here: `plugin`
 * installs at community scope (the sidebar's plug-ins section and community settings own
 * that link), and `auto` names a vocabulary entry nothing installs yet.
 */
export const TOOL_LISTING_KINDS: Partial<Record<Tool, ListingKind>> = {
  [Tool.calendar]: ListingKind.calendar,
  [Tool.dashboard]: ListingKind.dashboard,
  [Tool.project]: ListingKind.project,
};

/** Which marketplace shelf a tool's list links to, or null when it has none. */
export const toolListingKind = (tool: Tool): ListingKind | null => TOOL_LISTING_KINDS[tool] ?? null;

/** The tool a listing of this kind installs into, or null when it is not a
 *  tool's listing (a plug-in, an automation, a profile pack). */
export const listingKindTool = (kind: ListingKind): Tool | null =>
  TOOLS.find((tool) => TOOL_LISTING_KINDS[tool] === kind) ?? null;

/** Whether a listing of this tool can go to the community itself rather than
 *  to one initiative. Only a dashboard's can: it installs through the
 *  dashboard's own create, which takes no initiative, and every other tool's
 *  installs through the marketplace's import into an initiative. */
export const listingInstallsToCommunity = (tool: Tool): boolean => tool === Tool.dashboard;

/** The slices a tool's list can show, in the order a page offers them. */
export const TOOL_VIEWS = ["active", "templates", "archived"] as const;

export type ToolView = (typeof TOOL_VIEWS)[number];

export const isToolView = (value: unknown): value is ToolView =>
  typeof value === "string" && (TOOL_VIEWS as readonly string[]).includes(value);

/** The list parameters that select a view. */
export interface ToolViewParams {
  archived?: true;
  is_template?: boolean;
}

type ToolViewSpec = Partial<Record<ToolView, ToolViewParams>>;

const DEFAULT_VIEWS: ToolViewSpec = { active: {}, archived: { archived: true } };

/** A tool with templates: its live rows without them, the templates on their
 *  own, and an archive holding both. */
const TEMPLATE_VIEWS: ToolViewSpec = {
  active: { is_template: false },
  templates: { is_template: true },
  archived: { archived: true },
};

/**
 * Each tool's views, as the list parameters that select them. Mirrors backend
 * `ToolListSpec.views`, which the counts endpoint counts by: every tool has
 * the live list and the archive, and the two with blueprints keep them in a
 * view of their own. Stated as the exceptions, so a new tool gets the two.
 */
const TOOL_VIEW_SPECS: Partial<Record<Tool, ToolViewSpec>> = {
  [Tool.project]: TEMPLATE_VIEWS,
  [Tool.file]: TEMPLATE_VIEWS,
};

/** A tool's views by its kind: a tool plug-in's are the two every tool has. */
const viewSpec = (tool: string): ToolViewSpec =>
  (isBuiltInTool(tool) ? TOOL_VIEW_SPECS[tool] : undefined) ?? DEFAULT_VIEWS;

/** The views a tool's list offers. */
export const toolViews = (tool: string): ToolView[] =>
  TOOL_VIEWS.filter((view) => view in viewSpec(tool));

/** What a tool's list endpoint is asked for to show `view`. Most tools' live
 *  view asks for nothing, which keeps its query key — and so its cache entry —
 *  the one every other caller of the list already uses. */
export const toolViewParams = (tool: string, view: ToolView): ToolViewParams =>
  viewSpec(tool)[view] ?? {};

/**
 * Sidebar display order within an initiative. Projects render last because the
 * initiative's project list expands directly beneath that row.
 */
export const SIDEBAR_TOOLS: Tool[] = [
  Tool.calendar,
  Tool.contact,
  Tool.dashboard,
  Tool.file,
  Tool.form,
  Tool.post,
  Tool.wiki,
  Tool.project,
];

// ---------------------------------------------------------------------------
// Derived names — one rule each, no per-tool tables.
// ---------------------------------------------------------------------------

/**
 * "calendar_event" → "calendar_events", "collection" → "collections".
 *
 * One rule, mirrored from the backend's `Tool.plural`: a trailing `y` after a
 * consonant becomes `ies`, and everything else takes an `s`.
 */
export const toolPlural = (tool: Tool | ChildKind): string =>
  /[^aeiou]y$/.test(tool) ? `${tool.slice(0, -1)}ies` : `${tool}s`;

/**
 * The part of running a community whose holders add the community's own rows
 * of `tool`, as the backend names it; `undefined` for a tool whose rows all
 * belong to initiatives.
 */
export const communitySurface = (tool: Tool): AdminSurface | undefined =>
  (records.community_surfaces as Partial<Record<Tool, AdminSurface>>)[tool];

/**
 * Inverse of {@link toolPlural} for any table-ish plural the bus names —
 * "collections" → "collection", "calendar_events" → "calendar_event". The one
 * spelling rule, read backwards, so a resource type is never singularized by
 * chopping an `s` off.
 */
export const singularOf = (plural: string): string =>
  plural.endsWith("ies") ? `${plural.slice(0, -3)}y` : plural.replace(/s$/, "");

/** "calendar" → "calendars" — route segment AND API path segment. A child
 *  kind's API path follows the same rule ("calendar_event" →
 *  "calendar-events"). */
export const toolRouteSegment = (tool: Tool | ChildKind): string =>
  toolPlural(tool).replaceAll("_", "-");

/** Inverse of {@link toolRouteSegment}: which tool a route segment names, or
 *  null for anything unrecognized. Lets a URL carry a readable tool selector. */
export const toolForRouteSegment = (segment: string): Tool | null =>
  TOOLS.find((tool) => toolRouteSegment(tool) === segment) ?? null;

/**
 * The tool entity a path is inside, e.g. "/c/1/i/2/projects/3/tasks/5" →
 * project 3. The OUTERMOST one wins: a task, a wiki's page, a file read
 * inside a wiki and a tool's settings all nest under their tool's id, so they
 * read as that tool. Null anywhere that is no tool's page.
 */
export const toolInPath = (pathname: string): { tool: Tool; id: number } | null => {
  const segments = pathname.split("/");
  for (let i = 0; i < segments.length - 1; i++) {
    const tool = toolForRouteSegment(segments[i]);
    const id = Number(segments[i + 1]);
    if (tool && /^\d+$/.test(segments[i + 1]) && id > 0) {
      return { tool, id };
    }
  }
  return null;
};

/** "calendar" → "calendars" — i18n namespace, palette group key. An
 *  underscore starts a capital, as "calendar_event" → "calendarEvents". */
export const toolCamelPlural = (tool: Tool): string =>
  toolPlural(tool).replace(/_(\w)/g, (_, c: string) => c.toUpperCase());

/** "calendar" → "calendar" — the stem of the route param name. */
export const toolCamelSingular = (tool: Tool): string =>
  tool.replace(/_(\w)/g, (_, c: string) => c.toUpperCase());

/** "calendar" → "Calendar" */
export const toolPascalSingular = (tool: Tool): string =>
  tool.replace(/(?:^|_)(\w)/g, (_, c: string) => c.toUpperCase());

/** "calendar" → "Calendars", "post" → "Posts" — the stem of
 *  the per-tool permission label keys. */
export const toolPascalPlural = (tool: Tool): string =>
  toolPlural(tool).replace(/(?:^|_)(\w)/g, (_, c: string) => c.toUpperCase());

/** Resource-relative API path (WITHOUT the `/c/{communityId}` segment), e.g. "/api/v1/calendars".
 *  Callers must prepend `/api/v1/c/${communityId}` when building community-scoped requests. */
export const toolApiPath = (tool: Tool): string => `/api/v1/${toolRouteSegment(tool)}`;

// ---------------------------------------------------------------------------
// Routes — a tool entity's URL names the whole chain it belongs to:
// /c/{community}/i/{initiative}/{tool}/{id}. There is no community-wide tool list;
// My Tools is the cross-initiative browse surface, so a tool's "list" is one
// initiative's tab, or the community's own for a community-level entity. Every
// builder here returns a COMMUNITY-relative path — callers prepend the community prefix with `useCommunityPath`.
// ---------------------------------------------------------------------------

/** Community-relative initiatives list. */
export const INITIATIVES_ROUTE = "/i";

/** Community-relative route for one initiative, e.g. "/i/12". */
export const initiativeRoute = (initiativeId: number): string =>
  `${INITIATIVES_ROUTE}/${initiativeId}`;

/**
 * Community-relative list route for a tool inside one initiative — which is also
 * the initiative page with that tool's tab selected, e.g. "/i/12/calendars".
 *
 * `initiativeId === null` names a COMMUNITY-LEVEL entity: a calendar, contact,
 * dashboard or form a community plug-in holds has no `initiative_id`, and keeps
 * its community route. Treat `null` as
 * "address me at the community route", never as "initiative unknown".
 */
export const toolListRoute = (tool: Tool, initiativeId: number | null): string =>
  initiativeId === null
    ? `/${toolRouteSegment(tool)}`
    : `${initiativeRoute(initiativeId)}/${toolRouteSegment(tool)}`;

/** Community-relative detail route for one entity, e.g. "/i/12/calendars/3". */
export const toolDetailRoute = (tool: Tool, initiativeId: number | null, id: number): string =>
  `${toolListRoute(tool, initiativeId)}/${id}`;

/** Community-relative settings route, e.g. "/i/12/calendars/3/settings". */
export const toolSettingsRoute = (tool: Tool, initiativeId: number | null, id: number): string =>
  `${toolDetailRoute(tool, initiativeId, id)}/settings`;

/**
 * The sections every tool's settings page is divided into, in tab-bar order.
 * Each is a route of its own, so a section can be linked to and bookmarked and
 * the back button steps through the ones you visited.
 *
 * Details is served at `/settings` itself rather than at a `/settings/details`
 * alias — it is what the page opens on. A tool with a section of its own
 * (a project's task statuses) adds a route beside these; it does not need an
 * entry here.
 */
export const TOOL_SETTINGS_SECTIONS = ["details", "access", "advanced"] as const;

export type ToolSettingsSection = (typeof TOOL_SETTINGS_SECTIONS)[number];

/** The section a tool's settings open on, addressed as `/settings` itself. */
const TOOL_SETTINGS_DEFAULT_SECTION: ToolSettingsSection = "details";

/** Community-relative route for one section of a tool's settings, e.g.
 *  "/i/12/calendars/3/settings/access". */
export const toolSettingsSectionRoute = (
  tool: Tool,
  initiativeId: number | null,
  id: number,
  section: string
): string => {
  const base = toolSettingsRoute(tool, initiativeId, id);
  return section === TOOL_SETTINGS_DEFAULT_SECTION ? base : `${base}/${section}`;
};

// --- The tools with a child entity -----------------------------------------
// Stated here once rather than left to each page: a task belongs to a project,
// an event to a calendar, a page to its wiki, and each
// child nests under its parent so the URL reads end to end.

/** e.g. "/i/1/projects/2/tasks/5". */
export const taskRoute = (initiativeId: number | null, projectId: number, taskId: number): string =>
  `${toolDetailRoute(Tool.project, initiativeId, projectId)}/tasks/${taskId}`;

/** e.g. "/i/1/calendars/2/events/9". */
export const eventRoute = (
  initiativeId: number | null,
  calendarId: number,
  eventId: number
): string => `${toolDetailRoute(Tool.calendar, initiativeId, calendarId)}/events/${eventId}`;

/**
 * e.g. "/i/1/files/collections/5": a collection, which is in the initiative's
 * Files rather than in one file.
 */
export const collectionRoute = (initiativeId: number | null, collectionId: number): string =>
  `${toolListRoute(Tool.file, initiativeId)}/collections/${collectionId}`;

/** e.g. "/i/1/folders/5": the tool a folder is of, open on it. */
export const folderRoute = (initiativeId: number, folderId: number): string =>
  `${initiativeRoute(initiativeId)}/folders/${folderId}`;

/** e.g. "/i/1/wikis/4/pages/11". */
export const wikiPageRoute = (
  initiativeId: number | null,
  wikiId: number,
  pageId: number
): string => `${toolDetailRoute(Tool.wiki, initiativeId, wikiId)}/pages/${pageId}`;

/** e.g. "/i/1/forms/3/responses/12": one response, read inside its form. */
export const formResponseRoute = (
  initiativeId: number | null,
  formId: number,
  responseId: number
): string => `${toolDetailRoute(Tool.form, initiativeId, formId)}/responses/${responseId}`;

/**
 * A file read inside the wiki it was put in, e.g.
 * "/i/12/wikis/3/files/8".
 *
 * Its own address stays what it always was — this one says "this file, as
 * a page of that wiki", which is what keeps the wiki's navigation standing
 * beside it.
 */
export const wikiFileRoute = (
  initiativeId: number | null,
  wikiId: number,
  fileId: number
): string => `${toolDetailRoute(Tool.wiki, initiativeId, wikiId)}/files/${fileId}`;

/**
 * Community-relative resolver route for an entity whose initiative isn't in hand,
 * e.g. "/go/file/42". The resolver reads the entity and replaces itself
 * with the canonical address.
 *
 * Use ONLY where the caller genuinely holds nothing but an id — a @mention, a
 * stored notification target. Anywhere the parent is already loaded, build the
 * real route: the resolver costs a round trip.
 */
export const entityRefRoute = (refType: string, id: number): string => `/go/${refType}/${id}`;

/** "calendar" → "calendar". The KEBAB SINGULAR: envelope
 * discriminator and entity-ref segment. */
export const toolKebabSingular = (tool: Tool): string => tool.replaceAll("_", "-");

/** Export endpoint (relative to /c/{communityId}), e.g. "/exports/calendar",
 * a built-in tool's or a tool plug-in's by its kind.
 * It takes the selection as `ids`. */
export const toolExportEndpoint = (tool: string): string => `/exports/${tool}`;

/** The envelope ``type`` discriminator a tool's single-entity export emits —
 * the same value its importer registers under: the kebab-singular. */
export const toolEnvelopeType = (tool: Tool): string => `initiative-${toolKebabSingular(tool)}`;

/** Inverse of {@link toolEnvelopeType}: which tool an envelope belongs to,
 * or null for an unknown/backup type. */
export const toolForEnvelopeType = (type: string): Tool | null =>
  BULK_EXPORT_TOOLS.find((tool) => toolEnvelopeType(tool) === type) ?? null;

/** nav.json label key, e.g. "calendars". Typed against the nav namespace
 * so `t(toolNavLabelKey(tool))` satisfies typed i18next — the drift test
 * asserts the key actually exists for every tool. */
export const toolNavLabelKey = (tool: Tool): ParseKeys<"nav"> =>
  toolCamelPlural(tool) as ParseKeys<"nav">;

/** nav.json create-label key, e.g. "createCalendar". */
export const toolCreateLabelKey = (tool: Tool): ParseKeys<"nav"> =>
  `create${toolPascalSingular(tool)}` as ParseKeys<"nav">;

/**
 * The forms of a kind's name (`common:kinds`) that wording about it is filled
 * in with: `{{kind}}` as a sentence starts with it, `{{thisKind}}` and
 * `{{kinds}}`. A kind is any addressable thing — a tool, or what lives in one
 * (mirrors backend `KINDS`) — and `messages_test` holds every locale to naming
 * each one.
 */
export const kindNames = (
  kind: string,
  t: (key: string) => string
): { kind: string; thisKind: string; kinds: string } => ({
  kind: t(`common:kinds.${kind}.name`),
  thisKind: t(`common:kinds.${kind}.this`),
  kinds: t(`common:kinds.${kind}.plural`),
});

/** Role permission key gating viewing a tool, by kind: a built-in tool's,
 *  e.g. "calendars_enabled", or a tool plug-in's, "<kind>:enabled". */
export const toolViewPermission = (kind: string): string =>
  isBuiltInTool(kind) ? `${toolPlural(kind)}_enabled` : `${kind}:enabled`;

/** Role permission key gating creating in a tool, by kind: a built-in tool's,
 *  e.g. "create_calendars", or a tool plug-in's, "<kind>:create". */
export const toolCreatePermission = (kind: string): string =>
  isBuiltInTool(kind) ? `create_${toolPlural(kind)}` : `${kind}:create`;

/**
 * The shape every tool's read schema shares where comments are concerned: the
 * row's id, the initiative it lives in (null for a community-level entity), and its
 * own comment switch. `tools_test.py` holds every tool's model and read schema
 * to carrying `comments_enabled`, so a tool entity satisfies this by
 * construction — which is what lets one panel serve all of them.
 */
export interface ToolCommentEntity {
  id: number;
  initiative_id?: number | null;
  comments_enabled?: boolean;
}

/**
 * The shape a relations panel needs off a tool's read schema: the row's id and
 * the initiative it lives in. Deliberately the same two fields
 * {@link ToolCommentEntity} opens with, so a tool page hands the same object to
 * both panels.
 */
export interface ToolRelationEntity {
  id: number;
  initiative_id?: number | null;
}

/** The built-in kinds a link can wait on to finish, and to start. A tool
 *  plug-in's item says whether it finishes in its tool's declaration. */
export const FINISHING_KINDS: ReadonlySet<string> = new Set(records.finishing_kinds);
export const STARTING_KINDS: ReadonlySet<string> = new Set(records.starting_kinds);

/** The built-in tools whose items carry the tool's own properties, each with
 *  the kind of those items: a project's tasks, a calendar's events. */
export const PROPERTY_ITEMS: Readonly<Record<string, string | undefined>> = Object.fromEntries(
  Object.entries(records.child_kinds).flatMap(([kind, { parent, properties }]) =>
    properties ? [[parent, kind]] : []
  )
);

/** An entity kind a tool holds: a task, an event, a page. */
export type ChildKind = keyof typeof records.child_kinds;

/**
 * The tool an entity that is not one of its own is addressed inside.
 *
 * A link is cached against a TOOL, so writing one from a child has to refresh
 * the container's copy: a task's is its project, an event's its calendar.
 */
export const PARENT_TOOL = Object.fromEntries(
  Object.entries(records.child_kinds).map(([kind, { parent }]) => [kind, parent])
) as Record<ChildKind, Tool>;

/**
 * Tools whose detail page does NOT carry a relations panel, and why. Stated as
 * an exclusion, like {@link NON_EXPORTABLE_TOOLS}, so a tool is linkable on its
 * own page by default and leaving one out has to be written down.
 */
export const NO_RELATIONS_PANEL: ReadonlySet<Tool> = new Set<Tool>([
  // A wiki already draws its links: every page shows the pages it points at and
  // the ones pointing back, read out of the `[[ ]]` in its body. A second panel
  // beside that one would be two answers to "what is this connected to", and
  // the one that writes itself is the better answer for a wiki.
  Tool.wiki,
]);

/**
 * Tools whose pages do NOT carry the activity drawer, and why. Stated as an
 * exclusion, like {@link NO_RELATIONS_PANEL}, so a tool's activity is beside it
 * by default and leaving one out has to be written down.
 */
export const NO_ACTIVITY_DRAWER: ReadonlySet<Tool> = new Set<Tool>([
  // A wiki's side of the page is its tree of pages, which is how it is read.
  Tool.wiki,
]);

/** Whether this tool's pages carry the activity drawer. */
export const showsActivity = (tool: Tool): boolean => !NO_ACTIVITY_DRAWER.has(tool);

/** Whether the initiative has this tool switched on, by kind. Every tool has
 *  a switch, a tool plug-in's too. */
export const isToolEnabled = (kind: string, initiative: InitiativeRead): boolean =>
  Boolean(initiative.tools[kind]);

/** Community-relative create target for a tool inside an initiative: the tool's
 *  own tab, with its create dialog open (`?create=true`). Callers prepend the
 *  community prefix (`useCommunityPath`). */
export const toolCreateTarget = (
  tool: Tool,
  initiativeId: number
): { to: string; search: Record<string, string> } => ({
  to: toolListRoute(tool, initiativeId),
  search: { create: "true" },
});
