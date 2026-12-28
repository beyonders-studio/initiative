/**
 * A list of layers, the one on top first: what is over what, put in another
 * order by dragging. It knows only the names and drawings it is given, so
 * whatever is drawn in layers can use it.
 */

import { DndContext, type DragEndEvent } from "@dnd-kit/core";
import { SortableContext, useSortable, verticalListSortingStrategy } from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import {
  ChevronDown,
  ChevronRight,
  Eye,
  EyeOff,
  GripVertical,
  GroupIcon,
  Lock,
  TypeIcon,
  Unlock,
} from "lucide-react";
import { type ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "@/ui/button";
import { Input } from "@/ui/input";
import { useDragSensors } from "@/ui/lib/useDragSensors";
import { cn } from "@/ui/lib/utils";

export interface Layer {
  id: string;
  name: string;
  /** What it looks like, small. */
  drawing: ReactNode;
  hidden: boolean;
  locked: boolean;
  /** It cannot be put anywhere else in the list. */
  fixed?: boolean;
}

export interface LayerGroup {
  id: string;
  name: string;
  parts: readonly Layer[];
}

export type LayerItem = Layer | LayerGroup;

export type LayerSide = "front" | "text" | "behind";

/** Where some are let go: above the layer `before`, or with none at the
 *  bottom of its side; in the group `group`, or in none. */
export interface LayerDrop {
  side: LayerSide;
  before: string | null;
  group: string | null;
}

/** One line of the list: a layer, a group's heading, or the text. */
export interface LayerRow {
  id: string;
  side: LayerSide;
  item: LayerItem | null;
  /** The group it is a part of. */
  group: string | null;
}

const TEXT = "text";
/** How far to the right a drag goes to put a layer into what is above it. */
const INDENT = 16;

const isGroup = (item: LayerItem | null | undefined): item is LayerGroup =>
  Boolean(item && "parts" in item);

const idsOf = (item: LayerItem) => (isGroup(item) ? item.parts.map(({ id }) => id) : [item.id]);

/** Where the row `active` goes when it is let go over the row `over`, `across`
 *  px to the right of where it was. Between two parts of a group it joins the
 *  group; under the last of them, or under the last thing in the text, it
 *  joins where it was one of them already or is dragged to the right. */
export function dropAt(
  rows: readonly LayerRow[],
  active: string,
  over: string,
  across: number
): LayerDrop | null {
  const from = rows.findIndex(({ id }) => id === active);
  const to = rows.findIndex(({ id }) => id === over);
  if (from < 0 || to < 0) return null;
  const moved = rows.filter((_, index) => index !== from);
  moved.splice(to, 0, rows[from]);
  const [row, above, below] = [moved[to], moved[to - 1], moved[to + 1]];
  const text = moved.findIndex(({ id }) => id === TEXT);
  const joins = (was: boolean) => across > (was ? -INDENT : INDENT);
  const next = below?.item ? idsOf(below.item)[0] : null;

  if (text >= 0 && to > text) {
    const inText = above.id === TEXT || above.side === "text";
    if (below?.side === "text" || (inText && joins(row.side === "text"))) {
      return { side: "text", before: null, group: null };
    }
  }
  const side: LayerSide = text >= 0 && to > text ? "behind" : "front";
  if (above && !isGroup(row.item)) {
    const group = isGroup(above.item) ? above.item.id : above.group;
    if (group && (below?.group === group || (above.group && joins(row.group === group)))) {
      return { side, before: next, group };
    }
  }
  return { side, before: next, group: null };
}

const Row = ({
  row,
  selected,
  folded,
  onFold,
  onSelect,
  onRename,
  onHide,
  onLock,
}: {
  row: LayerRow;
  selected: boolean;
  folded: boolean;
  onFold: () => void;
  onSelect: (add: boolean) => void;
  onRename: (name: string) => void;
  onHide: (hidden: boolean) => void;
  onLock: (locked: boolean) => void;
}) => {
  const { t } = useTranslation("ui");
  const [naming, setNaming] = useState<string | null>(null);
  const { item } = row;
  const parts = isGroup(item) ? item.parts : item ? [item] : [];
  const hidden = parts.length > 0 && parts.every((part) => part.hidden);
  const locked = parts.length > 0 && parts.every((part) => part.locked);
  const still = !item || locked || parts.some((part) => part.fixed);
  const sortable = useSortable({ id: row.id, disabled: { draggable: still } });
  const name = item?.name ?? t("layers.text");
  const commit = () => {
    if (naming !== null && naming.trim() !== name) onRename(naming.trim());
    setNaming(null);
  };
  const toggle = (on: boolean, words: string, icon: ReactNode, run: () => void) => (
    <Button
      type="button"
      variant="ghost"
      size="icon-sm"
      aria-label={words}
      title={words}
      className={cn(
        "size-7 shrink-0",
        !on &&
          "opacity-0 pointer-coarse:opacity-60 focus-visible:opacity-100 group-focus-within/layer:opacity-60 group-hover/layer:opacity-60"
      )}
      onClick={run}
    >
      {icon}
    </Button>
  );
  return (
    <li
      ref={sortable.setNodeRef}
      style={{
        transform: CSS.Translate.toString(sortable.transform),
        transition: sortable.transition,
      }}
      className={cn(
        "group/layer flex h-10 items-center rounded-md pr-1",
        selected ? "bg-accent text-accent-foreground" : "hover:bg-accent/50",
        (row.group || row.side === "text") && item && "ml-5",
        sortable.isDragging && "relative z-10 bg-background shadow-md"
      )}
      {...sortable.listeners}
    >
      {still ? (
        <span className="w-5 shrink-0" />
      ) : (
        <button
          ref={sortable.setActivatorNodeRef}
          type="button"
          {...sortable.attributes}
          aria-label={t("layers.move", { name })}
          className="grid h-full w-5 shrink-0 cursor-grab place-items-center rounded-sm text-muted-foreground opacity-0 outline-none focus-visible:opacity-100 focus-visible:ring-2 focus-visible:ring-ring group-hover/layer:opacity-100"
        >
          <GripVertical className="size-3.5" />
        </button>
      )}
      {isGroup(item) ? (
        <Button
          type="button"
          variant="ghost"
          size="icon-sm"
          aria-expanded={!folded}
          aria-label={t("layers.parts", { name })}
          className="size-5 shrink-0"
          onClick={onFold}
        >
          {folded ? <ChevronRight className="size-4" /> : <ChevronDown className="size-4" />}
        </Button>
      ) : null}
      <span
        aria-hidden
        className={cn("grid size-7 shrink-0 place-items-center", hidden && "opacity-40")}
      >
        {!item ? (
          <TypeIcon className="size-4" />
        ) : isGroup(item) ? (
          <GroupIcon className="size-4" />
        ) : (
          item.drawing
        )}
      </span>
      {naming === null ? (
        <button
          type="button"
          disabled={!item}
          aria-pressed={item ? selected : undefined}
          title={item ? t("layers.rename") : undefined}
          className={cn(
            "h-full min-w-0 flex-1 truncate rounded-sm px-1.5 text-left text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring",
            !item && "font-medium",
            hidden && "text-muted-foreground line-through"
          )}
          onClick={(event) => onSelect(event.shiftKey || event.ctrlKey || event.metaKey)}
          onDoubleClick={() => setNaming(name)}
          onKeyDown={(event) => {
            if (event.key === "F2") setNaming(name);
          }}
        >
          {name}
        </button>
      ) : (
        <Input
          autoFocus
          aria-label={t("layers.name")}
          maxLength={100}
          value={naming}
          className="h-7 min-w-0 flex-1 px-1.5 text-sm"
          onFocus={(event) => event.target.select()}
          onChange={(event) => setNaming(event.target.value)}
          onBlur={commit}
          onMouseDown={(event) => event.stopPropagation()}
          onTouchStart={(event) => event.stopPropagation()}
          onKeyDown={(event) => {
            event.stopPropagation();
            if (event.key === "Enter") commit();
            if (event.key === "Escape") setNaming(null);
          }}
        />
      )}
      {item && naming === null ? (
        <>
          {toggle(
            locked,
            t(locked ? "layers.unlock" : "layers.lock", { name }),
            locked ? <Lock className="size-3.5" /> : <Unlock className="size-3.5" />,
            () => onLock(!locked)
          )}
          {toggle(
            hidden,
            t(hidden ? "layers.show" : "layers.hide", { name }),
            hidden ? <EyeOff className="size-3.5" /> : <Eye className="size-3.5" />,
            () => onHide(!hidden)
          )}
        </>
      ) : null}
    </li>
  );
};

/**
 * The layers in `front`, and with `text` the text under them, what is in it
 * and the layers `behind` it. A group folds. Each is selected by a click, with
 * Shift or Ctrl along with the others; named by a double click or F2; and
 * dragged, or moved with the keyboard by its handle.
 */
export const LayersList = ({
  front,
  text,
  behind = [],
  selected,
  onSelect,
  onMove,
  onRename,
  onHide,
  onLock,
}: {
  front: readonly LayerItem[];
  text?: readonly LayerItem[];
  behind?: readonly LayerItem[];
  selected: readonly string[];
  /** The layers now selected. */
  onSelect: (ids: string[]) => void;
  onMove: (ids: string[], to: LayerDrop) => void;
  onRename: (item: LayerItem, name: string) => void;
  onHide: (ids: string[], hidden: boolean) => void;
  onLock: (ids: string[], locked: boolean) => void;
}) => {
  const { t } = useTranslation("ui");
  const sensors = useDragSensors({ keyboard: true });
  const [folded, setFolded] = useState<ReadonlySet<string>>(new Set());
  // A group is dragged whole, so it closes over its parts.
  const [dragged, setDragged] = useState<string | null>(null);
  const rowsOf = (items: readonly LayerItem[], side: LayerSide): LayerRow[] =>
    items.flatMap((item) => [
      { id: item.id, side, item, group: null },
      ...(isGroup(item) && !folded.has(item.id) && dragged !== item.id
        ? item.parts.map((part) => ({ id: part.id, side, item: part, group: item.id }))
        : []),
    ]);
  const rows: LayerRow[] = [
    ...rowsOf(front, "front"),
    ...(text
      ? [
          { id: TEXT, side: "text" as const, item: null, group: null },
          ...rowsOf(text, "text"),
          ...rowsOf(behind, "behind"),
        ]
      : []),
  ];
  const onDragEnd = ({ active, over, delta }: DragEndEvent) => {
    setDragged(null);
    const row = rows.find(({ id }) => id === active.id);
    if (!row?.item || !over) return;
    if (over.id === active.id && Math.abs(delta.x) < INDENT) return;
    const to = dropAt(rows, String(active.id), String(over.id), delta.x);
    const own = idsOf(row.item);
    if (to) onMove(own.every((id) => selected.includes(id)) ? [...selected] : own, to);
  };
  return (
    <DndContext
      sensors={sensors}
      onDragStart={({ active }) => setDragged(String(active.id))}
      onDragCancel={() => setDragged(null)}
      onDragEnd={onDragEnd}
    >
      <SortableContext items={rows.map(({ id }) => id)} strategy={verticalListSortingStrategy}>
        <ul aria-label={t("layers.label")} className="grid grid-cols-1 gap-0.5">
          {rows.map((row) => {
            const { item } = row;
            const ids = item ? idsOf(item) : [];
            const isSelected = ids.length > 0 && ids.every((id) => selected.includes(id));
            return (
              <Row
                key={row.id}
                row={row}
                selected={isSelected}
                folded={folded.has(row.id) || dragged === row.id}
                onFold={() =>
                  setFolded((was) => {
                    const next = new Set(was);
                    if (!next.delete(row.id)) next.add(row.id);
                    return next;
                  })
                }
                onSelect={(add) => {
                  const others = selected.filter((id) => !ids.includes(id));
                  onSelect(!add ? ids : isSelected ? others : [...others, ...ids]);
                }}
                onRename={(name) => item && onRename(item, name)}
                onHide={(hidden) => onHide(ids, hidden)}
                onLock={(locked) => onLock(ids, locked)}
              />
            );
          })}
        </ul>
      </SortableContext>
    </DndContext>
  );
};
