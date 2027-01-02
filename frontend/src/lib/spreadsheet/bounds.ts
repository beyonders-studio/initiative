/**
 * Where a sheet ends, and how you move around inside it.
 *
 * A sheet has three extents, and conflating them is how a cursor ends up on
 * a cell that isn't rendered, or a paste writes where nothing can ever show
 * it:
 *
 * - **the ceiling** ({@link CEILING}) — the hard maximum a workbook may
 *   reach. A cell past it is refused when the file is saved, so a write
 *   beyond here is a write that disappears.
 * - **the canvas** ({@link SheetBounds}) — how far the grid currently
 *   renders. Grows as data or scrolling reaches its edge, never past the
 *   ceiling.
 * - **the used range** ({@link usedRange}) — what is actually occupied.
 *   Drives "go to the end of the data" navigation and any operation that
 *   wants the real extent rather than the canvas.
 *
 * {@link sheetGrid} bundles the canvas with the other facts about which
 * cells exist — today, which rows and columns are hidden — and answers the
 * four questions the editor keeps asking: normalize a selection, walk a
 * range, step one cell, and list what to render. Every one of those has to
 * change when a cell can span more than one coordinate, so they live behind
 * one object rather than as loops written out at each call site.
 */

import type { CellSpan } from "./content";
import {
  type CellRange,
  type CellValue,
  keyOf,
  normalizeRange,
  parseKey,
  rangeContains,
} from "./coords";

export const DEFAULT_ROWS = 100;
export const DEFAULT_COLS = 26;

/** The hard ceiling. */
export const MAX_ROWS = 100_000;
export const MAX_COLS = 1_000;

/** How far a sheet's grid currently extends. */
export interface SheetBounds {
  rows: number;
  cols: number;
}

export const CEILING: SheetBounds = { rows: MAX_ROWS, cols: MAX_COLS };

/** The ``rows`` x ``cols`` cells from ``cell`` that something placed on a sheet
 *  covers; ``null`` for none, or for any outside the grid. */
export const placedBlock = (entry: {
  cell?: unknown;
  rows?: unknown;
  cols?: unknown;
}): { cell: string; rows: number; cols: number } | null => {
  const at = typeof entry.cell === "string" ? parseKey(entry.cell) : null;
  const { rows, cols } = entry as { rows: number; cols: number };
  if (!at || !Number.isInteger(rows) || !Number.isInteger(cols) || rows < 1 || cols < 1)
    return null;
  if (at[0] + rows > MAX_ROWS || at[1] + cols > MAX_COLS) return null;
  return { cell: keyOf(at[0], at[1]), rows, cols };
};

/** ``items``, which are in order of their places ({@link byPlace}), without one
 *  that overlaps an item before it, at most ``max`` of them. */
export const withoutOverlap = <T extends { range: CellRange }>(items: T[], max: number): T[] => {
  const kept: T[] = [];
  // The last row each column is covered to by a kept item. Each of those starts
  // at or above the one being looked at, so the two overlap where a column they
  // share is covered down to its first row.
  const covered = new Array<number>(MAX_COLS).fill(-1);
  for (const item of items) {
    if (kept.length >= max) break;
    const { r1, c1, r2, c2 } = item.range;
    let col = c1;
    while (col <= c2 && covered[col] < r1) col++;
    if (col <= c2) continue;
    covered.fill(r2, c1, c2 + 1);
    kept.push(item);
  }
  return kept;
};

/** A cell coordinate. */
export interface CellPos {
  row: number;
  col: number;
}

/** The rectangle a sparse cell map actually occupies, or ``null`` when it
 *  holds nothing. Unlike ``boundingBox`` this is a range, not a size, so it
 *  says where the data *starts* as well as where it ends. */
export const usedRange = (
  cells: ReadonlyMap<string, CellValue> | Record<string, CellValue>
): CellRange | null => {
  let r1 = Number.POSITIVE_INFINITY;
  let c1 = Number.POSITIVE_INFINITY;
  let r2 = -1;
  let c2 = -1;
  const keys = cells instanceof Map ? cells.keys() : Object.keys(cells);
  for (const key of keys) {
    const parsed = parseKey(key);
    if (!parsed) continue;
    const [row, col] = parsed;
    if (row < r1) r1 = row;
    if (col < c1) c1 = col;
    if (row > r2) r2 = row;
    if (col > c2) c2 = col;
  }
  return r2 < 0 ? null : { r1, c1, r2, c2 };
};

/**
 * Split a block of writes into what fits under the ceiling and how much
 * didn't. Cells past it can't be rendered and don't survive a save, so a
 * caller reports the drop rather than writing them into the dark.
 */
export const clipToCeiling = (
  cells: Record<string, CellValue>,
  ceiling: SheetBounds = CEILING
): { kept: Record<string, CellValue>; dropped: number } => {
  const kept: Record<string, CellValue> = {};
  let dropped = 0;
  for (const [key, value] of Object.entries(cells)) {
    const parsed = parseKey(key);
    if (!parsed) continue;
    const [row, col] = parsed;
    if (row >= ceiling.rows || col >= ceiling.cols) {
      dropped++;
      continue;
    }
    kept[keyOf(row, col)] = value;
  }
  return { kept, dropped };
};

/** What a sheet's grid is shaped like: how far it extends, which lines it
 *  draws at zero size, and which cells are merged into one — which is why
 *  every traversal below goes through {@link sheetGrid} rather than being
 *  written out at its call site. */
export interface SheetShape {
  bounds: SheetBounds;
  isRowHidden?: (row: number) => boolean;
  isColHidden?: (col: number) => boolean;
  /** Merged blocks, by their top-left cell. */
  merges?: Record<string, CellSpan>;
}

