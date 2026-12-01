import { Link } from "@tanstack/react-router";
import { Store } from "lucide-react";
import { useTranslation } from "react-i18next";

import type { Tool } from "@/api/generated/initiativeAPI.schemas";
import { useCommunityPath } from "@/lib/communityUrl";
import { toolListingKind } from "@/lib/tools";
import { Button } from "@/ui/button";
import { DropdownMenuItem } from "@/ui/dropdown-menu";

type BrowseMarketplaceButtonProps = {
  /** Whose shelf to open. A tool with no listing kind renders nothing, so a
   *  list or a dialog can offer the button unconditionally. */
  tool: Tool;
  className?: string;
};

/**
 * "Browse the marketplace", wherever somebody is about to make one of a tool
 * from scratch: beside the "create your first…" button of a list that is still
 * empty, and in the tool's create dialog. Adding a ready-made one is the same
 * kind of answer. Once the list has something in it, the list's own entry is
 * in the toolbar's More actions menu instead ({@link BrowseMarketplaceMenuItem}).
 */
export const BrowseMarketplaceButton = ({ tool, className }: BrowseMarketplaceButtonProps) => {
  const { t } = useTranslation("marketplace");
  const gp = useCommunityPath();
  const kind = toolListingKind(tool);

  if (!kind) return null;

  return (
    <Button variant="outline" className={className} asChild>
      <Link to={gp("/marketplace")} search={{ kind }}>
        <Store className="h-4 w-4" />
        {t("browse")}
      </Link>
    </Button>
  );
};

/** "Browse the marketplace" as an entry in a toolbar's More actions menu.
 *  A tool with no listing kind renders nothing. */
export const BrowseMarketplaceMenuItem = ({ tool }: { tool: Tool }) => {
  const { t } = useTranslation("marketplace");
  const gp = useCommunityPath();
  const kind = toolListingKind(tool);
  if (!kind) return null;
  return (
    <DropdownMenuItem asChild>
      <Link to={gp("/marketplace")} search={{ kind }}>
        <Store className="h-4 w-4" />
        {t("browse")}
      </Link>
    </DropdownMenuItem>
  );
};
