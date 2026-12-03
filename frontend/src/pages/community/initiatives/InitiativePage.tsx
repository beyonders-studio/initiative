import { Link, Navigate } from "@tanstack/react-router";
import { Info, SearchX, Settings } from "lucide-react";
import { type ComponentType, type CSSProperties, Suspense, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import { Tool } from "@/api/generated/initiativeAPI.schemas";
import { Markdown } from "@/components/markdown/Markdown";
import { useCommunities } from "@/hooks/useCommunities";
import { useCommunityPlugins } from "@/hooks/useCommunityPlugins";
import { useInitiative } from "@/hooks/useInitiatives";
import { useRouteId } from "@/hooks/useRouteId";
import { useCommunityPath } from "@/lib/communityUrl";
import { resolveInitiativeColor } from "@/lib/initiativeColors";
import { selectInstalledTools, toolPluginListRoute, toolText } from "@/lib/toolPlugins";
import { initiativeRoute, TOOLS, toolCamelPlural, toolListRoute } from "@/lib/tools";
import { CalendarsView } from "@/pages/community/tools/calendars/CalendarsPage";
import { ContactsView } from "@/pages/community/tools/contacts/ContactsPage";
import { DashboardsView } from "@/pages/community/tools/dashboards/DashboardsPage";
import { FilesView } from "@/pages/community/tools/files/FilesPage";
import { FormsView } from "@/pages/community/tools/forms/FormsPage";
import { PostsView } from "@/pages/community/tools/posts/PostsPage";
import { ProjectsView } from "@/pages/community/tools/projects/ProjectsPage";
import { ToolIndexPage } from "@/pages/community/tools/ToolIndexPage";
import { WikisView } from "@/pages/community/tools/wikis/WikisPage";
import { Button } from "@/ui/button";
import { cn } from "@/ui/lib/utils";
import { PageHeaderSkeleton, SkeletonRegion, ToolListSkeleton } from "@/ui/page-skeletons";
import { StatusMessage } from "@/ui/status-message";
import { Tabs, TabsBar, TabsContent, TabsTrigger } from "@/ui/tabs";

import { InitiativeMembersPeek } from "./InitiativeMembersPeek";

type ToolViewProps = { fixedInitiativeId: number; canCreate: boolean };

// Each tool's list view. A new tool adds one line here (the drift test
// asserts every tool has an entry); the tab ORDER is not restated — it is the
// registry's canonical order, so these tabs read in the same sequence as the
// community home's tool rail.
const TOOL_VIEWS: Record<Tool, ComponentType<ToolViewProps>> = {
  [Tool.project]: ProjectsView,
  [Tool.file]: FilesView,
  [Tool.calendar]: CalendarsView,
  [Tool.dashboard]: DashboardsView,
  [Tool.post]: PostsView,
  [Tool.wiki]: WikisView,
  [Tool.contact]: ContactsView,
  [Tool.form]: FormsView,
};

const TOOL_TABS: Array<[Tool, ComponentType<ToolViewProps>]> = TOOLS.map((tool) => [
  tool,
  TOOL_VIEWS[tool],
]);

export const TOOL_TAB_VIEWS: ReadonlyMap<Tool, ComponentType<ToolViewProps>> = new Map(TOOL_TABS);

export interface InitiativeDetailPageProps {
  /** The tool tab the URL names, a built-in tool or a tool plug-in's kind.
   *  Omitted on the bare initiative route, where the page falls back to the
   *  first tab this member can see. */
  tool?: string;
}

/** One tool's tab: its kind, its name, where it leads, and its list: a
 *  built-in tool's view, or for an installed tool the index page every tool
 *  without a page of its own lists in. */
type ToolTab = { kind: string; label: string; to: string; View?: ComponentType<ToolViewProps> };

export const InitiativePage = ({ tool }: InitiativeDetailPageProps = {}) => {
  const initiativeId = useRouteId("initiativeId");
  const gp = useCommunityPath();
  const { t, i18n } = useTranslation(["initiatives", "common", "plugins"]);
  const { activeCommunity } = useCommunities();
  const communityAdminLabel = t("settings.communityAdminRole");

  // Addressed by id, not picked out of the caller's own list: a community admin
  // reaches every initiative in their community whether or not they have joined it,
  // and the endpoint answers 404 to anyone the row is not visible to.
  const initiativeQuery = useInitiative(initiativeId);
  const initiative = initiativeQuery.data ?? null;
  const isCommunityAdmin = Boolean(activeCommunity?.can.administer_content);
  const canManageInitiative = Boolean(initiative?.can.manage);

  const installs = useCommunityPlugins({ select: selectInstalledTools });
  const installedTools = installs.data;

  // A tool's tab renders when its permission allows viewing it (the backend
  // already folds in the initiative's master switches): the built-in tools,
  // then the tools the community's plug-ins declare.
  const tabs = useMemo<ToolTab[]>(() => {
    if (!initiative) return [];
    const viewable = initiative.can.view;
    return [
      ...TOOL_TABS.map(
        ([tabTool, View]): ToolTab => ({
          kind: tabTool,
          label: t(`detail.${toolCamelPlural(tabTool)}` as never),
          to: toolListRoute(tabTool, initiative.id),
          View,
        })
      ),
      ...(installedTools ?? []).map(
        (installed): ToolTab => ({
          kind: installed.kind,
          label: toolText(installed.name, i18n.language),
          to: toolPluginListRoute(initiative.id, installed.kind),
        })
      ),
    ].filter((tab) => viewable.includes(tab.kind));
  }, [initiative, installedTools, t, i18n.language]);
  const availableTabs = tabs.map((tab) => tab.kind);

  // The path names the tab, so it is shareable and survives a reload. A tool
  // this member can't view falls back to the first one they can, rather than
  // dead-ending a bookmark the moment a permission changes — the same rule My
  // Tools applies to its `?tool=` param.
  const activeTab =
    tool && availableTabs.includes(tool) ? tool : (availableTabs[0] ?? (Tool.project as string));

  const memberCount = initiative?.member_count ?? 0;

  const [descriptionOpen, setDescriptionOpen] = useState(false);

  const roleBadgeLabel =
    initiative?.role_display_name ?? (isCommunityAdmin ? communityAdminLabel : null);

  if (initiativeId === null) {
    return <Navigate to={gp("/")} replace />;
  }

  // Until the installs are known no tab is picked: the URL may name a tool
  // plug-in's, and the first tab might be one.
  if (initiativeQuery.isLoading || installs.isLoading) {
    // Its header, the tool tabs, and the first tab's list.
    return (
      <SkeletonRegion className="space-y-4 sm:space-y-6">
        <PageHeaderSkeleton dot description meta action tabs={TOOLS.length} />
        <ToolListSkeleton className="pt-2" />
      </SkeletonRegion>
    );
  }

  if (!initiative) {
    return (
      <StatusMessage
        icon={<SearchX />}
        title={t("detail.notFound")}
        description={t("detail.notFoundDescription")}
        backTo={gp("/")}
        backLabel={t("detail.backToInitiatives")}
      />
    );
  }

  // A tab the built-in tools do not name is a tool plug-in's, which is not
  // given up for another while the installs could not be read; a refresh
  // that fails keeps the installs it had.
  if (installs.isError && !installs.data && tool && !TOOL_TAB_VIEWS.has(tool as Tool)) {
    return (
      <StatusMessage
        title={t("plugins:tool.installsLoadError")}
        onRetry={() => void installs.refetch()}
      />
    );
  }

  const color = resolveInitiativeColor(initiative.color);

  // If user has no access to any features, show a message
  if (availableTabs.length === 0) {
    return (
      <div className="space-y-6">
        <div className="border-l-2 pl-4" style={{ borderColor: color }}>
          <h1 className="font-semibold text-3xl tracking-tight">{initiative.name}</h1>
          <p className="mt-2 text-muted-foreground">{t("detail.noAccess")}</p>
        </div>
      </div>
    );
  }

  // Local Suspense fallback for tab content — keeps the placeholder below the
  // tabs while a lazily-loaded i18n namespace (events)
  // resolves, instead of letting the suspension bubble up to a full-page
  // fallback.
  const tabFallback = (
    <SkeletonRegion className="mt-6">
      <ToolListSkeleton />
    </SkeletonRegion>
  );

  const description = initiative.description ? (
    <Markdown content={initiative.description} className="text-muted-foreground" />
  ) : null;

  return (
    <div className="space-y-6">
      {/* The header is context, not content. On a phone it is the title, the
          settings gear and who is here; the description sits one tap away
          rather than pushing the tool's list off screen. The row never wraps —
          a long name wraps its own text instead (it can shrink past its
          content, hence min-w-0), so the gear stays put. */}
      <div className="flex items-start justify-between gap-4">
        {/* The initiative's colour as a rule down the side of its name: the
            line the sidebar draws under the same initiative's tools. */}
        <div className="min-w-0 flex-1 border-l-2 pl-4" style={{ borderColor: color }}>
          <div className="flex items-start gap-1">
            <h1 className="min-w-0 break-words font-semibold text-3xl tracking-tight">
              {initiative.name}
            </h1>
            {/* On a phone the description waits behind a small toggle beside
                the name, so it costs no row until somebody asks for it. */}
            {description ? (
              <Button
                type="button"
                variant="ghost"
                size="icon"
                className={cn(
                  "mt-1.5 h-6 w-6 shrink-0 rounded-full text-muted-foreground sm:hidden",
                  descriptionOpen && "bg-accent text-foreground"
                )}
                aria-expanded={descriptionOpen}
                aria-label={t("common:description")}
                onClick={() => setDescriptionOpen((open) => !open)}
              >
                <Info className="h-3.5 w-3.5" />
              </Button>
            ) : null}
          </div>
          {description ? (
            <div className={cn("mt-2 sm:block", !descriptionOpen && "hidden")}>{description}</div>
          ) : null}
          {/* One quiet line: the reader's role here, then who else is. Words in
              a row rather than a pill and a count strip, shown at every width:
              who is here is the point of the place. */}
          <p className="mt-2 flex flex-wrap items-center gap-x-1.5 gap-y-1 text-muted-foreground text-sm">
            {roleBadgeLabel ? (
              <>
                <span>{roleBadgeLabel}</span>
                <span aria-hidden>·</span>
              </>
            ) : null}
            {/* A guest given items here reads its headcount and nobody in it. */}
            {initiative.can.roster ? (
              <InitiativeMembersPeek initiativeId={initiative.id} memberCount={memberCount} />
            ) : (
              <span>{t("detail.member", { count: memberCount })}</span>
            )}
          </p>
        </div>
        <div className="flex shrink-0 flex-wrap gap-2">
          {canManageInitiative ? (
            <Button
              variant="outline"
              // Icon-only on a phone: the gear is unambiguous next to a title,
              // and the label is the widest thing in the header row.
              className="max-sm:h-9 max-sm:w-9 max-sm:p-0"
              asChild
            >
              <Link
                to={gp(`${initiativeRoute(initiative.id)}/settings`)}
                aria-label={t("detail.initiativeSettings")}
              >
                <Settings className="h-4 w-4" />
                <span className="hidden sm:inline">{t("detail.initiativeSettings")}</span>
              </Link>
            </Button>
          ) : null}
        </div>
      </div>

      <Tabs value={activeTab}>
        {/* Words on a rule rather than a pill bar, the open one underlined in
            the initiative's colour — the same colour as the rule by its name. */}
        <TabsBar
          className="h-auto gap-5 rounded-none border-b bg-transparent p-0"
          style={{ "--initiative": color } as CSSProperties}
        >
          {tabs.map((tab) => (
            <TabsTrigger
              key={tab.kind}
              value={tab.kind}
              className="-mb-px rounded-none border-transparent border-b-2 px-0 pt-1 pb-2 data-[state=active]:border-(--initiative) data-[state=active]:bg-transparent data-[state=active]:shadow-none"
              asChild
            >
              {/* A real link, so a tab is shareable and answers the back
                    button. `search={{}}` clears the page cursor: all six tabs
                    now share one search schema, so a ?page from the projects tab
                    would otherwise follow the reader into files. */}
              <Link to={gp(tab.to)} search={{}}>
                {tab.label}
              </Link>
            </TabsTrigger>
          ))}
        </TabsBar>
        {tabs.map((tab) => (
          <TabsContent key={tab.kind} value={tab.kind} className="mt-6">
            <Suspense fallback={tabFallback}>
              {tab.View === undefined ? (
                <ToolIndexPage
                  key={`${tab.kind}-${initiative.id}`}
                  tool={tab.kind}
                  fixedInitiativeId={initiative.id}
                  canCreate={initiative.can.create.includes(tab.kind)}
                />
              ) : (
                <tab.View
                  key={`${tab.kind}-${initiative.id}`}
                  fixedInitiativeId={initiative.id}
                  canCreate={initiative.can.create.includes(tab.kind)}
                />
              )}
            </Suspense>
          </TabsContent>
        ))}
      </Tabs>
    </div>
  );
};
