/**
 * Filter panels: a table's column as a box of buttons over the sheet, one for
 * each value, which set the column's filter. Excel calls one a slicer.
 *
 * Pure.
 */
import { isLongerThan } from "@/ui/lib/cut";

import { placedBlock } from "./bounds";
import { type CellRange, isRecord, parseKey } from "./coords";
import { isId } from "./sheets";
import type { SheetTable } from "./tables";

/** A panel over ``rows`` x ``cols`` cells from ``cell``, for the column at
 *  ``column`` of the sheet's table ``table``. */
export interface FilterPanel {
  cell: string;
  rows: number;
  cols: number;
  table: string;
  column: number;
  /** What it says at its top, where that isn't the column's name. */
  title?: string;
}

/** At most this many per sheet. */
export const MAX_FILTER_PANELS = 100;
const MAX_TITLE = 255;

export const filterPanelRange = ({ cell, rows, cols }: FilterPanel): CellRange => {
  const [r1, c1] = parseKey(cell) as [number, number];
  return { r1, c1, r2: r1 + rows - 1, c2: c1 + cols - 1 };
};

/** A sheet's panels, each for a column one of its ``tables`` has. */
export const sanitizeFilterPanels = (
  raw: unknown,
  tables: Record<string, SheetTable>
): Record<string, FilterPanel> => {
  const out: [string, FilterPanel][] = [];
  for (const [id, entry] of Object.entries(isRecord(raw) ? raw : {})) {
    if (out.length >= MAX_FILTER_PANELS) break;
    const block = isId(id) && isRecord(entry) ? placedBlock(entry) : null;
    if (!block) continue;
    const { table, column, title } = entry as Partial<FilterPanel>;
    if (typeof table !== "string" || !Object.hasOwn(tables, table)) continue;
    const { headerRow, filterButtons, cols: width } = tables[table];
    if (!headerRow || !filterButtons) continue;
    if (column === undefined || !Number.isInteger(column) || column < 0 || column >= width)
      continue;
    out.push([
      id,
      {
        ...block,
        table,
        column,
        ...(typeof title === "string" && title.trim() && !isLongerThan(title, MAX_TITLE)
          ? { title }
          : {}),
      },
    ]);
  }
  return Object.fromEntries(out);
};
