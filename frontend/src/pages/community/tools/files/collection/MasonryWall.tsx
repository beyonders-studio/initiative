import { type ClientRect, closestCenter, type UniqueIdentifier } from "@dnd-kit/core";
import { arrayMove, sortableKeyboardCoordinates } from "@dnd-kit/sortable";
import { type ReactNode, useCallback, useEffect, useMemo, useRef, useState } from "react";

import { SortableList, type SortableListProps } from "@/pages/community/tools/ToolIndexSortable";

/** One thing on the wall: its identity, its shape, and how to draw it. */
export interface MasonryEntry {
  key: number;
  /** Width over height. What the wall lays out from — no measuring. */
  aspectRatio: number;
  /** Pixels it takes below its picture, for its card. */
  below?: number;
  render: () => ReactNode;
}

/** A drag that puts the wall's entries in order. */
export type WallSorting = Pick<
  SortableListProps,
  "ids" | "onMove" | "onDragging" | "disabled" | "overlay"
>;

interface MasonryWallProps {
  entries: MasonryEntry[];
  /** The narrowest a column gets before the wall drops one. */
  minColumnWidth: number;
  gap?: number;
  /** How far beyond the viewport, in pixels, an entry is kept mounted. */
  overscan?: number;
  /** Given, its entries are {@link SortableList} items, dragged into order. */
  sorting?: WallSorting;
}

interface Placement {
  entry: MasonryEntry;
  left: number;
  top: number;
  width: number;
  height: number;
}

/** Each entry at the foot of the shortest column, in order, and how tall that
 *  makes the wall. */
export const pack = (
  entries: MasonryEntry[],
  { columns, columnWidth, gap }: { columns: number; columnWidth: number; gap: number }
) => {
  const heights = new Array<number>(columns).fill(0);
  const placements = entries.map((entry): Placement => {
    const column = heights.indexOf(Math.min(...heights));
    const height = columnWidth / entry.aspectRatio + (entry.below ?? 0);
    const top = heights[column];
    heights[column] += height + gap;
    return { entry, left: column * (columnWidth + gap), top, width: columnWidth, height };
  });
  return { placements, height: Math.max(0, Math.max(...heights) - gap) };
};

/** The last answer, kept: every tile asks the same, each time a drag moves. */
const keepingLast = <T,>(work: (from: number, to: number) => T) => {
  let kept: { from: number; to: number; answer: T } | undefined;
  return (from: number, to: number) => {
    if (kept?.from !== from || kept.to !== to) kept = { from, to, answer: work(from, to) };
    return kept.answer;
  };
};

/**
 * How a wall makes room for an entry dragged over it: every other one moves to
 * where it would stand with the wall packed that way, and the entry takes the
 * nearest of the places it could land in, which the arrow keys step through
 * too. All of it follows from the shapes, so those places hold still while the
 * wall moves around the pointer.
 */
export const makingRoom = (
  placements: Placement[],
  packed: (entries: MasonryEntry[]) => Placement[]
): Required<Pick<SortableListProps, "strategy" | "collisionDetection" | "keyboard">> => {
  const entries = placements.map(({ entry }) => entry);
  const indexes = new Map(entries.map(({ key }, index) => [String(key), index]));
  // Where each entry would stand, by where it is now.
  const ifDropped = keepingLast((from, to) =>
    arrayMove(packed(arrayMove(entries, from, to)), to, from)
  );
  // With one out of the way at the end, each other stands where it would land
  // if it were dropped in that one's place.
  const withoutIt = keepingLast((from, last) => packed(arrayMove(entries, from, last)));

  /** Where the entry dragged could land, on the screen. */
  const landings = (
    dragged: UniqueIdentifier,
    { width, height }: ClientRect,
    tiles: Map<UniqueIdentifier, ClientRect>
  ) => {
    const from = indexes.get(String(dragged));
    const rects = new Map<UniqueIdentifier, ClientRect>();
    if (from === undefined) return rects;
    const places = withoutIt(from, entries.length - 1);
    for (const [id, tile] of tiles) {
      const index = indexes.get(String(id));
      if (index === undefined) continue;
      // Any tile says where the wall's corner is on the screen.
      const left = tile.left - placements[index].left + places[index].left;
      const top = tile.top - placements[index].top + places[index].top;
      rects.set(id, { left, top, width, height, right: left + width, bottom: top + height });
    }
    return rects;
  };

  return {
    strategy: ({ activeIndex, overIndex, index }) => {
      const now = placements[index];
      const next = ifDropped(activeIndex, overIndex)[index];
      if (!now || !next) return null;
      return { x: next.left - now.left, y: next.top - now.top, scaleX: 1, scaleY: 1 };
    },
    collisionDetection: (drag) =>
      closestCenter({
        ...drag,
        droppableRects: landings(drag.active.id, drag.collisionRect, drag.droppableRects),
      }),
    keyboard: (event, { context, ...drag }) => {
      const { active, collisionRect, droppableRects } = context;
      if (!active || !collisionRect) return undefined;
      return sortableKeyboardCoordinates(event, {
        ...drag,
        context: { ...context, droppableRects: landings(active.id, collisionRect, droppableRects) },
      });
    },
  };
};

