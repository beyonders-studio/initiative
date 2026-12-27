import { Link } from "@tanstack/react-router";
import { CircleChevronRight } from "lucide-react";
import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";

import type { InitiativeRead } from "@/api/generated/initiativeAPI.schemas";
import { UnreadDot } from "@/components/notifications/UnreadDot";
import { useUnreadTree } from "@/hooks/useUnreadTree";
import { communityPath } from "@/lib/communityUrl";
import { resolveInitiativeColor } from "@/lib/initiativeColors";
import { initiativeRoute } from "@/lib/tools";
import { Button } from "@/ui/button";
import { CollapsibleTrigger } from "@/ui/collapsible";
import { cn } from "@/ui/lib/utils";

interface InitiativeHeaderProps {
  initiative: InitiativeRead;
  isOpen: boolean;
  activeCommunityId: number | null;
  /** The key a right click on the row opens the menu of, in a `ContextMenuArea`. */
  menuItem?: string;
  /** What sits at the row's end, shown on hover with `group-hover/initiative`. */
  children?: ReactNode;
}

/** An initiative's row in the sidebar, inside its `Collapsible`: the chevron
 *  that folds it, in its color, and its name, which opens it. */
export const InitiativeHeader = ({
  initiative,
  isOpen,
  activeCommunityId,
  menuItem,
  children,
}: InitiativeHeaderProps) => {
  const { t } = useTranslation("nav");
  const unread = useUnreadTree();
  const to = initiativeRoute(initiative.id);
  return (
    <div className="group/initiative flex min-w-0 items-center gap-1" data-menu-item={menuItem}>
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
            to={activeCommunityId ? communityPath(activeCommunityId, to) : to}
            className="flex min-w-0 items-center gap-2"
          >
            <span className="min-w-0 flex-1 truncate text-left">{initiative.name}</span>
            {unread.hasInitiative(activeCommunityId, initiative.id) ? <UnreadDot /> : null}
          </Link>
        </Button>
      </div>
      {children}
    </div>
  );
};
