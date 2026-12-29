/**
 * Things a reader drags into an order of their own: a tool's cards, where its
 * index entry keeps one (`ToolIndexEntry.reorder`), and a collection's files.
 *
 * Where the handle goes is the card's decision, not the page's: a card draws
 * {@link ToolIndexDragHandle} among its own controls, and the handle shows only
 * while its card sits in a list that can be dragged.
 */

import {
  type CollisionDetection,
  closestCenter,
  DndContext,
  type DragEndEvent,
  DragOverlay,
  type KeyboardCoordinateGetter,
} from "@dnd-kit/core";
import {
  arrayMove,
  rectSortingStrategy,
  SortableContext,
  type SortingStrategy,
  useSortable,
} from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import { GripVertical } from "lucide-react";
import {
  createContext,
  type DragEvent,
  type HTMLAttributes,
  type MouseEvent,
  type MouseEventHandler,
  type ReactNode,
  type Ref,
  useCallback,
  useContext,
  useMemo,
  useState,
} from "react";

import type { DataTableRowWrapperProps } from "@/ui/data-table";
import { useDragSensors } from "@/ui/lib/useDragSensors";
import { cn } from "@/ui/lib/utils";
import { TableRow } from "@/ui/table";

type DragHandleProps = HTMLAttributes<HTMLButtonElement> & { ref: Ref<HTMLButtonElement> };

const DragHandleContext = createContext<DragHandleProps | null>(null);

/** The grip a card is dragged by. Nothing outside a list that can be dragged. */
export const ToolIndexDragHandle = ({
  label,
  iconSize = "md",
  className,
}: {
  label: string;
  iconSize?: "sm" | "md";
  className?: string;
}) => {
  const handle = useContext(DragHandleContext);
  if (!handle) return null;
  return (
    <button
      type="button"
      className={cn(
        "inline-flex cursor-grab items-center justify-center rounded-md text-muted-foreground transition hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
        iconSize === "sm" ? "h-7 w-7" : "h-9 w-9",
        className
      )}
      {...handle}
      aria-label={label}
    >
      <GripVertical className="h-4 w-4" />
    </button>
  );
};

/** One thing's place in the order: what it is drawn with, and its handle's
 *  props, none while the order is not to be changed. */
const useSortablePlace = (id: number, disabled = false) => {
  const { attributes, listeners, setActivatorNodeRef, transform, transition, ...place } =
    useSortable({ id: String(id), disabled });
  const handle: DragHandleProps | null = disabled
    ? null
    : {
        ...attributes,
        ...listeners,
        ref: setActivatorNodeRef,
        // The grip may sit inside the card's link; a press on it is not a visit.
        onClick: (event: MouseEvent<HTMLButtonElement>) => {
          event.preventDefault();
          event.stopPropagation();
        },
      };
  return {
    ...place,
    handle,
    listeners,
    style: { transform: CSS.Translate.toString(transform), transition },
  };
};

/**
 * One thing in a {@link SortableList}, dragged by the handle inside it. With
 * `anywhere`, a mouse or a finger drags it by any part of itself, and the
 * handle is for the keyboard too; `"mouse"` leaves the finger to the handle.
 */
export const SortableItem = ({
  id,
  disabled,
  anywhere = false,
  className,
  children,
}: {
  id: number;
  disabled?: boolean;
  anywhere?: boolean | "mouse";
  className?: string;
  children: ReactNode;
}) => {
  const { setNodeRef, style, handle, listeners, isDragging } = useSortablePlace(id, disabled);
  return (
    <div
      ref={setNodeRef}
      style={style}
      className={cn(isDragging && "relative z-20 opacity-70", className)}
      data-move-key={id}
      // A key pressed on anything in it but the handle is not a drag's.
      {...(anywhere === "mouse"
        ? {
            onMouseDown: listeners?.onMouseDown as MouseEventHandler | undefined,
            // A link or a picture would start the browser's own drag.
            onDragStart: (event: DragEvent) => event.preventDefault(),
          }
        : anywhere
          ? listeners
          : {})}
    >
      <DragHandleContext.Provider value={handle}>{children}</DragHandleContext.Provider>
    </div>
  );
};