/** The app's scroller, found once. */
const scroller = () => document.querySelector<HTMLElement>("[data-app-scroll]");

/**
 * A wall of pictures at their own shapes, packed into columns, of which only
 * the ones near the viewport are in the DOM.
 *
 * Nothing is measured. Every picture arrives knowing its shape, so a
 * column's contents and heights follow from the width alone: each entry goes
 * to the shortest column, in order. That is what makes the wall stable — a
 * page arriving underneath appends to the columns without moving anything
 * above it, a resize recomputes the whole thing in one pass, and the tile
 * somebody is looking at is never remounted because a neighbour changed.
 *
 * Virtualization is a window over the placements: the container is given the
 * wall's full height, and only the entries whose box crosses the viewport
 * (plus `overscan`) are rendered, absolutely positioned. Scrolling is read off
 * the app's scroller, throttled to a frame.
 */
export const MasonryWall = ({
  entries,
  minColumnWidth,
  gap = 12,
  overscan = 800,
  sorting,
}: MasonryWallProps) => {
  const ref = useRef<HTMLDivElement | null>(null);
  const [width, setWidth] = useState(0);
  // The slice of the wall in view, in wall-relative pixels.
  const [window, setWindow] = useState<{ top: number; bottom: number } | null>(null);

  useEffect(() => {
    const element = ref.current;
    if (!element) return;
    setWidth(element.clientWidth);
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => setWidth(element.clientWidth));
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  const { placements, height, room } = useMemo(() => {
    const columns = Math.max(1, Math.floor((width + gap) / (minColumnWidth + gap)));
    const columnWidth = (width - gap * (columns - 1)) / columns;
    const packed = (items: MasonryEntry[]) => pack(items, { columns, columnWidth, gap });
    const wall = packed(width > 0 ? entries : []);
    return { ...wall, room: makingRoom(wall.placements, (items) => packed(items).placements) };
  }, [entries, width, minColumnWidth, gap]);

  // Where the viewport is over the wall. Read on scroll and on resize, a frame
  // at a time; the wall's own offset inside the scroller is read each time
  // rather than cached, because what is above it (a filter panel opening, an
  // upload strip appearing) moves it.
  const measure = useCallback(() => {
    const element = ref.current;
    const target = scroller();
    if (!element) return;
    const rect = element.getBoundingClientRect();
    const viewportTop = target ? target.getBoundingClientRect().top : 0;
    const viewportHeight = target ? target.clientHeight : globalThis.innerHeight;
    const top = viewportTop - rect.top;
    setWindow({ top: top - overscan, bottom: top + viewportHeight + overscan });
  }, [overscan]);

  useEffect(() => {
    const target: HTMLElement | Window = scroller() ?? globalThis.window;
    let frame: number | null = null;
    const onScroll = () => {
      if (frame !== null) return;
      frame = requestAnimationFrame(() => {
        frame = null;
        measure();
      });
    };
    measure();
    target.addEventListener("scroll", onScroll, { passive: true });
    globalThis.addEventListener("resize", onScroll);
    return () => {
      target.removeEventListener("scroll", onScroll);
      globalThis.removeEventListener("resize", onScroll);
      if (frame !== null) cancelAnimationFrame(frame);
    };
  }, [measure]);

  // The wall changed shape under the viewport: re-read where the viewport is.
  useEffect(() => {
    measure();
  }, [height, measure]);

  const visible =
    window === null
      ? placements.slice(0, 0)
      : placements.filter((p) => p.top + p.height >= window.top && p.top <= window.bottom);

  const wall = (
    <div ref={ref} className="relative w-full" style={{ height }}>
      {visible.map((placement) => (
        <div
          key={placement.entry.key}
          className="absolute"
          style={{
            left: placement.left,
            top: placement.top,
            width: placement.width,
            height: placement.height,
          }}
        >
          {placement.entry.render()}
        </div>
      ))}
    </div>
  );
  return sorting ? (
    <SortableList {...sorting} {...room}>
      {wall}
    </SortableList>
  ) : (
    wall
  );
};
