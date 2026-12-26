import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { SortableItem, ToolIndexDragHandle } from "@/pages/community/tools/ToolIndexSortable";
import { cn } from "@/ui/lib/utils";

/**
 * A file's place on a wall. Where the wall may be put in order, the file is
 * dragged by any part of it, and the handle on its corner moves it from the
 * keyboard. A right click or a long press on it opens its menu.
 */
export const WallFile = ({
  id,
  movable,
  children,
}: {
  id: number;
  movable: boolean;
  children: ReactNode;
}) => {
  const { t } = useTranslation("common");
  return (
    <SortableItem
      id={id}
      disabled={!movable}
      anywhere
      className={cn(
        "group/place relative min-w-0",
        movable && "select-none [-webkit-touch-callout:none]"
      )}
    >
      <div data-menu-item={id} className="contents">
        {children}
      </div>
      <ToolIndexDragHandle
        label={t("reorder.label")}
        iconSize="sm"
        className="absolute top-1.5 right-1.5 bg-background/80 opacity-0 shadow-sm focus-visible:opacity-100 group-hover/place:opacity-100"
      />
    </SortableItem>
  );
};
