import { Capacitor } from "@capacitor/core";
import { Link, useRouter } from "@tanstack/react-router";
import {
  ArrowRight,
  Blocks,
  Bookmark,
  BookmarkMinus,
  CircleChevronRight,
  ExternalLink,
  Link as LinkIcon,
  type LucideIcon,
  MoreVertical,
  PinOff,
  Settings,
  ShieldAlert,
} from "lucide-react";
import { Fragment, memo, type ReactNode, useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import type {
  CommunityPluginRead,
  InitiativePinRead,
  InitiativeRead,
} from "@/api/generated/initiativeAPI.schemas";
import { Tool } from "@/api/generated/initiativeAPI.schemas";
import { useSentLink } from "@/components/access/SendTo";
import { UnreadDot } from "@/components/notifications/UnreadDot";
import { PinIcon, pinSettingsRoute, pinTarget } from "@/components/sidebar/pinnedTool";
import { SidebarMenu, SidebarMenuButton, SidebarMenuItem } from "@/components/sidebar/sidebar";
import { CreateLink, ToolCreateButton } from "@/components/tools/ToolCreateButton";
import { useCopyLink } from "@/hooks/useCopyLink";
import { useUnpinTool } from "@/hooks/useInitiativePins";
import { useIsBookmarked, useToggleBookmark } from "@/hooks/usePersonalItems";
import { useUnreadTree } from "@/hooks/useUnreadTree";
import { communityPath } from "@/lib/communityUrl";
import { resolveInitiativeColor } from "@/lib/initiativeColors";
import { initiativePluginPath } from "@/lib/pluginSurfaces";
import type { RecentKey } from "@/lib/recentRoute";
import { getItem, setItem } from "@/lib/storage";
import { installedTools, toolPluginListRoute, toolText } from "@/lib/toolPlugins";
import {
  initiativeRoute,
  SIDEBAR_TOOLS,
  TOOL_ICONS,
  toolListRoute,
  toolNavLabelKey,
} from "@/lib/tools";
import { resolveArtworkUrl } from "@/lib/uploadUrl";
import { Button } from "@/ui/button";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/ui/collapsible";
import { ContextMenuArea, ContextMenuContent } from "@/ui/context-menu";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/ui/dropdown-menu";
import { cn } from "@/ui/lib/utils";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/ui/tooltip";

export interface InitiativeSectionProps {
  initiative: InitiativeRead;
  /** The tools the initiative pins, in its order, that the reader can open. */
  pins: InitiativePinRead[];
  /** The tool the address names, which its pin shows as open. */
  activeTool: RecentKey | null;
  /** Per-tool sidebar counts. Every in-app list tool shows one — the rows all
   *  present the same way; a hand-off (embedded) tool has no list to count. */
  /** One count per tool. Required keys, not `Partial`: a tool left out of
   *  this map renders a permanent 0 with nothing to catch it. */
  counts: Record<Tool, number>;
  /** The community's installed plug-ins. Those declaring a surface for this reader
   *  inside an initiative get a row here, drawn from the same one install. */
  plugins: CommunityPluginRead[];
  activeCommunityId: number | null;
  /** Changing this value re-syncs the open/closed state from storage. */
  collapseKey?: number;
}

/** A browser tab, which neither the desktop app nor a phone has. */
const opensTabs = !Capacitor.isNativePlatform();

/**
 * A pinned tool's menu, from its ⋯ and from a right click or a long press. A
 * pin says only whether the reader may change the tool, so this holds what
 * needs no more than that rather than asking after every pin's own.
 */
const PinMenuItems = ({ pin, unpins }: { pin: InitiativePinRead; unpins: boolean }) => {
  const { t } = useTranslation(["common", "access", "nav"]);
  const router = useRouter();
  const target = pinTarget(pin);
  const settings = pinSettingsRoute(pin);
  const bookmarked = useIsBookmarked(pin.entity_type, pin.entity_id);
  const bookmark = useToggleBookmark();
  const unpin = useUnpinTool();
  const copyLink = useCopyLink();
  const link = useSentLink(pin.entity_type, pin.entity_id);
  return (
    <>
      <DropdownMenuItem asChild>
        {target.external ? (
          <a href={target.href} target="_blank" rel="noopener noreferrer">
            <ExternalLink />
            {t("common:itemMenu.open")}
          </a>
        ) : (
          <Link to={target.href}>
            <ArrowRight />
            {t("common:itemMenu.open")}
          </Link>
        )}
      </DropdownMenuItem>
      {opensTabs && !target.external ? (
        <DropdownMenuItem asChild>
          <a href={router.buildLocation({ to: target.href }).href} target="_blank" rel="noopener">
            <ExternalLink />
            {t("common:itemMenu.openInNewTab")}
          </a>
        </DropdownMenuItem>
      ) : null}
      {settings ? (
        <>
          <DropdownMenuSeparator />
          <DropdownMenuItem asChild>
            <Link to={settings}>
              <Settings />
              {t("nav:toolSettings")}
            </Link>
          </DropdownMenuItem>
        </>
      ) : null}
      <DropdownMenuSeparator />
      {unpins ? (
        <DropdownMenuItem
          disabled={unpin.isPending}
          onSelect={() =>
            unpin.mutate({
              initiativeId: pin.initiative_id,
              kind: pin.entity_type,
              entityId: pin.entity_id,
            })
          }
        >
          <PinOff />
          {t("common:pin.remove")}
        </DropdownMenuItem>
      ) : null}
      <DropdownMenuItem
        disabled={bookmark.isPending}
        onSelect={() =>
          bookmark.mutate({
            tool: pin.entity_type,
            entityId: pin.entity_id,
            next: !bookmarked,
            name: pin.name,
            initiativeId: pin.initiative_id,
          })
        }
      >
        {bookmarked ? <BookmarkMinus /> : <Bookmark />}
        {t(bookmarked ? "common:bookmark.remove" : "common:bookmark.add")}
      </DropdownMenuItem>
      <DropdownMenuItem onSelect={() => void copyLink(link)}>
        <LinkIcon />
        {t("access:send.copyLink")}
      </DropdownMenuItem>
    </>
  );
};

export const InitiativeSection = memo(
  ({
    initiative,
    pins,
    activeTool,
    counts,
    plugins,
    activeCommunityId,
    collapseKey,
  }: InitiativeSectionProps) => {
    const { t, i18n } = useTranslation(["nav", "plugins", "initiatives"]);
    // The same signal the community rail carries, one level in and then one
    // more: a dot on the initiative, and on the tool inside it.
    const unread = useUnreadTree();
    // Helper to create community-scoped paths
    const gp = (path: string) =>
      activeCommunityId ? communityPath(activeCommunityId, path) : path;
    /** Whether a tool's row renders at all. */
    const showTool = (tool: Tool): boolean => initiative.can.view.includes(tool);

    /** Whether to surface a create affordance for a tool. */
    const canCreateTool = (tool: Tool): boolean => initiative.can.create.includes(tool);

    // The tools the community's tool plug-ins declare that this reader may
    // open here, which the server says as it says a built-in tool's.
    const tools = useMemo(() => installedTools(plugins), [plugins]);
    const pluginTools = tools.filter((tool) => initiative.can.view.includes(tool.kind));
    const builtInTools = SIDEBAR_TOOLS.filter(showTool);

    /** One tool's row, a built-in tool's or a tool plug-in's: its unread dot,
     *  its count where the sidebar counts it, and its add button. */
    const toolRowOf = ({
      kind,
      Icon,
      label,
      to,
      count,
      create,
    }: {
      kind: string;
      Icon: LucideIcon;
      label: string;
      to: string;
      count?: number;
      create: ReactNode;
    }) => (
      <SidebarMenuItem key={kind}>
        <div className="group/tool flex w-full min-w-0 items-center gap-1">
          <SidebarMenuButton asChild size="sm" className="min-w-0 flex-1">
            <Link to={gp(to)} className="flex min-w-0 items-center gap-2">
              <Icon className="h-4 w-4" />
              <span className="min-w-0 flex-1 truncate">{label}</span>
              {unread.hasTool(activeCommunityId, initiative.id, kind) ? <UnreadDot /> : null}
              {count === undefined ? null : (
                <span className="text-muted-foreground text-xs">{count}</span>
              )}
            </Link>
          </SidebarMenuButton>
          {create}
        </div>
      </SidebarMenuItem>
    );

    /** One built-in tool's row. */
    const toolRow = (tool: Tool) =>
      toolRowOf({
        kind: tool,
        Icon: TOOL_ICONS[tool],
        label: t(toolNavLabelKey(tool)),
        to: toolListRoute(tool, initiative.id),
        count: counts[tool] ?? 0,
        create: canCreateTool(tool) && (
          <ToolCreateButton tool={tool} initiativeId={initiative.id} variant="icon" />
        ),
      });

    // Each tool's pins, beneath its own row, in the initiative's order: the
    // same for everyone in it, less what the reader cannot open. Drawn the way
    // a project under the projects row always was.
    const pinsByKind = useMemo(() => {
      const map = new Map<string, InitiativePinRead[]>();
      for (const pin of pins) {
        const list = map.get(pin.entity_type) ?? [];
        list.push(pin);
        map.set(pin.entity_type, list);
      }
      return map;
    }, [pins]);

    /** One pinned tool's row. */
    const pinRow = (pin: InitiativePinRead) => {
      const target = pinTarget(pin);
      const settings = pinSettingsRoute(pin);
      return (
        <SidebarMenuItem key={`${pin.entity_type}:${pin.entity_id}`} data-menu-item={pin.id}>
          <div className="group/project flex w-full min-w-0 items-center gap-1">
            <SidebarMenuButton
              asChild
              size="sm"
              className="min-w-0 flex-1"
              isActive={
                !target.external &&
                activeTool?.entityType === pin.entity_type &&
                activeTool.entityId === pin.entity_id
              }
            >
              {target.external ? (
                <a
                  href={target.href}
                  target="_blank"
                  rel="noopener noreferrer"
                  aria-label={t("initiatives:pins.opensInNewTab", { name: pin.name })}
                  className="flex min-w-0 items-center gap-2"
                >
                  <PinIcon pin={pin} />
                  <span className="min-w-0 flex-1 truncate">{pin.name}</span>
                  <ExternalLink className="h-3 w-3 shrink-0 text-muted-foreground" />
                </a>
              ) : (
                <Link to={target.href} className="flex min-w-0 items-center gap-2">
                  <PinIcon pin={pin} />
                  <span className="min-w-0 flex-1 truncate">{pin.name}</span>
                </Link>
              )}
            </SidebarMenuButton>
            {settings && (
              <>
                {/* Desktop: Show hover-reveal settings button */}
                <Tooltip delayDuration={300}>
                  <TooltipTrigger asChild>
                    <Button
                      variant="ghost"
                      size="icon"
                      className="hidden h-6 w-0 shrink-0 overflow-hidden p-0 opacity-0 transition-all group-hover/project:w-6 group-hover/project:opacity-100 motion-reduce:transition-none md:flex"
                      asChild
                    >
                      <Link to={settings} aria-label={t("toolSettings")}>
                        <Settings className="h-3 w-3" />
                      </Link>
                    </Button>
                  </TooltipTrigger>
                  <TooltipContent side="top">
                    <p>{t("toolSettings")}</p>
                  </TooltipContent>
                </Tooltip>

                {/* Mobile: Show three-dot menu. modal={false}: a modal
                    dropdown nested in the non-modal mobile sidebar
                    drawer dismisses the drawer on open (matches the
                    user-footer dropdown). */}
                <DropdownMenu modal={false}>
                  <DropdownMenuTrigger asChild>
                    <Button
                      variant="ghost"
                      size="icon"
                      className="h-6 w-6 shrink-0 md:hidden"
                      aria-label={t("toolActions")}
                    >
                      <MoreVertical className="h-4 w-4" />
                    </Button>
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="end" className="w-48">
                    <PinMenuItems pin={pin} unpins={initiative.can.manage} />
                  </DropdownMenuContent>
                </DropdownMenu>
              </>
            )}
          </div>
        </SidebarMenuItem>
      );
    };

    /** The pins under one tool's row. */
    const pinRows = (kind: string) => (pinsByKind.get(kind) ?? []).map(pinRow);

    // Plug-ins offering this reader a surface inside *this* initiative, as the
    // server computed it for them.
    const pluginRows = plugins
      .map((plugin) => ({ plugin, path: initiativePluginPath(plugin, initiative.id) }))
      .filter((row): row is { plugin: CommunityPluginRead; path: string } => row.path !== null);

    // Load initial state from storage, default to true if not found
    const [isOpen, setIsOpen] = useState(() => {
      try {
        const stored = getItem("initiative-collapsed-states");
        if (stored) {
          const states = JSON.parse(stored) as Record<number, boolean>;
          return states[initiative.id] ?? true;
        }
      } catch {
        // Ignore parsing errors
      }
      return true;
    });

    // Save state to storage whenever it changes
    useEffect(() => {
      try {
        const stored = getItem("initiative-collapsed-states");
        const states = stored ? (JSON.parse(stored) as Record<number, boolean>) : {};
        states[initiative.id] = isOpen;
        setItem("initiative-collapsed-states", JSON.stringify(states));
      } catch {
        // Ignore storage errors
      }
    }, [isOpen, initiative.id]);

    // Re-sync from storage when collapseKey changes (collapse/expand all)
    useEffect(() => {
      if (collapseKey === undefined) return;
      try {
        const stored = getItem("initiative-collapsed-states");
        if (stored) {
          const states = JSON.parse(stored) as Record<number, boolean>;
          setIsOpen(states[initiative.id] ?? true);
        }
      } catch {
        // Ignore parsing errors
      }
    }, [collapseKey, initiative.id]);

    // What the initiative's phone-only ⋯ holds, which a right click or a long
    // press on its row opens on every device.
    const initiativeItems = (
      <>
        <DropdownMenuItem asChild>
          <Link to={gp(`${initiativeRoute(initiative.id)}/settings`)}>
            <Settings className="h-4 w-4" />
            {t("initiativeSettings")}
          </Link>
        </DropdownMenuItem>
        {SIDEBAR_TOOLS.filter(canCreateTool).map((tool) => (
          <ToolCreateButton
            key={tool}
            tool={tool}
            initiativeId={initiative.id}
            variant="menu-item"
          />
        ))}
      </>
    );

    const menuOf = (key: string) => {
      if (key === "initiative") {
        return <ContextMenuContent className="w-48">{initiativeItems}</ContextMenuContent>;
      }
      const pin = pins.find((entry) => String(entry.id) === key);
      return pin ? (
        <ContextMenuContent className="w-48">
          <PinMenuItems pin={pin} unpins={initiative.can.manage} />
        </ContextMenuContent>
      ) : null;
    };

    return (
      <ContextMenuArea menu={menuOf}>
        <div>
          <Collapsible open={isOpen} onOpenChange={setIsOpen}>
            <div
              className="group/initiative flex min-w-0 items-center gap-1"
              data-menu-item={initiative.can.manage ? "initiative" : undefined}
            >
              <div className="flex min-w-0 flex-1 items-center">
                <CollapsibleTrigger asChild>
                  <Button
                    variant="ghost"
                    size="icon"
                    className="h-7 w-7 shrink-0"
                    aria-label={isOpen ? t("collapseInitiative") : t("expandInitiative")}
                  >
                    <CircleChevronRight
                      className={cn("h-4 w-4 transition-transform", isOpen && "rotate-90")}
                      style={{ color: resolveInitiativeColor(initiative.color) }}
                    />
                  </Button>
                </CollapsibleTrigger>
                <Button
                  variant="ghost"
                  className="min-w-0 flex-1 justify-start px-0 py-1.5 font-medium text-sm hover:bg-accent"
                  asChild
                >
                  <Link
                    to={gp(initiativeRoute(initiative.id))}
                    className="flex min-w-0 items-center gap-2"
                  >
                    <span className="min-w-0 flex-1 truncate text-left">{initiative.name}</span>
                    {unread.hasInitiative(activeCommunityId, initiative.id) ? <UnreadDot /> : null}
                  </Link>
                </Button>
              </div>
              {initiative.can.manage && (
                <>
                  {/* Desktop: Show hover-reveal settings button */}
                  <Tooltip delayDuration={300}>
                    <TooltipTrigger asChild>
                      <Button
                        variant="ghost"
                        size="icon"
                        className="hidden h-6 w-0 shrink-0 overflow-hidden p-0 opacity-0 transition-all group-hover/initiative:w-6 group-hover/initiative:opacity-100 motion-reduce:transition-none md:flex"
                        asChild
                      >
                        <Link to={gp(`${initiativeRoute(initiative.id)}/settings`)}>
                          <Settings className="h-3 w-3" />
                        </Link>
                      </Button>
                    </TooltipTrigger>
                    <TooltipContent side="top">
                      <p>{t("initiativeSettings")}</p>
                    </TooltipContent>
                  </Tooltip>

                  {/* Mobile: Show three-dot menu. modal={false}: a modal dropdown
                  nested in the non-modal mobile sidebar drawer dismisses the
                  drawer on open (matches the user-footer dropdown). */}
                  <DropdownMenu modal={false}>
                    <DropdownMenuTrigger asChild>
                      <Button
                        variant="ghost"
                        size="icon"
                        className="h-6 w-6 shrink-0 md:hidden"
                        aria-label={t("initiativeActions")}
                      >
                        <MoreVertical className="h-4 w-4" />
                      </Button>
                    </DropdownMenuTrigger>
                    <DropdownMenuContent align="end" className="w-48">
                      {initiativeItems}
                    </DropdownMenuContent>
                  </DropdownMenu>
                </>
              )}
            </div>
            {isOpen && (
              <CollapsibleContent
                className="ml-3 space-y-0.5 border-l"
                style={{ borderColor: resolveInitiativeColor(initiative.color) }}
                forceMount
              >
                <SidebarMenu>
                  {/* Moderation sits above everything, for the people who moderate.
                  It is not a tool — nothing shares it, nothing turns it off —
                  and it is drawn only for whoever already reaches every item in
                  the initiative, which is what the tables themselves admit. */}
                  {initiative.can.moderate && (
                    <SidebarMenuItem>
                      <SidebarMenuButton asChild size="sm" className="min-w-0">
                        <Link
                          to={gp(`${initiativeRoute(initiative.id)}/moderation`)}
                          className="flex min-w-0 items-center gap-2"
                        >
                          <ShieldAlert className="h-4 w-4 shrink-0" />
                          <span className="min-w-0 flex-1 truncate">{t("moderation")}</span>
                        </Link>
                      </SidebarMenuButton>
                    </SidebarMenuItem>
                  )}

                  {/* Plug-ins first, above the tools, the same way the community's plug-ins sit
                  above its initiatives — and because the tool rows end with
                  projects, whose list has to expand directly beneath them. */}
                  {pluginRows.map(({ plugin, path }) => (
                    <SidebarMenuItem key={`plugin-${plugin.id}`}>
                      <SidebarMenuButton asChild size="sm" className="min-w-0">
                        <Link to={gp(path)} className="flex min-w-0 items-center gap-2">
                          {plugin.avatar_url ? (
                            <img
                              src={resolveArtworkUrl(plugin.avatar_url) ?? undefined}
                              alt=""
                              aria-hidden
                              className="h-4 w-4 shrink-0 rounded-sm object-cover"
                              loading="lazy"
                            />
                          ) : (
                            <Blocks className="h-4 w-4 shrink-0" />
                          )}
                          <span className="min-w-0 flex-1 truncate">{plugin.name}</span>
                        </Link>
                      </SidebarMenuButton>
                    </SidebarMenuItem>
                  ))}

                  {/* One row per tool, in SIDEBAR_TOOLS order, then the tools the
                  community's plug-ins declare, and projects last; each with
                  the tools of its kind the initiative pins beneath it. */}
                  {builtInTools
                    .filter((tool) => tool !== Tool.project)
                    .map((tool) => (
                      <Fragment key={tool}>
                        {toolRow(tool)}
                        {pinRows(tool)}
                      </Fragment>
                    ))}

                  {pluginTools.map((tool) => {
                    const to = toolPluginListRoute(initiative.id, tool.kind);
                    const instance = tool.tables.get(tool.kind);
                    const row = toolRowOf({
                      kind: tool.kind,
                      Icon: tool.icon,
                      label: toolText(tool.name, i18n.language),
                      to,
                      create:
                        instance && initiative.can.create.includes(tool.kind) ? (
                          <CreateLink
                            to={gp(to)}
                            search={{ create: "true" }}
                            label={t("plugins:tool.create", {
                              name: toolText(instance.name, i18n.language),
                            })}
                            variant="icon"
                          />
                        ) : null,
                    });
                    return (
                      <Fragment key={tool.kind}>
                        {row}
                        {pinRows(tool.kind)}
                      </Fragment>
                    );
                  })}

                  {showTool(Tool.project) && (
                    <>
                      {toolRow(Tool.project)}
                      {pinRows(Tool.project)}
                    </>
                  )}
                </SidebarMenu>
              </CollapsibleContent>
            )}
          </Collapsible>
        </div>
      </ContextMenuArea>
    );
  }
);
InitiativeSection.displayName = "InitiativeSection";
