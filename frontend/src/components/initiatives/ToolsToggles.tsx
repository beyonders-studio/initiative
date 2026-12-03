import { Check, Lock, Pin, TriangleAlert } from "lucide-react";
import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";

import type { InitiativeRoleRead } from "@/api/generated/initiativeAPI.schemas";
import { IconTile, ToolSketch } from "@/components/initiatives/ToolSkeletons";
import { SettingsSection } from "@/components/settings/SettingsSection";
import { builtInTool, type CommunityTool } from "@/hooks/useCommunityTools";
import {
  DEFAULT_ENABLED_TOOLS,
  isBuiltInTool,
  SIDEBAR_TOOLS,
  toolCamelPlural,
  toolViewPermission,
} from "@/lib/tools";
import { Button } from "@/ui/button";
import { cn } from "@/ui/lib/utils";

/**
 * The roles that can actually see a tool once its master switch is on.
 *
 * Manager roles see every tool whatever their stored permissions say, so they
 * are always in the list; every other role is in it only if its
 * `{plural}_enabled` permission is on. Exported because it is the fact the
 * whole screen turns on — a tool with no non-manager role behind it is on for
 * the manager reading the screen and off for everybody else.
 */
export const rolesThatCanView = (
  roles: InitiativeRoleRead[],
  tool: string
): { granted: InitiativeRoleRead[]; nonManagerGranted: InitiativeRoleRead[] } => {
  const key = toolViewPermission(tool);
  const granted = roles.filter((role) => role.is_manager || (role.permissions[key] ?? false));
  return { granted, nonManagerGranted: granted.filter((role) => !role.is_manager) };
};

export interface ToolsSectionProps {
  /** The tools to list: the built-in tools where it is not given (the create
   *  wizard, where no tool plug-in is placed yet). */
  tools?: CommunityTool[];
  /** Current master-switch value per tool, by kind. */
  values: Partial<Record<string, boolean>>;
  /** Toggle one tool's master switch, by kind. */
  onToggle: (tool: string, value: boolean) => void;
  canManage: boolean;
  isSaving: boolean;
  /** "card" wraps the rows in a settings section with title+description (settings page). "plain" returns just the rows (for use inside an Accordion). */
  layout?: "card" | "plain";
  /** Optional prefix for input IDs so multiple instances don't collide. */
  idPrefix?: string;
  /**
   * The initiative's roles. When present, an enabled tool says who can see it —
   * absent on the create-initiative dialog, where no roles exist yet.
   */
  roles?: InitiativeRoleRead[];
  /** Open the roles screen. Rendered as a link beside the audience line. */
  onManageRoles?: () => void;
  /** Grant a tool's view permission to every non-manager role, in one step. */
  onGrantToEveryone?: (tool: string) => void;
  /** The switches the community set for every initiative: shown, not changed. */
  setByCommunity?: Partial<Record<string, boolean>>;
  /** Whether a new one of each tool is pinned to the sidebar as it is made, by
   *  kind. With `onToggleAutoPin`, each enabled card carries a pin to change it. */
  autoPin?: Partial<Record<string, boolean>>;
  onToggleAutoPin?: (tool: string, value: boolean) => void;
}

interface ToolPickerCardProps {
  tool: CommunityTool;
  id: string;
  title: string;
  description: string;
  checked: boolean;
  onCheckedChange: (value: boolean) => void;
  disabled: boolean;
  /** The community set this switch for every initiative: a lock stands in
   *  for the tick, and the card keeps its colours. */
  fixed?: boolean;
  /** Rendered under the card, OUTSIDE the toggle. The audience line carries
   *  its own buttons, and a button inside a button is invalid HTML. */
  audience?: ReactNode;
  /** Whether a new one is pinned to the sidebar as it is made. With
   *  `onPinnedChange`, the card carries a pin beside its tick to change it. */
  pinned?: boolean;
  onPinnedChange?: (value: boolean) => void;
}

