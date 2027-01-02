/**
 * A sheet's tables: blocks of cells with one style (`ui/table-style.ts`), a
 * name formulas know them by (`table-refs.ts`) and filters (`filters.ts`).
 *
 * Pure, as `styles.ts` is.
 */
import type { CellStyle } from "@/ui/cell-format";
import { isLongerThan } from "@/ui/lib/cut";
import {
  type OwnTableStyles,
  TABLE_SWITCHES,
  type TableFormat,
  tableCellLook,
  tableStyleOf,
} from "@/ui/table-style";

import { placedBlock, withoutOverlap } from "./bounds";
import {
  byPlace,
  type CellRange,
  type CellValue,
  isRecord,
  keyOf,
  parseKey,
  rangeContains,
} from "./coords";
import { sanitizeFilters, type TableFilters } from "./filters";
import { isFormula, translateFormula } from "./formula-refs";
import { isId, type SheetId } from "./sheets";
import { type SortDirection, sortedOrder } from "./sort";
import type { CellFmt, RowFmt } from "./styles";
import {
  columnNames,
  freeTableName,
  isTableName,
  type NamedTable,
  newTableName,
  tableNameKey,
} from "./table-refs";

/** What a table is, past the cells it covers. */
export interface TableSettings extends TableFormat {
  /** What formulas know it by, unlike any other table's in the workbook. */
  name?: string;
  /** Its header has a button on each column, which filters by it. */
  filterButtons?: boolean;
  filters?: TableFilters;
}

/** A table over ``rows`` x ``cols`` cells from ``cell``: its style, and the
 *  parts of it that are on. */
export interface SheetTable extends TableSettings {
  cell: string;
  rows: number;
  cols: number;
}

/** At most this many tables per sheet. */
export const MAX_TABLES = 1_000;

/** The cells a table covers. */
export const tableRange = ({ cell, rows, cols }: SheetTable): CellRange => {
  const [r1, c1] = parseKey(cell) as [number, number];
  return { r1, c1, r2: r1 + rows - 1, c2: c1 + cols - 1 };
};

export const tableAt = (range: CellRange, settings: TableSettings): SheetTable => ({
  ...settings,
  cell: keyOf(range.r1, range.c1),
  rows: range.r2 - range.r1 + 1,
  cols: range.c2 - range.c1 + 1,
});

/** The longest name a style may have. */
const MAX_STYLE_NAME = 255;

/** What a table ``cols`` wide says of itself. A part that is off is left out,
 *  and filters are for a table with a header to have their buttons on. */
const sanitizeSettings = (
  raw: Record<string, unknown>,
  cols: number,
  own?: OwnTableStyles
): TableSettings => {
  const out: TableSettings = {};
  const { style } = raw;
  if (typeof style === "string" && style && !isLongerThan(style, MAX_STYLE_NAME)) {
    if (!own || tableStyleOf(style, own)) out.style = style;
  }
  for (const key of TABLE_SWITCHES) if (raw[key] === true) out[key] = true;
  if (isTableName(raw.name)) out.name = raw.name;
  if (raw.filterButtons === true) out.filterButtons = true;
  const filters = out.headerRow && out.filterButtons ? sanitizeFilters(raw.filters, cols) : {};
  if (Object.keys(filters).length > 0) out.filters = filters;
  return out;
};

/** A sheet's tables inside the grid: one that overlaps another before it, by
 *  row, column, size and id, is left out. Given the workbook's ``own`` styles, a
 *  table keeps its style only where it is one of them or of ours. */
export const sanitizeTables = (raw: unknown, own?: OwnTableStyles): Record<string, SheetTable> => {
  if (!isRecord(raw)) return {};
  const found: { id: string; range: CellRange; table: SheetTable }[] = [];
  for (const [id, entry] of Object.entries(raw)) {
    if (!isId(id) || !isRecord(entry)) continue;
    const block = placedBlock(entry);
    if (!block) continue;
    const table = { ...sanitizeSettings(entry, block.cols, own), ...block };
    found.push({ id, range: tableRange(table), table });
  }
  found.sort((a, b) => byPlace(a.range, b.range) || (a.id < b.id ? -1 : 1));
  const kept = withoutOverlap(found, MAX_TABLES);
  return Object.fromEntries(kept.map(({ id, table }) => [id, table]));
};

/** Sheets with their tables' names made unlike each other's and unlike those
 *  in ``taken`` (by {@link tableNameKey}), a table without one getting one.
 *  ``renamed`` is each name that changed, by the one it had. */
export const nameTables = <T extends { tables?: Record<string, SheetTable> }>(
  sheets: readonly T[],
  taken = new Set<string>()
): { sheets: T[]; renamed: Map<string, string> } => {
  const renamed = new Map<string, string>();
  const held = new Set<string>();
  const reached = new Map<string, number>();
  const names = new Map<SheetTable, string>();
  // By place, as ids that are numbers come out of an object before any other.
  const all = sheets.flatMap((sheet) =>
    Object.values(sheet.tables ?? {}).sort((a, b) => byPlace(tableRange(a), tableRange(b)))
  );
  for (const table of all) {
    if (!table.name) continue;
    const name = freeTableName(table.name, taken, reached);
    names.set(table, name);
    // Formulas go by the first table of a name.
    if (name !== table.name && !held.has(tableNameKey(table.name))) renamed.set(table.name, name);
    held.add(tableNameKey(table.name));
  }
  let made = 0;
  for (const table of all) {
    if (table.name) continue;
    // From the last one on: a workbook can hold thousands without a name.
    const name = newTableName(taken, made + 1);
    made = Number(name.slice("Table".length));
    names.set(table, name);
  }
  return {
    sheets: sheets.map((sheet) =>
      sheet.tables
        ? {
            ...sheet,
            tables: Object.fromEntries(
              Object.entries(sheet.tables).map(([id, table]) => [
                id,
                { ...table, name: names.get(table) },
              ])
            ),
          }
        : sheet
    ),
    renamed,
  };
};

/** The tables formulas can name, on every sheet of a workbook. */
export const namedTables = (
  sheets: Iterable<{
    id: SheetId;
    name: string;
    tables?: Record<string, SheetTable>;
    cells: ReadonlyMap<string, CellValue>;
  }>
): NamedTable[] => {
  const out = new Map<string, NamedTable>();
  for (const { id, name: sheetName, tables, cells } of sheets) {
    for (const table of Object.values(tables ?? {})) {
      const { name, headerRow = false, totalRow = false } = table;
      // Two made at once by one name: formulas mean the first.
      if (!name || out.has(tableNameKey(name))) continue;
      const range = tableRange(table);
      const columns = columnNames(range, headerRow, cells);
      out.set(tableNameKey(name), {
        name,
        sheet: id,
        sheetName,
        range,
        headerRow,
        totalRow,
        columns,
      });
    }
  }
  return [...out.values()];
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
  rows: Record<string, RowFmt>,
  own: OwnTableStyles = {}
): ((row: number, col: number, block?: CellRange | null) => CellStyle | undefined) => {
  const hidden = Object.keys(rows)
    .filter((row) => rows[row].hidden)
    .map(Number);
  const isHidden = new Set(hidden);
  const drawn = Object.values(tables).flatMap((table) => {
    const spec = tableStyleOf(table.style, own);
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
