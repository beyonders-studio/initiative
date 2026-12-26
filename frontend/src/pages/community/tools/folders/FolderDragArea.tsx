/**
 * What is dragged into the folders of Files: a file, or every file picked
 * where it is one of them, and a folder into another. The cards keep the
 * order their reader drags them into, by the same drag (`onSort`).
 *
 * By mouse only, but for a card's own handle: on a touch screen, and by
 * keyboard, things are moved from their menus.
 */

import {
  type CollisionDetection,
  closestCenter,
  DndContext,
  type DragEndEvent,
  DragOverlay,
  type Modifier,
  pointerWithin,
  type UniqueIdentifier,
  useDraggable,
  useDroppable,
} from "@dnd-kit/core";
import { type ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";

import { type FolderPlace, UNFILED } from "@/lib/folders";
import type { DataTableRowWrapperProps } from "@/ui/data-table";
import { useDragSensors } from "@/ui/lib/useDragSensors";
import { cn } from "@/ui/lib/utils";
import { TableRow } from "@/ui/table";

const FOLDER = "folder:";
const PANEL = `${FOLDER}panel`;
const ALL = `${FOLDER}all`;
const isFolderId = (id: UniqueIdentifier) => String(id).startsWith(FOLDER);
const placeId = (place: FolderPlace) => (place === null ? ALL : `${FOLDER}${place}`);

/** The folder a dnd id names, or null where it names none. */
const folderIn = (id: UniqueIdentifier) => Number(String(id).slice(FOLDER.length)) || null;

/** Over the folders, the one under the pointer or none; elsewhere, the
 *  nearest card, for the order. */
const overFolderOrCard: CollisionDetection = (args) => {
  const [folders, cards] = [true, false].map((wanted) =>
    args.droppableContainers.filter(({ id }) => isFolderId(id) === wanted)
  );
  const under = pointerWithin({ ...args, droppableContainers: folders });
  if (under.length > 0) return under.filter(({ id }) => id !== PANEL);
  return isFolderId(args.active.id) ? [] : closestCenter({ ...args, droppableContainers: cards });
};

/** Keeps what is dragged under the pointer, wherever on the card it was
 *  picked up: a click that ends on the card's own link would follow it. */
const underPointer: Modifier = ({ activatorEvent, activeNodeRect, transform }) =>
  activatorEvent instanceof MouseEvent && activeNodeRect
    ? {
        ...transform,
        x: transform.x + activatorEvent.clientX - activeNodeRect.left - 12,
        y: transform.y + activatorEvent.clientY - activeNodeRect.top - 12,
      }
    : transform;
const MODIFIERS = [underPointer];

export const FolderDragArea = ({
  selectedIds,
  nameOf,
  onMoveFiles,
  onMoveFolder,
  onSort,
  children,
}: {
  selectedIds: ReadonlySet<number>;
  /** The name of the file, or the folder, dragged. */
  nameOf: (id: number, isFolder: boolean) => string | undefined;
  onMoveFiles: (fileIds: number[], folderId: number | null) => void;
  onMoveFolder: (folderId: number, parentId: number | null) => void;
  onSort: (id: number, overId: number) => void;
  children: ReactNode;
}) => {
  const { t } = useTranslation("files");
  const sensors = useDragSensors({ keyboard: true });
  const [dragged, setDragged] = useState<UniqueIdentifier | null>(null);

  const filesOf = (id: number) => (selectedIds.has(id) ? [...selectedIds] : [id]);

  const onDragEnd = ({ active, over }: DragEndEvent) => {
    setDragged(null);
    if (!over || active.id === over.id) return;
    const target = folderIn(over.id);
    if (isFolderId(active.id)) {
      // "Not in a folder" is where files go; "All files" is the top.
      if (target !== null || over.id === ALL) onMoveFolder(folderIn(active.id) ?? 0, target);
    } else if (!isFolderId(over.id)) {
      onSort(Number(active.id), Number(over.id));
    } else if (over.id !== ALL) {
      onMoveFiles(filesOf(Number(active.id)), target);
    }
  };

  const label = () => {
    if (dragged === null) return null;
    if (isFolderId(dragged)) return nameOf(folderIn(dragged) ?? 0, true);
    const files = filesOf(Number(dragged));
    return files.length > 1
      ? t("folders.dragging", { count: files.length })
      : nameOf(files[0], false);
  };

  return (
    <DndContext
      sensors={sensors}
      collisionDetection={overFolderOrCard}
      onDragStart={({ active }) => setDragged(active.id)}
      onDragEnd={onDragEnd}
      onDragCancel={() => setDragged(null)}
    >
      {children}
      <DragOverlay
        modifiers={MODIFIERS}
        dropAnimation={null}
        style={{ width: "auto", height: "auto" }}
      >
        {dragged === null ? null : (
          <div className="inline-block max-w-60 truncate rounded-md border bg-popover px-2 py-1 text-popover-foreground text-sm shadow-md">
            {label()}
          </div>
        )}
      </DragOverlay>
    </DndContext>
  );
};

/** The folders' side of the page, where a drop on no folder does nothing. */
export const FolderDropPanel = ({ children }: { children: ReactNode }) => {
  const { setNodeRef } = useDroppable({ id: PANEL });
  return <div ref={setNodeRef}>{children}</div>;
};

/** One place in the folders that takes a drop, and a folder itself dragged. */
export const useFolderRowDrag = (place: FolderPlace, canChange: boolean) => {
  const id = placeId(place);
  const drop = useDroppable({ id, disabled: !canChange });
  const drag = useDraggable({ id, disabled: !canChange || typeof place !== "number" });
  return {
    ref: (element: HTMLElement | null) => {
      drop.setNodeRef(element);
      drag.setNodeRef(element);
    },
    onMouseDown: drag.listeners?.onMouseDown as (() => void) | undefined,
    receiving:
      drop.isOver &&
      drop.active != null &&
      drop.active.id !== id &&
      // A file goes in a folder or in none, a folder in another or at the top.
      place !== (isFolderId(drop.active.id) ? UNFILED : null),
    dragging: drag.isDragging,
  };
};

const useFileDrag = (id: number, disabled: boolean) => {
  const { setNodeRef, listeners, isDragging } = useDraggable({ id: String(id), disabled });
  return {
    ref: setNodeRef,
    isDragging,
    handlers: {
      onMouseDown: listeners?.onMouseDown as (() => void) | undefined,
      // A link or a picture would start the browser's own drag.
      onDragStart: (event: { preventDefault: () => void }) => event.preventDefault(),
    },
  };
};

/** A file's card, dragged into a folder by any part of it. */
export const DraggableFile = ({
  id,
  disabled,
  children,
}: {
  id: number;
  disabled: boolean;
  children: ReactNode;
}) => {
  const { ref, isDragging, handlers } = useFileDrag(id, disabled);
  return (
    // biome-ignore lint/a11y/noStaticElementInteractions: a mouse's shortcut for "Move to folder"
    <div ref={ref} className={cn(isDragging && "opacity-50")} {...handlers}>
      {children}
    </div>
  );
};

/** A file's row in the table, the same. */
export const DraggableFileRow = <T extends { id: number; can: { edit: boolean } }>({
  row,
  children,
}: DataTableRowWrapperProps<T>) => {
  const { ref, isDragging, handlers } = useFileDrag(row.original.id, !row.original.can.edit);
  return (
    <TableRow ref={ref} className={cn(isDragging && "opacity-50")} {...handlers}>
      {children}
    </TableRow>
  );
};