export interface SheetGrid {
  bounds: SheetBounds;
  /** Pull a coordinate inside the canvas. */
  clampCell: (pos: CellPos) => CellPos;
  /** Pull a range's corners inside the canvas. */
  clampRange: (range: CellRange) => CellRange;
  /** The effective selection for a drag from ``anchor`` to ``focus``: the
   *  rectangle of the two corners, grown until it cuts no merged block in
   *  half. */
  normalizeSelection: (anchor: CellPos, focus: CellPos) => CellRange;
  /** Visit every cell of a range that holds a value in its own right: not
   *  the cells a merged block covers beyond its top-left one. */
  forEachCell: (range: CellRange, visit: (row: number, col: number) => void) => void;
  /** One step from ``pos``, skipping over lines that aren't drawn and over
   *  merged blocks, landing on a block's top-left cell. A step that would
   *  leave the canvas stays put. */
  step: (pos: CellPos, dRow: number, dCol: number) => CellPos;
  /** The merged block covering a cell, or ``null``. */
  blockAt: (row: number, col: number) => CellRange | null;
  /** Every merged block. */
  blocks: readonly CellRange[];
}

const clampIndex = (value: number, limit: number): number =>
  Math.max(0, Math.min(Math.trunc(value), limit - 1));

export const sheetGrid = (shape: SheetShape): SheetGrid => {
  const { bounds } = shape;
  const rowHidden = shape.isRowHidden ?? (() => false);
  const colHidden = shape.isColHidden ?? (() => false);
  const blocks = Object.entries(shape.merges ?? {}).map(([key, span]) => {
    const [r1, c1] = parseKey(key) as [number, number];
    return { r1, c1, r2: r1 + span.rows - 1, c2: c1 + span.cols - 1 };
  });
  // Each row's blocks, found the first time the row is asked about: a range
  // visits every cell of a row, and the grid draws a row at a time.
  const byRow = new Map<number, CellRange[]>();
  const blockAt = (row: number, col: number): CellRange | null => {
    if (blocks.length === 0) return null;
    let inRow = byRow.get(row);
    if (!inRow) {
      inRow = blocks.filter((block) => block.r1 <= row && row <= block.r2);
      byRow.set(row, inRow);
    }
    return inRow.find((block) => rangeContains(block, row, col)) ?? null;
  };

  const clampCell = ({ row, col }: CellPos): CellPos => ({
    row: clampIndex(row, bounds.rows),
    col: clampIndex(col, bounds.cols),
  });

  const clampRange = (range: CellRange): CellRange => ({
    r1: clampIndex(range.r1, bounds.rows),
    c1: clampIndex(range.c1, bounds.cols),
    r2: clampIndex(range.r2, bounds.rows),
    c2: clampIndex(range.c2, bounds.cols),
  });

  // Walk one axis until a line that is actually drawn turns up. A run of
  // hidden lines is stepped over in one move; running out of drawn lines
  // leaves the position where it was, so the cursor never lands on
  // something invisible and never falls off the end.
  const stepAxis = (
    from: number,
    delta: number,
    limit: number,
    hidden: (i: number) => boolean
  ): number => {
    if (delta === 0) return from;
    const direction = Math.sign(delta);
    let remaining = Math.abs(delta);
    let at = from;
    while (remaining > 0) {
      let next = at + direction;
      while (next >= 0 && next < limit && hidden(next)) next += direction;
      if (next < 0 || next >= limit) break;
      at = next;
      remaining--;
    }
    return at;
  };

  return {
    bounds,
    clampCell,
    clampRange,
    normalizeSelection: (anchor, focus) => {
      let range = clampRange(normalizeRange(anchor, focus));
      // A block the range only partly covers pulls the range out to cover it,
      // which can reach another block; repeat until nothing changes.
      for (let grown = true; grown; ) {
        grown = false;
        for (const b of blocks) {
          if (b.r1 > range.r2 || b.r2 < range.r1 || b.c1 > range.c2 || b.c2 < range.c1) continue;
          const next = {
            r1: Math.min(range.r1, b.r1),
            c1: Math.min(range.c1, b.c1),
            r2: Math.max(range.r2, b.r2),
            c2: Math.max(range.c2, b.c2),
          };
          if (
            next.r1 !== range.r1 ||
            next.c1 !== range.c1 ||
            next.r2 !== range.r2 ||
            next.c2 !== range.c2
          ) {
            range = next;
            grown = true;
          }
        }
      }
      return range;
    },
    forEachCell: (range, visit) => {
      const { r1, c1, r2, c2 } = range;
      for (let r = r1; r <= r2; r++) {
        for (let c = c1; c <= c2; c++) {
          const block = blockAt(r, c);
          if (!block || (block.r1 === r && block.c1 === c)) visit(r, c);
        }
      }
    },
    step: (pos, dRow, dCol) => {
      // Leave a block from its far side, and land on a block's top-left.
      const from = blockAt(pos.row, pos.col);
      const row = from ? (dRow > 0 ? from.r2 : from.r1) : pos.row;
      const col = from ? (dCol > 0 ? from.c2 : from.c1) : pos.col;
      const next = {
        row: stepAxis(clampIndex(row, bounds.rows), dRow, bounds.rows, rowHidden),
        col: stepAxis(clampIndex(col, bounds.cols), dCol, bounds.cols, colHidden),
      };
      const into = blockAt(next.row, next.col);
      return into ? { row: into.r1, col: into.c1 } : next;
    },
    blockAt,
    blocks,
  };
};
