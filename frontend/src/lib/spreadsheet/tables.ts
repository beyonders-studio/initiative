/**
 * A sheet's tables: blocks of cells with one style (`ui/table-style.ts`).
 *
 * Pure, as `styles.ts` is. Mirrors ``_normalize_tables`` in
 * ``backend/app/services/tenant/files_spreadsheet.py``.
 */
import type { CellStyle } from "@/ui/cell-format";
import { TABLE_SWITCHES, type TableFormat, tableCellLook, tableStyleOf } from "@/ui/table-style";

import { MAX_COLS, MAX_ROWS } from "./bounds";
import {
  type CellRange,
  type CellValue,
  keyOf,
  parseKey,
  rangeContains,
  rangesOverlap,
} from "./coords";
import { isFormula, translateFormula } from "./formula-refs";
import { type SortDirection, sortedOrder } from "./sort";
import type { CellFmt, RowFmt } from "./styles";

/** A table over ``rows`` x ``cols`` cells from ``cell``: its style, and the
 *  parts of it that are on. */
export interface SheetTable extends TableFormat {
  cell: string;
  rows: number;
  cols: number;
}

/** At most this many tables per sheet, as the backend allows. */
export const MAX_TABLES = 1_000;

/** A table's id, unique in its sheet, as the backend allows. */
const TABLE_ID_RE = /^[A-Za-z0-9_-]{1,64}$/;

const isRecord = (v: unknown): v is Record<string, unknown> =>
  typeof v === "object" && v !== null && !Array.isArray(v);

/** The cells a table covers. */
export const tableRange = ({ cell, rows, cols }: SheetTable): CellRange => {
  const [r1, c1] = parseKey(cell) as [number, number];
  return { r1, c1, r2: r1 + rows - 1, c2: c1 + cols - 1 };
};

export const tableAt = (range: CellRange, format: TableFormat): SheetTable => ({
  ...format,
  cell: keyOf(range.r1, range.c1),
  rows: range.r2 - range.r1 + 1,
  cols: range.c2 - range.c1 + 1,
});

/** What a table says of its look: a style there is, and the parts that are
 *  on. A part that is off is left out. */
export const sanitizeTableFormat = (raw: Record<string, unknown>): TableFormat => {
  const out: TableFormat = {};
  if (typeof raw.style === "string" && tableStyleOf(raw.style)) out.style = raw.style;
  for (const key of TABLE_SWITCHES) if (raw[key] === true) out[key] = true;
  return out;
};

/** A sheet's tables inside the grid: one that overlaps another before it, by
 *  row, column, size and id, is left out. */
export const sanitizeTables = (raw: unknown): Record<string, SheetTable> => {
  if (!isRecord(raw)) return {};
  const found: { id: string; range: CellRange; format: TableFormat }[] = [];
  for (const [id, entry] of Object.entries(raw)) {
    if (!TABLE_ID_RE.test(id) || !isRecord(entry)) continue;
    const at = typeof entry.cell === "string" ? parseKey(entry.cell) : null;
    const { rows, cols } = entry as { rows: number; cols: number };
    if (!at || !Number.isInteger(rows) || !Number.isInteger(cols) || rows < 1 || cols < 1) continue;
    if (at[0] + rows > MAX_ROWS || at[1] + cols > MAX_COLS) continue;
    const range = { r1: at[0], c1: at[1], r2: at[0] + rows - 1, c2: at[1] + cols - 1 };
    found.push({ id, range, format: sanitizeTableFormat(entry) });
  }
  found.sort(
    ({ id: a, range: p }, { id: b, range: q }) =>
      p.r1 - q.r1 || p.c1 - q.c1 || p.r2 - q.r2 || p.c2 - q.c2 || (a < b ? -1 : 1)
  );
  const kept: typeof found = [];
  for (const table of found) {
    if (kept.length >= MAX_TABLES) break;
    if (!kept.some(({ range }) => rangesOverlap(range, table.range))) kept.push(table);
  }
  return Object.fromEntries(kept.map(({ id, range, format }) => [id, tableAt(range, format)]));
};

/** The id of the table a cell is in. */
export const tableOver = (
  tables: Record<string, SheetTable>,
  row: number,
  col: number
): string | undefined =>
  Object.keys(tables).find((id) => rangeContains(tableRange(tables[id]), row, col));

/**
 * What a sheet's tables draw on a cell, or on the merged block from it. Hidden
 * rows don't count toward the stripes. The line between two cells is drawn by
 * the one before it alone: a grid's cells lie side by side, so both drawing it
 * would double it.
 */
