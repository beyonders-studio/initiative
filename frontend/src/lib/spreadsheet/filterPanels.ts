/**
 * Filter panels: a table's column as a box of buttons over the sheet, one for
 * each value, which set the column's filter. Excel calls one a slicer.
 *
 * Pure. Mirrors ``_normalize_filter_panels`` in
 * ``backend/app/services/tenant/files_spreadsheet.py``.
 */
import { MAX_COLS, MAX_ROWS } from "./bounds";
import { type CellRange, parseKey } from "./coords";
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

/** At most this many per sheet, as the backend allows. */
export const MAX_FILTER_PANELS = 100;
const MAX_TITLE = 255;
const ID_RE = /^[A-Za-z0-9_-]{1,64}$/;

export const filterPanelRange = ({ cell, rows, cols }: FilterPanel): CellRange => {
  const [r1, c1] = parseKey(cell) as [number, number];
  return { r1, c1, r2: r1 + rows - 1, c2: c1 + cols - 1 };
};

/** A sheet's panels, each for a column one of its ``tables`` has. */
export const sanitizeFilterPanels = (
  raw: unknown,
  tables: Record<string, SheetTable>
): Record<string, FilterPanel> => {
  const out: Record<string, FilterPanel> = {};
  if (typeof raw !== "object" || raw === null) return out;
  for (const [id, entry] of Object.entries(raw as Record<string, FilterPanel | null>)) {
    if (Object.keys(out).length >= MAX_FILTER_PANELS) break;
    if (!ID_RE.test(id) || typeof entry !== "object" || entry === null) continue;
    const at = typeof entry.cell === "string" ? parseKey(entry.cell) : null;
    const { rows, cols, table, column, title } = entry;
    if (!at || !Number.isInteger(rows) || !Number.isInteger(cols) || rows < 1 || cols < 1) continue;
    if (at[0] + rows > MAX_ROWS || at[1] + cols > MAX_COLS) continue;
    if (typeof table !== "string" || !Object.hasOwn(tables, table)) continue;
    const { headerRow, filterButtons, cols: width } = tables[table];
    if (!headerRow || !filterButtons) continue;
    if (!Number.isInteger(column) || column < 0 || column >= width) continue;
    out[id] = {
      cell: `${at[0]}:${at[1]}`,
      rows,
      cols,
      table,
      column,
      ...(typeof title === "string" && title.trim() && title.length <= MAX_TITLE ? { title } : {}),
    };
  }
  return out;
};
