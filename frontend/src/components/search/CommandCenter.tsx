import { useRouter } from "@tanstack/react-router";
import {
  BarChart3,
  CalendarDays,
  CheckSquare,
  CircleQuestionMark,
  FilePlus,
  House,
  LayoutGrid,
  LifeBuoy,
  Lightbulb,
  ListTodo,
  MessageSquare,
  MessageSquareHeart,
  Plus,
  Search,
  Settings,
  ShieldAlert,
  ShieldCheck,
  UserCog,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import { type SearchHit, Tool } from "@/api/generated/initiativeAPI.schemas";
import { openHelp } from "@/components/help/helpStore";
import { InitiativeMark } from "@/components/icons/InitiativeMark";
import { getOpenCreateTaskWizard } from "@/components/tasks/CreateTaskWizard";
import { useFeedback } from "@/components/tickets/FeedbackDialog";
import { useSecurityReporting } from "@/components/tickets/ReportSecurityProblem";
import { getOpenCreateToolWizard } from "@/components/tools/CreateToolWizard";
import { FolderPath } from "@/components/tools/folders/FolderPath";
import { MentionText } from "@/components/user/MentionText";
import { useAuth } from "@/hooks/useAuth";
import { useCommunities } from "@/hooks/useCommunities";
import { useHeldSurfaces } from "@/hooks/useCustomRoles";
import { useDirectMessagesEnabled } from "@/hooks/useDirectMessages";
import { useGlobalCreateAccess } from "@/hooks/useInitiativeAccess";
import { useRecents } from "@/hooks/usePersonalItems";
import { useCommunitySearch } from "@/hooks/useSearch";
import { useTasks } from "@/hooks/useTasks";
import { useHasFiledTickets } from "@/hooks/useTickets";
import { useUserSearch } from "@/hooks/useUsers";
import { communityPath, useCommunityPath } from "@/lib/communityUrl";
import { canAccessOperatorDashboard, canManagePlatformConfig } from "@/lib/permissions";
import { renderRecentIcon } from "@/lib/recentIcon";
import { recentRoute } from "@/lib/recentRoute";
import {
  categoryEntityTypes,
  DEFAULT_SEARCH_CATEGORY,
  FROM_SEARCH,
  hitIcon,
  isSearchCategory,
  SEARCH_CATEGORIES,
  type SearchCategory,
  searchHitPath,
  TOOL_ENTITY_TYPES,
} from "@/lib/searchResults";
import { PALETTE_TOOLS, TOOL_PALETTE } from "@/lib/toolPalette";
import { entityRefRoute, TOOL_ICONS } from "@/lib/tools";
import {
  getAvatarSrc,
  getInitialsForUser,
  getUrlHandle,
  getUserDisplayName,
} from "@/lib/userDisplay";
import { Avatar, AvatarFallback, AvatarImage } from "@/ui/avatar";
import {
  CommandDialog,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
} from "@/ui/command";
import { commandFilter } from "@/ui/lib/fuzzyMatch";
import { useDebouncedValue } from "@/ui/lib/useDebouncedValue";
import { Tabs } from "@/ui/tabs";

import { SearchCategoryTabs } from "./SearchCategoryTabs";
import { SearchSnippet, snippetMatches } from "./SearchSnippet";

// Module-level callback so other components can open the command center
let openCommandCenter: (() => void) | null = null;
export function getOpenCommandCenter() {
  return openCommandCenter;
}

/** How many people the palette offers at once — it is a way to reach one,
 *  not a roster. */
const PALETTE_MEMBER_LIMIT = 5;

/** How many results the palette shows before "See all results". */
const PALETTE_RESULT_LIMIT = 10;

/** The value of every row the search answered with. */
const RESULT_VALUE = "result-";

/**
 * Rows the search answered with always match: the server has already decided
 * they do, so they are shown in its order. Everything else is matched here,
 * against the words as typed.
 */
const paletteFilter = (value: string, search: string, keywords?: string[]): number =>
  value.startsWith(RESULT_VALUE) ? 1 : commandFilter(value, search, keywords);

export function CommandCenter() {
  const [open, setOpen] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  // Which slice of the community the results are from — the same three the results
  // page is split into, opening on the same one.
  const [scope, setScope] = useState<SearchCategory>(DEFAULT_SEARCH_CATEGORY);
  const { t } = useTranslation(["command", "common", "search"]);
  const router = useRouter();
  const { user } = useAuth();
  const { activeCommunity, activeCommunityId } = useCommunities();
  const globalCreate = useGlobalCreateAccess();
  const getCommunityPath = useCommunityPath();

  // Switch into "community-wide search" mode once the debounced query is at
  // least 2 characters. Single-character queries fire too noisily and rarely
  // narrow enough to be useful. If the raw input is already empty (e.g.
  // immediately after dialog close) treat the debounced value as empty too,
  // so a quick close+reopen within the 200 ms window doesn't briefly fall
  // into search mode against the stale prior query.
  const trimmedQuery = searchQuery.trim();
  const debouncedSearch = useDebouncedValue(trimmedQuery, 200);
  const effectiveSearch = trimmedQuery === "" ? "" : debouncedSearch;
  const isSearching = effectiveSearch.length >= 2;

  // Reset the input whenever the dialog closes so reopening starts fresh.
  const [wasOpen, setWasOpen] = useState(open);
  if (wasOpen !== open) {
    setWasOpen(open);
    if (!open) {
      setSearchQuery("");
      setScope(DEFAULT_SEARCH_CATEGORY);
    }
  }

  // Tab moves between the slices while there is something to search for, so the
  // hands stay on the query.
  //
  // Only forward, and only from the input: Shift+Tab is left alone, so focus
  // can still walk the dialog and reach the strip, the close button and
  // everything else by keyboard.
  useEffect(() => {
    if (!open || !isSearching) return;
    const handleTab = (event: KeyboardEvent) => {
      if (event.key !== "Tab" || event.shiftKey) return;
      const target = event.target as HTMLElement | null;
      if (!target?.hasAttribute("cmdk-input")) return;
      event.preventDefault();
      setScope((current) => {
        const next = SEARCH_CATEGORIES.indexOf(current) + 1;
        return SEARCH_CATEGORIES[next % SEARCH_CATEGORIES.length];
      });
    };
    document.addEventListener("keydown", handleTab);
    return () => document.removeEventListener("keydown", handleTab);
  }, [open, isSearching]);

  // Expose open callback for external triggers (e.g. sidebar button)
  useEffect(() => {
    openCommandCenter = () => setOpen(true);
    return () => {
      openCommandCenter = null;
    };
  }, []);

  // Keyboard shortcut. A key something focused has already taken (a link, in
  // the editor) is left to it.
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.defaultPrevented) return;
      if (e.key === "k" && (e.metaKey || e.ctrlKey)) {
        e.preventDefault();
        setOpen((prev) => !prev);
      }
    };
    document.addEventListener("keydown", handleKeyDown);
    return () => document.removeEventListener("keydown", handleKeyDown);
  }, []);

  // 3-finger tap to open on mobile/touch devices
  useEffect(() => {
    const handleTouchStart = (e: TouchEvent) => {
      if (e.touches.length === 3) {
        setOpen(true);
      }
    };
    document.addEventListener("touchstart", handleTouchStart);
    return () => document.removeEventListener("touchstart", handleTouchStart);
  }, []);

  // Data hooks — all use existing cached data except tasks which fetches when dialog opens
  const recentQuery = useRecents({ staleTime: 30_000 });
  // Searching asks the community index the question the search page asks, and
  // gets every kind of thing back — tasks, files, events, tags — ranked
  // together, by title and by what is written inside.
  // `null` for Members, who are not in the index: identity is shared across
  // communities while the index is per-community, so they are read from the
  // roster — the same split the results page makes.
  const scopeTypes = categoryEntityTypes(scope);
  const isMemberScope = scopeTypes === null;
  const resultsQuery = useCommunitySearch(
    {
      search: effectiveSearch,
      types: scopeTypes ?? TOOL_ENTITY_TYPES,
      page_size: PALETTE_RESULT_LIMIT,
    },
    { enabled: open && !!user && isSearching && !isMemberScope, staleTime: 30_000 }
  );
  const membersQuery = useUserSearch({
    search: effectiveSearch,
    pageSize: PALETTE_MEMBER_LIMIT,
    enabled: open && !!user && isSearching && isMemberScope,
  });
  // Whichever of the two the reader is on — the other is switched off, and a
  // switched-off question keeps the answer it was last given, which belongs to
  // the tab before this one. Only the scope being read may put rows on screen
  // or say there are none.
  const scopeQuery = isMemberScope ? membersQuery : resultsQuery;
  // Browsing (palette just opened): the user's own not-done tasks, most
  // recently updated — surfacing what they're actively working on. Fired once
  // on open, so the full list row is fine.
  const browseTasksQuery = useTasks(
    {
      page_size: 25,
      conditions: user
        ? [
            { field: "assignee_ids", op: "in_" as const, value: [user.id] },
            {
              field: "status_category",
              op: "in_" as const,
              value: ["backlog", "todo", "in_progress"],
            },
          ]
        : [],
      sort: "-updated_at",
    },
    { enabled: open && !!user && !isSearching, staleTime: 30_000 }
  );

  // Suggested = mixed-type recent items, ordered by ``viewed_at`` desc
  // (same payload that backs the layout tabs bar).
  const recentItems = recentQuery.data ?? [];
  // Browse rows carry their own community_id — a task in this list can come from
  // any community the user is in.
  const tasks = useMemo(
    () =>
      (browseTasksQuery.data?.items ?? []).map((task) => ({
        id: task.id,
        title: task.title,
        communityId: task.community_id ?? activeCommunityId,
      })),
    [browseTasksQuery.data, activeCommunityId]
  );

  // Only what has somewhere to go: an entry that cannot navigate is worse than
  // one that isn't offered.
  const hits = useMemo(
    () =>
      isMemberScope
        ? []
        : (resultsQuery.data?.items ?? [])
            .map((hit) => ({ hit, path: searchHitPath(hit) }))
            .filter((row): row is { hit: SearchHit; path: string } => row.path !== null),
    [resultsQuery.data, isMemberScope]
  );
  const closeMatches = !isMemberScope && hits.length > 0 && resultsQuery.data?.fuzzy === true;

  const members = isMemberScope ? (membersQuery.data?.items ?? []) : [];
  // Nothing is here, and that is this scope's own answer rather than a gap
  // before it arrives: a tab that found nobody says so instead of leaving the
  // rows before it standing. A question that never got an answer is a third
  // thing again — "nobody matched" would be a claim about a community nothing
  // has been read from.
  const scopeIsEmpty =
    members.length === 0 &&
    hits.length === 0 &&
    scopeQuery.isSuccess &&
    !scopeQuery.isPlaceholderData;

  // Anybody who runs any part of the community, a custom role included.
  const heldSurfaces = useHeldSurfaces();
  const showsCommunitySettings = Boolean(activeCommunity?.can.administer) || heldSurfaces.holdsAny;
  const dmEnabled = useDirectMessagesEnabled();
  const hasTickets = useHasFiledTickets();
  const securityReporting = useSecurityReporting();
  const feedback = useFeedback();
  const showPlatformSettings = canManagePlatformConfig(user);
  const showOperatorDashboard = canAccessOperatorDashboard(user);

  // Static pages
  const pages = useMemo(() => {
    const items = [
      { label: t("pages.home"), path: "/", icon: House },
      { label: t("pages.myCalendar"), path: "/my-calendar", icon: CalendarDays },
      { label: t("pages.myTools"), path: "/my-tools", icon: LayoutGrid },
      // Only where the deployment offers messaging: the palette is a way to
      // reach a page, and this one would answer that it is not here.
      ...(dmEnabled
        ? [{ label: t("pages.myMessages"), path: "/messages", icon: MessageSquare }]
        : []),
      ...(hasTickets ? [{ label: t("pages.myTickets"), path: "/my-tickets", icon: LifeBuoy }] : []),
      { label: t("pages.myStats"), path: "/user-stats", icon: BarChart3 },
      { label: t("pages.mySettings"), path: "/profile", icon: UserCog },
      {
        label: t("pages.allInitiatives"),
        path: getCommunityPath("/"),
        icon: InitiativeMark,
      },
    ];

    if (showsCommunitySettings) {
      items.push({
        label: t("pages.communitySettings"),
        path: getCommunityPath("/settings"),
        icon: Settings,
      });
    }

    if (showOperatorDashboard) {
      items.push({
        label: t("pages.operatorDashboard"),
        path: "/settings/operator",
        icon: ShieldCheck,
      });
    }

    if (showPlatformSettings) {
      items.push({
        label: t("pages.platformSettings"),
        path: "/settings/platform",
        icon: Settings,
      });
    }

    return items;
  }, [
    t,
    getCommunityPath,
    dmEnabled,
    hasTickets,
    showsCommunitySettings,
    showOperatorDashboard,
    showPlatformSettings,
  ]);

  const handleSelect = (path: string, state?: typeof FROM_SEARCH) => {
    setOpen(false);
    void router.navigate({ to: path, state });
  };

  return (
    <CommandDialog open={open} onOpenChange={setOpen} filter={paletteFilter}>
      <CommandInput
        value={searchQuery}
        onValueChange={setSearchQuery}
        placeholder={t("placeholder", {
          activeCommunityName: activeCommunity?.name ?? t("common:appName"),
        })}
      />
      {isSearching && (
        <Tabs
          value={scope}
          onValueChange={(next) => {
            if (isSearchCategory(next)) setScope(next);
          }}
        >
          <SearchCategoryTabs variant="strip">
            <span className="ml-auto pr-1 text-muted-foreground text-xs">
              {t("search:switchHint")}
            </span>
          </SearchCategoryTabs>
        </Tabs>
      )}

      <CommandList>
        <CommandEmpty>{t("noResults")}</CommandEmpty>

        {/* What the community index found — first, so the top hit is what Enter
            opens. The server has already decided these match, so their values
            start with RESULT_VALUE and paletteFilter never hides them. A hit
            found by what is written inside it shows the words that matched;
            a title match shows its title alone. A comment is found by its
            opening words, which can mention people. */}
        {isSearching && (
          <CommandGroup heading={t("groups.results")}>
            {closeMatches && (
              <div className="px-2 py-1.5 text-muted-foreground text-xs">
                {t("search:closeMatches", { query: effectiveSearch })}
              </div>
            )}
            {members.map((member) => (
              // A profile belongs to the person rather than to the community
              // the search ran in, so this leaves the community tree.
              <CommandItem
                key={`member-${member.id}`}
                value={`${RESULT_VALUE}member-${member.id}`}
                onSelect={() => handleSelect(`/u/${getUrlHandle(member)}`)}
              >
                <Avatar className="size-4">
                  <AvatarImage src={getAvatarSrc(member)} alt="" />
                  <AvatarFallback className="text-3xs">{getInitialsForUser(member)}</AvatarFallback>
                </Avatar>
                <span>{getUserDisplayName(member)}</span>
              </CommandItem>
            ))}
            {hits.map(({ hit, path }) => {
              const Icon = hitIcon(hit);
              return (
                <CommandItem
                  key={`result-${hit.entity_type}-${hit.entity_id}`}
                  value={`${RESULT_VALUE}${hit.entity_type}-${hit.entity_id}`}
                  onSelect={() =>
                    handleSelect(
                      activeCommunityId ? communityPath(activeCommunityId, path) : path,
                      FROM_SEARCH
                    )
                  }
                >
                  <Icon className="mt-0.5 self-start text-muted-foreground" />
                  <div className="min-w-0 flex-1">
                    <div className="truncate">
                      <MentionText text={hit.title} disableLink />
                    </div>
                    <FolderPath names={hit.folder_path} />
                    {hit.snippet && snippetMatches(hit.snippet) && (
                      <SearchSnippet snippet={hit.snippet} className="line-clamp-1 text-xs" />
                    )}
                  </div>
                </CommandItem>
              );
            })}
            {(scopeQuery.isError || scopeIsEmpty) && (
              <div className="py-3 text-center text-muted-foreground text-sm">
                {scopeQuery.isError ? t("search:failed.title") : t("noResults")}
              </div>
            )}
            {activeCommunityId !== null && (
              <CommandItem
                value={`${RESULT_VALUE}see-all`}
                onSelect={() =>
                  handleSelect(
                    `${getCommunityPath("/search")}?q=${encodeURIComponent(effectiveSearch)}` +
                      (scope === DEFAULT_SEARCH_CATEGORY ? "" : `&tab=${scope}`)
                  )
                }
              >
                <Search className="text-muted-foreground" />
                <span>{t("seeAllResults", { query: effectiveSearch })}</span>
              </CommandItem>
            )}
          </CommandGroup>
        )}

        {/* Actions — Help always, the rest only when the user can land its
            wizard or form somewhere. Each is found by the words it shows,
            in whatever language those are. */}
        <CommandGroup heading={t("groups.actions")}>
          {globalCreate.task && (
            <CommandItem
              value="action-add-task"
              keywords={[t("actions.addTask")]}
              onSelect={() => {
                setOpen(false);
                getOpenCreateTaskWizard()?.();
              }}
            >
              <Plus className="text-muted-foreground" />
              <span>{t("actions.addTask")}</span>
            </CommandItem>
          )}
          {globalCreate.tool && (
            <CommandItem
              value="action-add-file"
              keywords={[t("actions.addFile")]}
              onSelect={() => {
                setOpen(false);
                getOpenCreateToolWizard(Tool.file)?.();
              }}
            >
              <FilePlus className="text-muted-foreground" />
              <span>{t("actions.addFile")}</span>
            </CommandItem>
          )}
          {(securityReporting.form || securityReporting.contact) && (
            <CommandItem
              value="action-report-security-problem"
              keywords={[t("actions.reportSecurityProblem")]}
              onSelect={() => {
                setOpen(false);
                void router.navigate({ to: "/my-tickets", search: { report: "security" } });
              }}
            >
              <ShieldAlert className="text-muted-foreground" />
              <span>{t("actions.reportSecurityProblem")}</span>
            </CommandItem>
          )}
          <CommandItem
            value="action-help"
            keywords={[t("common:help")]}
            onSelect={() => {
              setOpen(false);
              openHelp();
            }}
          >
            <CircleQuestionMark className="text-muted-foreground" />
            <span>{t("common:help")}</span>
          </CommandItem>
          {feedback.offered && (
            <CommandItem
              value="action-send-feedback"
              keywords={[t("actions.sendFeedback")]}
              onSelect={() => {
                setOpen(false);
                feedback.open();
              }}
            >
              <MessageSquareHeart className="text-muted-foreground" />
              <span>{t("actions.sendFeedback")}</span>
            </CommandItem>
          )}
          {feedback.openIdeas && (
            <CommandItem
              value="action-suggestions"
              keywords={[t("actions.suggestions")]}
              onSelect={() => {
                setOpen(false);
                feedback.openIdeas?.();
              }}
            >
              <Lightbulb className="text-muted-foreground" />
              <span>{t("actions.suggestions")}</span>
            </CommandItem>
          )}
        </CommandGroup>

        {/* Suggested — mixed recents across projects/files/counter groups.
            Browsing only: once there is a query, the index answers. */}
        {!isSearching && recentItems.length > 0 && (
          <CommandGroup heading={t("groups.suggested")}>
            {recentItems.slice(0, 5).map((item) => (
              <CommandItem
                key={`suggested-${item.community_id}-${item.entity_type}-${item.entity_id}`}
                value={`suggested-${item.community_id}-${item.entity_type}-${item.entity_id}-${item.name}`}
                keywords={[item.name]}
                onSelect={() => handleSelect(recentRoute(item))}
              >
                {renderRecentIcon(item) ?? <ListTodo className="text-muted-foreground" />}
                <span>{item.name}</span>
              </CommandItem>
            ))}
          </CommandGroup>
        )}

        {/* Pages */}
        <CommandGroup heading={t("groups.pages")}>
          {pages.map((page) => (
            <CommandItem
              key={`page-${page.path}`}
              value={`page-${page.label}`}
              onSelect={() => handleSelect(page.path)}
            >
              <page.icon className="text-muted-foreground" />
              <span>{page.label}</span>
            </CommandItem>
          ))}
        </CommandGroup>

        {/* Browsing only: one group per tool, and the tasks you are working
            on. While searching, the index answers for every kind at once —
            these would repeat it a tool at a time. */}
        {!isSearching &&
          PALETTE_TOOLS.map((tool) => (
            <ToolPaletteGroup
              key={tool}
              tool={tool}
              enabled={open && !!user}
              activeCommunityId={activeCommunityId}
              onSelect={handleSelect}
            />
          ))}

        {!isSearching && (
          <CommandGroup heading={t("groups.tasks")}>
            {tasks.map((task) => (
              <CommandItem
                key={`task-${task.id}`}
                value={`task-${task.id}-${task.title}`}
                onSelect={() =>
                  handleSelect(
                    // Cross-community rows carry no initiative, so the resolver
                    // works out the address on the way in.
                    task.communityId
                      ? communityPath(task.communityId, entityRefRoute("task", task.id))
                      : entityRefRoute("task", task.id)
                  )
                }
              >
                <CheckSquare className="text-muted-foreground" />
                <span>{task.title}</span>
              </CommandItem>
            ))}
          </CommandGroup>
        )}
      </CommandList>
    </CommandDialog>
  );
}

/**
 * One command-palette group for one tool — its own component so each tool's
 * palette source hook runs at a stable component boundary. Renders nothing
 * when the tool's heading resolves to null (e.g. no advanced-tool runtime
 * config).
 */
function ToolPaletteGroup({
  tool,
  enabled,
  activeCommunityId,
  onSelect,
}: {
  tool: (typeof PALETTE_TOOLS)[number];
  enabled: boolean;
  activeCommunityId: number | null;
  onSelect: (path: string) => void;
}) {
  const heading = TOOL_PALETTE[tool].useHeading();
  const items = TOOL_PALETTE[tool].useItems({ enabled });
  if (heading === null) return null;
  const Icon = TOOL_ICONS[tool];
  return (
    <CommandGroup heading={heading}>
      {items.map((item) => (
        <CommandItem
          key={`${tool}-${item.id}`}
          value={`${tool}-${item.id}-${item.label}`}
          keywords={item.keywords}
          onSelect={() =>
            onSelect(activeCommunityId ? communityPath(activeCommunityId, item.path) : item.path)
          }
        >
          {item.icon ?? <Icon className="text-muted-foreground" />}
          <span>{item.label}</span>
        </CommandItem>
      ))}
    </CommandGroup>
  );
}
