import type { InitiativePinRead, Tool } from "@/api/generated/initiativeAPI.schemas";
import { Tool as Tools } from "@/api/generated/initiativeAPI.schemas";
import { communityPath } from "@/lib/communityUrl";
import { isToolPluginKind, toolPluginRowRoute } from "@/lib/toolPlugins";
import { isBuiltInTool, toolDetailRoute, toolSettingsRoute } from "@/lib/tools";
import { fileIcon } from "@/ui/lib/fileIcon";
import { cn } from "@/ui/lib/utils";

/** Where a pin leads: a smart link straight to the address it holds, in a new
 *  tab; every other tool to its own page. */
export const pinTarget = (pin: InitiativePinRead): { href: string; external: boolean } => {
  if (pin.smart_link_url) return { href: pin.smart_link_url, external: true };
  const route = isToolPluginKind(pin.entity_type)
    ? toolPluginRowRoute(pin.initiative_id, pin.entity_type, pin.entity_id)
    : toolDetailRoute(pin.entity_type as Tool, pin.initiative_id, pin.entity_id);
  return { href: communityPath(pin.community_id, route), external: false };
};

/** A pinned built-in tool's settings, for whoever may change it. */
export const pinSettingsRoute = (pin: InitiativePinRead): string | null =>
  pin.can_edit && isBuiltInTool(pin.entity_type)
    ? communityPath(
        pin.community_id,
        toolSettingsRoute(pin.entity_type as Tool, pin.initiative_id, pin.entity_id)
      )
    : null;

/**
 * A pin's mark, drawn beneath its tool's row, which already carries the tool's
 * icon: a project's emoji, a file's own icon (a smart link's provider), and
 * nothing for anything else, as a project without an emoji always was.
 */
export const PinIcon = ({ pin }: { pin: InitiativePinRead }) => {
  if (pin.entity_type === Tools.project) {
    return pin.icon ? <span className="shrink-0 text-base leading-none">{pin.icon}</span> : null;
  }
  if (pin.entity_type === Tools.file) {
    const { Icon, colorClass } = fileIcon(pin);
    return <Icon className={cn("h-4 w-4 shrink-0", colorClass)} />;
  }
  return null;
};
