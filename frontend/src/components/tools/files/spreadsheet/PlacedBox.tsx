import { type PointerEvent, type ReactNode, useState } from "react";

import type { CellRange } from "@/lib/spreadsheet/coords";
import { cn } from "@/ui/lib/utils";

/** The grid that boxes are placed over. */
export interface BoxGrid {
  /** Where a block of cells is drawn on the grid's scrolling layer. */
  boxOf: (range: CellRange) => { left: number; top: number; width: number; height: number };
  colWidth: (col: number) => number;
  rowHeight: (row: number) => number;
  /** How far the grid is drawn: a box is moved and sized inside it. */
  bounds: { rows: number; cols: number };
}

/** The boundary ``delta`` pixels on from line boundary ``from``, to the
 *  nearest whole line and between ``0`` and ``max``: line ``i`` lies between
 *  boundaries ``i`` and ``i + 1``. */
const snap = (from: number, delta: number, size: (line: number) => number, max: number) => {
  let at = from;
  let rest = delta;
  while (rest > 0 && at < max && rest >= size(at) / 2) rest -= size(at++);
  while (rest < 0 && at > 0 && -rest >= size(at - 1) / 2) rest += size(--at);
  return at;
};

const same = (a: CellRange, b: CellRange) =>
  a.r1 === b.r1 && a.c1 === b.c1 && a.r2 === b.r2 && a.c2 === b.c2;

interface Drag {
  /** Sizing it from its corner, rather than moving it. */
  corner: boolean;
  x: number;
  y: number;
  range: CellRange;
}

/**
 * Something placed over a sheet's cells. Its editors move it by its handle,
 * the element with ``data-canvas-handle``, and size it by its corner, a whole
 * cell at a time; ``onMove`` is told once, when the drag ends.
 */
export const PlacedBox = ({
  range: from,
  canEdit,
  onMove,
  boxOf,
  colWidth,
  rowHeight,
  bounds,
  children,
}: BoxGrid & {
  range: CellRange;
  canEdit: boolean;
  onMove: (range: CellRange) => void;
  children: ReactNode;
}) => {
  const [drag, setDrag] = useState<Drag | null>(null);

  /** Where a drag has taken the box, a whole cell at a time. */
  const dragged = ({ corner, x, y }: Drag, event: PointerEvent): CellRange => {
    const dx = event.clientX - x;
    const dy = event.clientY - y;
    if (corner) {
      return {
        ...from,
        r2: Math.max(from.r1, snap(from.r2 + 1, dy, rowHeight, bounds.rows) - 1),
        c2: Math.max(from.c1, snap(from.c2 + 1, dx, colWidth, bounds.cols) - 1),
      };
    }
    const height = from.r2 - from.r1;
    const width = from.c2 - from.c1;
    const r1 = snap(from.r1, dy, rowHeight, Math.max(0, bounds.rows - 1 - height));
    const c1 = snap(from.c1, dx, colWidth, Math.max(0, bounds.cols - 1 - width));
    return { r1, c1, r2: r1 + height, c2: c1 + width };
  };

  return (
    <div
      className={cn("group/box absolute z-[4] p-px", drag && "opacity-80")}
      style={boxOf(drag?.range ?? from)}
      onPointerDown={(event) => {
        const target = event.target as HTMLElement;
        const corner = target.closest("[data-corner]") !== null;
        const header = target.closest("[data-canvas-handle]") && !target.closest("button");
        if (!canEdit || event.button !== 0 || !(corner || header)) return;
        event.preventDefault();
        event.currentTarget.setPointerCapture(event.pointerId);
        setDrag({ corner, x: event.clientX, y: event.clientY, range: from });
      }}
      onPointerMove={(event) => {
        if (!drag) return;
        const range = dragged(drag, event);
        if (!same(range, drag.range)) setDrag({ ...drag, range });
      }}
      onPointerUp={() => {
        if (!drag) return;
        setDrag(null);
        if (!same(drag.range, from)) onMove(drag.range);
      }}
      onPointerCancel={() => setDrag(null)}
    >
      {children}
      {canEdit && (
        <div
          data-corner=""
          aria-hidden
          className="absolute right-0 bottom-0 h-3 w-3 cursor-se-resize rounded-br-lg border-primary border-r-2 border-b-2 opacity-0 transition-opacity group-hover/box:opacity-100"
        />
      )}
    </div>
  );
};