/**
 * One tool, as something you can look at rather than a row with a switch.
 *
 * The sketch is the point: "dashboard" means nothing to somebody who has not
 * seen one, and this card is where both the create wizard and the settings
 * screen ask them to decide. Same card in both places, so the picture
 * somebody learned the tool from is the picture they see again later.
 */
export const ToolPickerCard = ({
  tool,
  id,
  title,
  description,
  checked,
  onCheckedChange,
  disabled,
  fixed = false,
  audience,
  pinned = false,
  onPinnedChange,
}: ToolPickerCardProps) => (
  <div
    data-slot="tool-card"
    className={cn(
      "relative flex flex-col gap-2 rounded-lg border p-3 transition-colors",
      checked ? "border-primary bg-primary/5" : "hover:bg-accent"
    )}
  >
    {/* Beside the tick, outside the switch: a button inside a button is
        invalid HTML. Only on a tool that is on, which is all it can pin. */}
    {checked && onPinnedChange ? (
      <AutoPinButton pinned={pinned} disabled={disabled} onChange={onPinnedChange} />
    ) : null}
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      id={id}
      disabled={disabled || fixed}
      onClick={() => onCheckedChange(!checked)}
      className={cn(
        "flex flex-col gap-2 text-left disabled:cursor-not-allowed",
        !fixed && "disabled:opacity-60",
        checked ? "text-foreground" : "text-muted-foreground"
      )}
    >
      <span className="flex items-center gap-2">
        <IconTile icon={tool.icon} active={checked} />
        <span className={cn("flex-1 font-medium text-sm", checked && onPinnedChange && "pr-8")}>
          {title}
        </span>
        {fixed ? (
          <Lock className="h-4 w-4 text-muted-foreground" aria-hidden="true" />
        ) : (
          <span
            aria-hidden="true"
            className={cn(
              "flex h-5 w-5 items-center justify-center rounded-full border",
              checked ? "border-primary bg-primary text-primary-foreground" : "border-border"
            )}
          >
            {checked ? <Check className="h-3 w-3" /> : null}
          </span>
        )}
      </span>
      {tool.builtIn && <ToolSketch tool={tool.builtIn} active={checked} />}
      <span className="text-xs leading-snug">{description}</span>
    </button>
    {audience}
  </div>
);

/** Whether new ones of a tool are pinned to the sidebar as they are made. */
const AutoPinButton = ({
  pinned,
  disabled,
  onChange,
}: {
  pinned: boolean;
  disabled: boolean;
  onChange: (value: boolean) => void;
}) => {
  const { t } = useTranslation("initiatives");
  const label = pinned ? t("pins.autoPinOn") : t("pins.autoPinOff");
  return (
    <button
      type="button"
      aria-pressed={pinned}
      aria-label={label}
      title={label}
      disabled={disabled}
      onClick={() => onChange(!pinned)}
      className={cn(
        "absolute top-4 right-9 inline-flex size-7 items-center justify-center rounded-md text-muted-foreground transition hover:bg-accent hover:text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-60",
        pinned && "text-primary"
      )}
    >
      <Pin className="size-4" fill={pinned ? "currentColor" : "none"} aria-hidden />
    </button>
  );
};

/**
 * Who can see this tool now that it is on — the half of the answer the master
 * switch alone never gave. A tool no ordinary role has been granted is on for
 * managers only, which is the state the switch used to leave behind silently,
 * so that case says so and offers the one-click grant.
 */
