import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { SortableItem, ToolIndexDragHandle } from "@/pages/community/tools/ToolIndexSortable";
import { cn } from "@/ui/lib/utils";

/**
 * A file's place on a wall. Where the wall may be put in order, the file is
 * dragged by any part of it, and the handle on its corner moves it from the
 * keyboard.
 */
export const WallFile = ({
  id,
  movable,
  mark,
  children,
}: {
  id: number;
  movable: boolean;
  /** Whether a bar shows where a drop lands, on a wall that makes no room. */
  mark?: boolean;
  children: ReactNode;
}) => {
  const { t } = useTranslation("common");
  return (
    <SortableItem
      id={id}
      disabled={!movable}
      anywhere
      mark={mark}
      className={cn(
        "group/place relative min-w-0",
        movable && "select-none [-webkit-touch-callout:none]"
      )}
    >
      {children}
      <ToolIndexDragHandle
        label={t("reorder.label")}
        iconSize="sm"
        className="absolute top-1.5 right-1.5 bg-background/80 opacity-0 shadow-sm focus-visible:opacity-100 group-hover/place:opacity-100"
      />
    </SortableItem>
  );
};