/** A table's row in a {@link SortableList}, dragged by the handle in it. */
export const SortableRow = <T extends { id: number }>({
  row,
  children,
  virtualIndex,
  measureRef,
}: DataTableRowWrapperProps<T>) => {
  const { setNodeRef, style, handle, isDragging } = useSortablePlace(row.original.id);
  const setRefs = useCallback(
    (element: HTMLTableRowElement | null) => {
      setNodeRef(element);
      measureRef?.(element);
    },
    [setNodeRef, measureRef]
  );
  return (
    <TableRow
      ref={setRefs}
      style={style}
      className={isDragging ? "opacity-70" : undefined}
      data-index={virtualIndex}
      data-move-key={row.original.id}
    >
      <DragHandleContext.Provider value={handle}>{children}</DragHandleContext.Provider>
    </TableRow>
  );
};

export type SortableListProps = {
  /** What is in it, in the order shown. */
  ids: number[];
  /** Called with where the thing dropped was, and where it now is. */
  onMove: (from: number, to: number) => void;
  /** Called as a drag starts, and as it ends. */
  onDragging?: (dragging: boolean) => void;
  disabled?: boolean;
  /** How the rest make room during a drag. */
  strategy?: SortingStrategy;
  /** Which of them the thing dragged takes the place of. */
  collisionDetection?: CollisionDetection;
  /** Where the arrow keys take it, for a list that isn't laid out in rows. */
  keyboard?: KeyboardCoordinateGetter;
  /** What follows the pointer, for a list that mounts only what is in view
   *  and so may unmount the thing dragged. */
  overlay?: (index: number) => ReactNode;
  children: ReactNode;
};

/** The list its {@link SortableItem}s or {@link SortableRow}s are dragged in. */
export const SortableList = ({
  ids,
  onMove,
  onDragging,
  disabled,
  strategy = rectSortingStrategy,
  collisionDetection = closestCenter,
  keyboard,
  overlay,
  children,
}: SortableListProps) => {
  const sensors = useDragSensors({ keyboard: keyboard ?? true });
  const items = useMemo(() => ids.map(String), [ids]);
  const [dragged, setDragged] = useState<string | null>(null);
  const drag = (id: string | null) => {
    setDragged(id);
    onDragging?.(id !== null);
  };

  const handleDragEnd = ({ active, over }: DragEndEvent) => {
    drag(null);
    if (!over || active.id === over.id) return;
    const from = items.indexOf(String(active.id));
    const to = items.indexOf(String(over.id));
    if (from === -1 || to === -1) return;
    onMove(from, to);
  };

  const at = dragged === null ? -1 : items.indexOf(dragged);
  return (
    <DndContext
      sensors={sensors}
      collisionDetection={collisionDetection}
      onDragStart={({ active }) => drag(String(active.id))}
      onDragEnd={handleDragEnd}
      onDragCancel={() => drag(null)}
    >
      <SortableContext items={items} strategy={strategy} disabled={disabled}>
        {children}
      </SortableContext>
      {overlay ? <DragOverlay>{at === -1 ? null : overlay(at)}</DragOverlay> : null}
    </DndContext>
  );
};

type SortableCardsProps = {
  /** The cards, in the order they are shown. */
  items: { id: number; card: ReactNode }[];
  /** Called with every id, in the order the drop left them. */
  onReorder: (orderedIds: number[]) => void;
  /** The cards are drawn in a drag of the page's own, which moves them
   *  elsewhere too and calls for the order itself. */
  shared?: boolean;
  className: string;
};

export const SortableCards = ({ items, onReorder, shared, className }: SortableCardsProps) => {
  const ids = items.map((item) => item.id);
  const cards = (
    <div className={className}>
      {items.map((item) => (
        <SortableItem key={item.id} id={item.id} anywhere={shared && "mouse"}>
          {item.card}
        </SortableItem>
      ))}
    </div>
  );
  return shared ? (
    <SortableContext items={ids.map(String)} strategy={rectSortingStrategy}>
      {cards}
    </SortableContext>
  ) : (
    <SortableList ids={ids} onMove={(from, to) => onReorder(arrayMove(ids, from, to))}>
      {cards}
    </SortableList>
  );
};
