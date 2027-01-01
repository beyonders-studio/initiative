/**
 * Whole-sheet sort by a single column.
 *
 * Reorders entire rows (like Excel's "Sort sheet by column"): each row
 * is treated as a record and rows are permuted by the value in the
 * chosen column. The document moves rows by their order keys, so cell
 * values, per-cell styles, per-row formatting and the formulas pointing at
 * them all travel with the row.
 *
 * The logic is pure (no Yjs / React) so it can be unit-tested and then
 * applied by the editor in a single collaborative transaction.
 */

import { type CellValue, keyOf, parseKey } from "@/lib/spreadsheet/coords";
import { parseCellInput } from "@/lib/spreadsheet/csv";
import type { CellFmt, RowFmt } from "@/lib/spreadsheet/styles";
import { collator } from "@/ui/lib/intl";

export type SortDirection = "asc" | "desc";

const isBlank = (v: CellValue | undefined): boolean => v === undefined || v === null || v === "";

// One reused collator for text comparison. Constructing a collator per
// comparison — which `String.prototype.localeCompare` effectively does —
// dominates sort time on large, text-heavy columns; a shared instance is
// dramatically faster. ``numeric`` gives natural ordering ("item2" before
// "item10") and ``sensitivity: "base"`` makes it case-insensitive. The
// sort still runs synchronously on the main thread, which is fine for the
// typical hundreds-to-low-thousands of rows; a sheet near MAX_ROWS
// (100k) with mostly text would be the case to revisit (e.g. a Worker).
const textCollator = collator(undefined, { numeric: true, sensitivity: "base" });

/**
 * Cross-type ordering (ascending): numbers, then text, then booleans —
 * matching Excel's sort precedence. Blanks are handled separately and
 * always sink to the bottom regardless of direction.
 */
const typeRank = (v: CellValue): number => {
  if (typeof v === "number") return 0;
  if (typeof v === "boolean") return 2;
  return 1; // string
};

/** Compare two non-blank cell values for ascending order. */
const compareValues = (a: CellValue, b: CellValue): number => {
  const ra = typeRank(a);
  const rb = typeRank(b);
  if (ra !== rb) return ra - rb;
  if (typeof a === "number" && typeof b === "number") {
    return a < b ? -1 : a > b ? 1 : 0;
  }
  if (typeof a === "boolean" && typeof b === "boolean") {
    return a === b ? 0 : a ? 1 : -1; // false < true
  }
  // Natural (numeric-aware), case-insensitive text compare so "item2"
  // sorts before "item10" and "Apple" next to "apple".
  return textCollator.compare(String(a), String(b));
};

interface SortSheetOptions {
  column: number;
  direction: SortDirection;
  /** First row included in the sort; rows above stay pinned (e.g. frozen
   *  header rows). Defaults to 0. */
  startRow?: number;
  /** Last row included, such as a table's. Defaults to the last one in use. */
  endRow?: number;
}

/**
 * The positions of ``values`` in sorted order. Blanks sink either way, and
 * equal values (blanks too) keep their order.
 */
const sortedOrder = (
  values: readonly (CellValue | undefined)[],
  direction: SortDirection
): number[] =>
  values
    .map((value, index) => ({ value, index }))
    .sort((a, b) => {
      const aBlank = isBlank(a.value);
      const bBlank = isBlank(b.value);
      if (aBlank && bBlank) return a.index - b.index;
      if (aBlank) return 1;
      if (bBlank) return -1;
      const base = compareValues(a.value as CellValue, b.value as CellValue);
      if (base !== 0) return direction === "asc" ? base : -base;
      return a.index - b.index;
    })
    .map((entry) => entry.index);

/**
 * The rows of a sheet sorted by one column: the band from ``startRow`` to
 * ``endRow`` or the last row holding any data or formatting, as the positions they hold
 * now, in their new order. ``null`` when the sort changes nothing.
 */
export const sortSheetByColumn = (
  cells: ReadonlyMap<string, CellValue>,
  cellStyles: Record<string, CellFmt>,
  rowFmt: Record<string, RowFmt>,
  options: SortSheetOptions
): number[] | null => {
  const { column, direction } = options;
  const startRow = Math.max(0, options.startRow ?? 0);

  let maxRow = -1;
  for (const key of [...cells.keys(), ...Object.keys(cellStyles)]) {
    const p = parseKey(key);
    if (p && p[0] > maxRow) maxRow = p[0];
  }
  for (const key of Object.keys(rowFmt)) maxRow = Math.max(maxRow, Number(key));
  maxRow = Math.min(maxRow, options.endRow ?? maxRow);
  if (maxRow < startRow) return null;

  const values = Array.from({ length: maxRow - startRow + 1 }, (_, i) =>
    cells.get(keyOf(startRow + i, column))
  );
  const order = sortedOrder(values, direction);
  return order.some((index, i) => index !== i) ? order.map((index) => startRow + index) : null;
};

/** The order a document table's column sorts in, its cells' text read as if
 *  typed into a sheet: the kit's `sortCells`. */
export const sortCellTexts = (texts: readonly string[], descending: boolean): number[] =>
  sortedOrder(
    texts.map((text) => parseCellInput(text).value),
    descending ? "desc" : "asc"
  );
