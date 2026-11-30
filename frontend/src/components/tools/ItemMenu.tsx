import { MoreHorizontal } from "lucide-react";
import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "@/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuTrigger } from "@/ui/dropdown-menu";

/**
 * The "…" menu beside an item's name, holding what else can be done with it,
 * for a page whose header has no menu of its own. Drawn only with something
 * in it: `children` is its entries, or nothing for a reader offered none.
 */
export const ItemMenu = ({
  children,
  variant = "outline",
  className,
}: {
  children: ReactNode;
  /** Ghost among a row of ghost icons (a wiki page's), outline elsewhere. */
  variant?: "outline" | "ghost";
  className?: string;
}) => {
  const { t } = useTranslation("common");
  if (!children) return null;
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          type="button"
          variant={variant}
          size="icon"
          className={className}
          aria-label={t("toolbar.moreActions")}
        >
          <MoreHorizontal className="h-4 w-4" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">{children}</DropdownMenuContent>
    </DropdownMenu>
  );
};