const ToolAudience = ({
  tool,
  roles,
  onManageRoles,
  onGrantToEveryone,
  disabled,
}: {
  tool: string;
  roles: InitiativeRoleRead[];
  onManageRoles?: () => void;
  onGrantToEveryone?: (tool: string) => void;
  disabled: boolean;
}) => {
  const { t } = useTranslation("initiatives");
  const { nonManagerGranted } = rolesThatCanView(roles, tool);
  const managersOnly = nonManagerGranted.length === 0;

  return (
    <div className="flex flex-wrap items-center gap-x-2 gap-y-1 border-t pt-2 text-xs">
      {managersOnly ? (
        <span className="flex items-center gap-1.5 text-amber-600 dark:text-amber-500">
          <TriangleAlert className="h-3.5 w-3.5 shrink-0" />
          {t("settings.toolAudience.managersOnly")}
        </span>
      ) : (
        <span className="text-muted-foreground">
          {t("settings.toolAudience.visibleTo", {
            roles: nonManagerGranted.map((role) => role.display_name).join(", "),
          })}
        </span>
      )}
      {managersOnly && onGrantToEveryone && (
        <Button
          type="button"
          variant="link"
          size="sm"
          className="h-auto p-0 text-xs"
          disabled={disabled}
          onClick={() => onGrantToEveryone(tool)}
        >
          {t("settings.toolAudience.grantToEveryone")}
        </Button>
      )}
      {onManageRoles && (
        <Button
          type="button"
          variant="link"
          size="sm"
          className="h-auto p-0 text-muted-foreground text-xs"
          onClick={onManageRoles}
        >
          {t("settings.toolAudience.manageRoles")}
        </Button>
      )}
    </div>
  );
};

/**
 * The tool grid, derived from the registry — projects and files included.
 * They were exempt when everything else hung off them; relationships ended
 * that, so they are cards here like the rest and differ only in starting on.
 * A tool plug-in's tool follows them, a card like theirs without a sketch.
 *
 * Pass `roles` and each enabled card gains its audience line; omit it (the
 * create wizard, where no roles exist yet) and it does not.
 */
export const ToolsSection = ({
  tools,
  values,
  onToggle,
  canManage,
  isSaving,
  layout = "card",
  idPrefix = "tools",
  roles,
  onManageRoles,
  onGrantToEveryone,
  setByCommunity = {},
  autoPin,
  onToggleAutoPin,
}: ToolsSectionProps) => {
  const { t } = useTranslation("initiatives");
  const disabled = !canManage || isSaving;
  const listed =
    tools ?? SIDEBAR_TOOLS.map((tool) => builtInTool(tool, t as unknown as (key: never) => string));

  const rows = (
    // Sized to the space it is in, not to the viewport: this grid renders
    // both inside a dialog and across a full settings page, and a viewport
    // breakpoint would give the narrow one three columns on a wide screen.
    <div className="grid grid-cols-[repeat(auto-fill,minmax(min(13rem,100%),1fr))] gap-3">
      {listed.map((tool) => {
        const { kind } = tool;
        // Unset means the tool's own default, not off — projects and files
        // are in this list now and start on.
        const enabled = values[kind] ?? (isBuiltInTool(kind) && DEFAULT_ENABLED_TOOLS.has(kind));
        const fixed = kind in setByCommunity;
        return (
          <ToolPickerCard
            key={kind}
            tool={tool}
            id={`${idPrefix}-${kind}-toggle`}
            title={tool.name}
            description={
              tool.builtIn
                ? t(`${toolCamelPlural(tool.builtIn)}FeatureDescription` as never)
                : t("settings.pluginToolDescription", { plugin: tool.plugin })
            }
            checked={enabled}
            onCheckedChange={(value) => onToggle(kind, value)}
            disabled={disabled}
            fixed={fixed}
            pinned={Boolean(autoPin?.[kind])}
            onPinnedChange={onToggleAutoPin ? (value) => onToggleAutoPin(kind, value) : undefined}
            audience={
              fixed ? (
                <p className="border-t pt-2 text-muted-foreground text-xs">
                  {t("settings.setByCommunity")}
                </p>
              ) : enabled && roles ? (
                <ToolAudience
                  tool={kind}
                  roles={roles}
                  onManageRoles={onManageRoles}
                  onGrantToEveryone={onGrantToEveryone}
                  disabled={disabled}
                />
              ) : undefined
            }
          />
        );
      })}
    </div>
  );

  if (layout === "plain") return rows;

  return (
    <SettingsSection
      className="mt-4"
      title={t("advancedTools")}
      description={t("advancedToolsDescription")}
    >
      {rows}
    </SettingsSection>
  );
};
