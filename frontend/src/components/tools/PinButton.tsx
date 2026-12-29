import { Pin } from "lucide-react";
import type { MouseEvent } from "react";
import { useTranslation } from "react-i18next";

import { useInitiativePins, usePinTool, useUnpinTool } from "@/hooks/useInitiativePins";
import { useInitiative } from "@/hooks/useInitiatives";
import { cn } from "@/ui/lib/utils";

interface PinButtonProps {
  /** A built-in tool, or a tool plug-in's kind. */
  tool: string;
  entityId: number;
  /** The initiative the tool lives in, whose sidebar it is pinned to. */
  initiativeId: number | null | undefined;
  className?: string;
  /** On a card that is a link: the click pins, and does not open the card. */
  suppressNavigation?: boolean;
  iconSize?: "sm" | "md";
}

/**
 * Pinning a tool to its initiative's sidebar, for everyone in it: so only
 * whoever can edit the initiative may (`canPin`). For the pin button and the
 * tool's menu.
 */
export const usePin = (tool: string, entityId: number, initiativeId: number | null | undefined) => {
  const initiative = useInitiative(initiativeId ?? null).data;
  const canPin = Boolean(initiative?.can.manage && initiativeId);
  const pins = useInitiativePins(initiativeId ?? null, { enabled: canPin });
  const pinned = (pins.data ?? []).some(
    (pin) => pin.entity_type === tool && pin.entity_id === entityId
  );
  const pin = usePinTool();
  const unpin = useUnpinTool();
  return {
    canPin,
    pinned,
    // One write at a time, so the last click is the one that holds.
    busy: pin.isPending || unpin.isPending || pins.isLoading,
    toggle: () => {
      if (!initiativeId) return;
      const target = { initiativeId, kind: tool, entityId };
      if (pinned) unpin.mutate(target);
      else pin.mutate(target);
    },
  };
};

/**
 * The pin on any tool: on its page, its card and its row. Only whoever can
 * edit the initiative sees the button; everyone else sees the pin in the
 * sidebar.
 */
export const PinButton = ({
  tool,
  entityId,
  initiativeId,
  className,
  suppressNavigation = false,
  iconSize = "md",
}: PinButtonProps) => {
  const { t } = useTranslation("common");
  const { canPin, pinned, busy, toggle } = usePin(tool, entityId, initiativeId);

  if (!canPin) return null;

  const handleClick = (event: MouseEvent<HTMLButtonElement>) => {
    if (suppressNavigation) {
      event.preventDefault();
      event.stopPropagation();
    }
    toggle();
  };

  const label = pinned ? t("pin.remove") : t("pin.add");
  return (
    <button
      type="button"
      className={cn(
        "inline-flex shrink-0 items-center justify-center rounded-md text-muted-foreground transition hover:bg-accent hover:text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-default",
        iconSize === "sm" ? "size-7" : "size-9",
        className
      )}
      aria-pressed={pinned}
      aria-label={label}
      title={label}
      disabled={busy}
      onClick={handleClick}
    >
      <Pin
        className={cn("size-4", pinned && "text-primary")}
        fill={pinned ? "currentColor" : "none"}
        aria-hidden
      />
    </button>
  );
};