export const tableLooks = (
  tables: Record<string, SheetTable>,
  rows: Record<string, RowFmt>
): ((row: number, col: number, block?: CellRange | null) => CellStyle | undefined) => {
  const hidden = Object.keys(rows)
    .filter((row) => rows[row].hidden)
    .map(Number);
  const isHidden = new Set(hidden);
  const drawn = Object.values(tables).flatMap((table) => {
    const spec = tableStyleOf(table.style);
    if (!spec) return [];
    const range = tableRange(table);
    const headerRows = table.headerRow ? 1 : 0;
    const shape = { ...table, headerRows };
    return [{ spec, shape, range, hidden: hidden.filter((row) => row >= range.r1 + headerRows) }];
  });
  return (row, col, block) => {
    const table = drawn.find(({ range }) => rangeContains(range, row, col));
    if (!table) return undefined;
    const { spec, shape, range } = table;
    const top = row - range.r1;
    const look = tableCellLook(
      spec,
      shape,
      {
        top,
        left: col - range.c1,
        bottom: Math.min(block?.r2 ?? row, range.r2) - range.r1,
        right: Math.min(block?.c2 ?? col, range.c2) - range.c1,
      },
      top - shape.headerRows - table.hidden.filter((at) => at < row).length
    );
    if (!look.border) return look;
    const border = { ...look.border };
    if (row > range.r1 && !isHidden.has(row - 1)) delete border.top;
    if (col > range.c1) delete border.left;
    return { ...look, border };
  };
};

/** The block of filled cells around a cell, up to the empty lines round it, as
 *  Excel takes it for a table. */
export const regionAround = (
  cells: ReadonlyMap<string, CellValue>,
  row: number,
  col: number
): CellRange => {
  const at = { r1: row, c1: col, r2: row, c2: col };
  const filled = (r1: number, c1: number, r2: number, c2: number) => {
    for (let r = Math.max(r1, 0); r <= r2; r++)
      for (let c = Math.max(c1, 0); c <= c2; c++) if (cells.has(keyOf(r, c))) return true;
    return false;
  };
  for (;;) {
    const { r1, c1, r2, c2 } = at;
    if (r1 > 0 && filled(r1 - 1, c1 - 1, r1 - 1, c2 + 1)) at.r1--;
    else if (filled(r2 + 1, c1 - 1, r2 + 1, c2 + 1)) at.r2++;
    else if (c1 > 0 && filled(r1 - 1, c1 - 1, r2 + 1, c1 - 1)) at.c1--;
    else if (filled(r1 - 1, c2 + 1, r2 + 1, c2 + 1)) at.c2++;
    else return at;
  }
};

/** The tables that grow when ``written`` cells are filled, with the blocks
 *  they take: one grows over the empty rows right under it as they are
 *  written in, unless it ends in a total. */
export const grownTables = (
  tables: Record<string, SheetTable>,
  cells: ReadonlyMap<string, CellValue>,
  written: readonly string[]
): [string, CellRange][] => {
  if (written.length === 0) return [];
  const at = written.map((key) => parseKey(key) as [number, number]);
  return Object.entries(tables).flatMap(([id, table]): [string, CellRange][] => {
    if (table.totalRow) return [];
    const range = tableRange(table);
    const rows = new Set(at.filter(([, c]) => c >= range.c1 && c <= range.c2).map(([r]) => r));
    const isEmpty = (row: number) => {
      for (let c = range.c1; c <= range.c2; c++) {
        if (cells.has(keyOf(row, c)) || tableOver(tables, row, c)) return false;
      }
      return true;
    };
    let { r2 } = range;
    while (rows.has(r2 + 1) && isEmpty(r2 + 1)) r2++;
    return r2 > range.r2 ? [[id, { ...range, r2 }]] : [];
  });
};

/** The rows of a table a sort moves: those between its header and its total. */
export const tableBody = (table: SheetTable): CellRange => {
  const { r1, r2, ...cols } = tableRange(table);
  return { ...cols, r1: r1 + (table.headerRow ? 1 : 0), r2: r2 - (table.totalRow ? 1 : 0) };
};

/**
 * What a sort of a table by one of its columns writes to its cells and to
 * their formats, by position; ``null`` when it changes nothing. The cells
 * beside the table stay where they are, as do its hidden rows, and a formula
 * goes on reading what is in its own row, as a copied one does.
 */
export const sortedTable = (
  table: SheetTable,
  cells: ReadonlyMap<string, CellValue>,
  cellStyles: Record<string, CellFmt>,
  rows: Record<string, RowFmt>,
  column: number,
  direction: SortDirection
): { cells: [string, CellValue][]; formats: [string, CellFmt | undefined][] } | null => {
  const body = tableBody(table);
  const shown: number[] = [];
  for (let row = body.r1; row <= body.r2; row++) if (!rows[row]?.hidden) shown.push(row);
  const order = sortedOrder(
    shown.map((row) => cells.get(keyOf(row, column))),
    direction
  );
  const out: NonNullable<ReturnType<typeof sortedTable>> = { cells: [], formats: [] };
  order.forEach((from, index) => {
    if (from === index) return;
    const [source, target] = [shown[from], shown[index]];
    for (let col = body.c1; col <= body.c2; col++) {
      const value = cells.get(keyOf(source, col)) ?? null;
      out.cells.push([
        keyOf(target, col),
        isFormula(value ?? undefined)
          ? translateFormula(value as string, target - source, 0)
          : value,
      ]);
      out.formats.push([keyOf(target, col), cellStyles[keyOf(source, col)]]);
    }
  });
  return out.cells.length > 0 ? out : null;
};
