/**
 * The persisted shape of a spreadsheet file, and the parser that
 * hydrates it.
 *
 * ``File.content`` holds a JSON snapshot of the whole workbook — the
 * live state is a set of Y.Maps synced over the collaboration provider, and
 * this is what the autosave PATCH writes. {@link parseSpreadsheetContent} is
 * what says whether a workbook is valid, in the browser and on the server, which
 * runs it on every save (``sheetNormalize`` in ``lib/yjs/serverEditor.ts``) and
 * then checks what the widgets hold (``dashboard_definition.py``).
 *
 * The shape is ``{schema_version: 3, kind, sheets: [...]}`` — the whole
 * workbook, each sheet carrying its ``id``, ``name``, ``dimensions``,
 * ``cells`` and its formatting (``columns`` / ``rows`` / ``cellStyles`` /
 * ``frozen``), its ``merges``, and ``cached``: what another app last computed
 * for a formula, shown where our evaluator lacks the function. A sheet with
 * dashboard widgets over its cells carries them as ``widgets``, by id, and one
 * with tables as ``tables``, with their ``filterPanels``, and with data bars as
 * ``dataBars``; one without any of these has none. Beside the sheets,
 * ``tableStyles`` are the table styles the workbook has of its own, by name.
 *
 * Everything here is by position (``"r:c"``) with A1 formulas. The live
 * document keys rows and columns by id instead (``workbookDoc.ts``); this is
 * the form everything outside it reads.
 */

import {
  DEFAULT_COLS,
  DEFAULT_ROWS,
  MAX_COLS,
  MAX_ROWS,
  placedBlock,
  withoutOverlap,
} from "@/lib/spreadsheet/bounds";
import {
  byPlace,
  type CellRange,
  type CellValue,
  isRecord,
  isScalar,
  keyOf,
  parseKey,
} from "@/lib/spreadsheet/coords";
import { type DataBars, sanitizeDataBars } from "@/lib/spreadsheet/dataBars";
import { type FilterPanel, sanitizeFilterPanels } from "@/lib/spreadsheet/filterPanels";
import { isFormula } from "@/lib/spreadsheet/formula-refs";
import {
  DEFAULT_SHEET_ID,
  isId,
  MAX_SHEETS,
  type SheetId,
  sanitizeSheetName,
  uniqueSheetName,
} from "@/lib/spreadsheet/sheets";
import {
  type CellFmt,
  type ColumnFmt,
  type RowFmt,
  sanitizeFormatting,
} from "@/lib/spreadsheet/styles";
import { nameTables, type SheetTable, sanitizeTables } from "@/lib/spreadsheet/tables";
import { MAX_WIDGETS, type PlacedWidget } from "@/lib/widgets/definition";
import { type OwnTableStyles, sanitizeTableStyles } from "@/ui/table-style";

export const SPREADSHEET_SCHEMA_VERSION = 3;

/** One sheet's persisted content: identity, canvas size, cells and
 *  formatting. */
export interface SpreadsheetSheetContent {
  id: SheetId;
  name: string;
  /** Kept out of the tab strip; see {@link SheetMeta.hidden}. Absent
   *  rather than ``false`` when the sheet is shown. */
  hidden?: boolean;
  dimensions: { rows: number; cols: number };
  cells: Record<string, CellValue>;
  columns: Record<string, ColumnFmt>;
  rows: Record<string, RowFmt>;
  cellStyles: Record<string, CellFmt>;
  frozen: { rows: number; cols: number };
  /** Merged blocks, by their top-left cell. */
  merges?: Record<string, CellSpan>;
  /** Dashboard widgets over the cells, by id. */
  widgets?: Record<string, SheetWidget>;
  /** Its tables, by id. */
  tables?: Record<string, SheetTable>;
  /** Boxes of buttons that filter its tables, by id. */
  filterPanels?: Record<string, FilterPanel>;
  /** Bars in its cells, by id. */
  dataBars?: Record<string, DataBars>;
  /** What another app last computed for its formulas. */
  cached?: Record<string, CellValue>;
}

/** A dashboard widget drawn over ``rows`` x ``cols`` cells from ``cell``. */
export interface SheetWidget {
  cell: string;
  rows: number;
  cols: number;
  widget: Omit<PlacedWidget, "id">;
}

/** How many rows and columns a merged block covers. */
export interface CellSpan {
  rows: number;
  cols: number;
}

/** At most this many merged blocks per sheet. */
export const MAX_MERGES = 10_000;

export interface SpreadsheetContent {
  schema_version: number;
  kind: "spreadsheet";
  sheets: SpreadsheetSheetContent[];
  /** Table styles of the workbook's own. */
  tableStyles?: OwnTableStyles;
}

/** ``{[key]: entries}``, or nothing where there are none. */
export const whereAny = <K extends string, T extends object>(
  key: K,
  entries: T
): Partial<Record<K, T>> =>
  Object.keys(entries).length > 0 ? ({ [key]: entries } as Record<K, T>) : {};

/** A side of the grid as ``value`` gives it, or ``usual``, which covers the cells,
 *  where it gives none. To be edited in, a grid is no smaller than usual. */
const gridSide = (value: unknown, usual: number, max: number, saving: boolean): number => {
  const given = Number.isInteger(value) && (value as number) > 0 ? (value as number) : usual;
  return Math.min(saving ? given : Math.max(given, usual), max);
};

/** The cells that hold something, under canonical ``"r:c"`` keys, so ``"01:2"``
 *  and ``"1:2"`` can't both reach the Y.Map as separate cells. What is no cell
 *  is refused, not only dropped: it would be data lost. */
const sanitizeCells = (raw: unknown, refuse?: () => void): Record<string, CellValue> => {
  const out: Record<string, CellValue> = {};
  for (const [key, value] of Object.entries(isRecord(raw) ? raw : {})) {
    const at = parseKey(key);
    if (!at || at[0] >= MAX_ROWS || at[1] >= MAX_COLS || !isScalar(value)) refuse?.();
    else if (value !== null && value !== "") out[keyOf(at[0], at[1])] = value;
  }
  return out;
};

/** The values kept for ``cells`` that are formulas: only a formula has a value
 *  someone else computed. */
const sanitizeCached = (
  raw: unknown,
  cells: Record<string, CellValue>
): Record<string, CellValue> => {
  const out: Record<string, CellValue> = {};
  for (const [key, value] of Object.entries(isRecord(raw) ? raw : {})) {
    const at = value !== null && isScalar(value) ? parseKey(key) : null;
    const canonical = at && keyOf(at[0], at[1]);
    if (canonical && isFormula(cells[canonical])) out[canonical] = value as CellValue;
  }
  return out;
};

const blockRange = ({ cell, rows, cols }: CellSpan & { cell: string }): CellRange => {
  const [r1, c1] = parseKey(cell) as [number, number];
  return { r1, c1, r2: r1 + rows - 1, c2: c1 + cols - 1 };
};

/** Merged blocks inside the sheet that don't overlap: the first one in
 *  (row, col) order wins a contested cell. */
export const sanitizeMerges = (raw: unknown): Record<string, CellSpan> => {
  const blocks: CellRange[] = [];
  for (const [cell, span] of Object.entries(isRecord(raw) ? raw : {})) {
    const block = isRecord(span) ? placedBlock({ ...span, cell }) : null;
    if (block && block.rows * block.cols > 1) blocks.push(blockRange(block));
  }
  return separateMerges(blocks);
};

/** ``blocks`` by their top-left cell, leaving out one that overlaps a block
 *  before it in (row, col) order, at most {@link MAX_MERGES} of them. */
export const separateMerges = (blocks: CellRange[]): Record<string, CellSpan> => {
  const kept = withoutOverlap(
    blocks.sort(byPlace).map((range) => ({ range })),
    MAX_MERGES
  );
  return Object.fromEntries(
    kept.map(({ range: { r1, c1, r2, c2 } }) => [
      keyOf(r1, c1),
      { rows: r2 - r1 + 1, cols: c2 - c1 + 1 },
    ])
  );
};

/** The cells a widget covers. */
export const widgetRange = (widget: SheetWidget): CellRange => blockRange(widget);

/** At most this many of a sheet's widgets are handed on, when it is saved, for
 *  the backend to check. */
export const MAX_WIDGETS_TO_CHECK = 1_000;

/** A sheet's widgets inside the grid, with ``taken`` holding the ids the
 *  workbook's sheets before it kept: an id is kept once, and no more than
 *  ``max`` in all. Only the widget's shape is checked here: what it holds is
 *  the backend's to check (``dashboard_definition.py``). */
export const sanitizeWidgets = (
  raw: unknown,
  taken: Set<string>,
  max = MAX_WIDGETS
): Record<string, SheetWidget> => {
  const out: [string, SheetWidget][] = [];
  for (const [id, entry] of Object.entries(isRecord(raw) ? raw : {})) {
    if (taken.size >= max) break;
    if (!isId(id) || taken.has(id) || !isRecord(entry)) continue;
    const block = placedBlock(entry);
    const { widget } = entry;
    if (!block || !isRecord(widget) || typeof widget.type !== "string" || !isRecord(widget.binding))
      continue;
    taken.add(id);
    out.push([id, { ...block, widget: widget as SheetWidget["widget"] }]);
  }
  return Object.fromEntries(out);
};

const boundsOf = (cells: Record<string, CellValue>): { rows: number; cols: number } => {
  let rows = 0;
  let cols = 0;
  for (const key of Object.keys(cells)) {
    const colon = key.indexOf(":");
    rows = Math.max(rows, Number(key.slice(0, colon)) + 1);
    cols = Math.max(cols, Number(key.slice(colon + 1)) + 1);
  }
  return { rows, cols };
};

/** A sheet's maps, each refused where it is anything else. */
const SHEET_MAPS = [
  "cells",
  "dimensions",
  "columns",
  "rows",
  "cellStyles",
  "merges",
  "widgets",
  "tables",
  "cached",
] as const;

/** Read one ``sheets[i]`` entry of a payload. */
const parseSheet = (
  raw: unknown,
  refuse: (() => void) | undefined,
  own: OwnTableStyles,
  widgetIds: Set<string>
): Omit<SpreadsheetSheetContent, "id" | "name"> => {
  if (raw !== null && !isRecord(raw)) refuse?.();
  const src = isRecord(raw) ? raw : {};
  for (const key of SHEET_MAPS) if (src[key] !== undefined && !isRecord(src[key])) refuse?.();
  const cells = sanitizeCells(src.cells, refuse);
  const bounds = boundsOf(cells);
  const dims = isRecord(src.dimensions) ? src.dimensions : {};
  const tables = sanitizeTables(src.tables, own);
  const saving = refuse !== undefined;
  const dimensions = {
    rows: gridSide(dims.rows, Math.max(DEFAULT_ROWS, bounds.rows), MAX_ROWS, saving),
    cols: gridSide(dims.cols, Math.max(DEFAULT_COLS, bounds.cols), MAX_COLS, saving),
  };
  // A save counts the workbook's widgets, and tells their ids apart, once the
  // backend has found them valid.
  const widgets = saving
    ? sanitizeWidgets(src.widgets, new Set(), MAX_WIDGETS_TO_CHECK)
    : sanitizeWidgets(src.widgets, widgetIds);
  return {
    ...(src.hidden === true ? { hidden: true as const } : {}),
    dimensions,
    cells,
    ...sanitizeFormatting(src, dimensions),
    ...whereAny("merges", sanitizeMerges(src.merges)),
    ...whereAny("widgets", widgets),
    ...whereAny("tables", tables),
    ...whereAny("filterPanels", sanitizeFilterPanels(src.filterPanels, tables)),
    ...whereAny("dataBars", sanitizeDataBars(src.dataBars)),
    ...whereAny("cached", sanitizeCached(src.cached, cells)),
  };
};

/** ``id`` where it can be a sheet's and is free, else one by the sheet's place:
 *  the same for everyone who reads the same content. */
const sheetIdOf = (id: unknown, index: number, taken: Set<SheetId>): SheetId => {
  if (isId(id) && !taken.has(id)) return id;
  const base = index === 0 ? DEFAULT_SHEET_ID : `s${index + 1}`;
  let free = base;
  for (let n = 1; taken.has(free); n++) free = `${base}_${n}`;
  return free;
};

/**
 * Coerce an arbitrary ``file.content`` blob into the canonical v3
 * workbook. It never returns zero sheets, because an editor with no sheet to
 * show has nothing to render.
 *
 * What is malformed is dropped or repaired. ``refuse`` is for content about to
 * be saved: called where that would lose what a person wrote, or the content is
 * of another version or shape, it throws, and the save is refused. The browser
 * gives none, so it shows what it can and never throws.
 *
 * Sheet ids and names are made unique here rather than trusted: a duplicate
 * name would make ``=Sheet2!A1`` ambiguous, and a duplicate id would make
 * two tabs share one Yjs container.
 */
export const parseSpreadsheetContent = (raw: unknown, refuse?: () => void): SpreadsheetContent => {
  const src = isRecord(raw) ? raw : {};
  if (src.schema_version !== undefined && src.schema_version !== SPREADSHEET_SCHEMA_VERSION)
    refuse?.();
  // A workbook is its sheets: cells or formatting at the top would be lost.
  const holdsMore = Object.keys(src).some((key) => key !== "schema_version" && key !== "kind");
  if (!Array.isArray(src.sheets) && holdsMore) refuse?.();
  const rawSheets = Array.isArray(src.sheets) ? src.sheets.slice(0, MAX_SHEETS) : [];
  // A workbook with no sheets opens on one empty one.
  const entries = rawSheets.length > 0 ? rawSheets : [{}];

  const tableStyles = sanitizeTableStyles(src.tableStyles);
  const ids = new Set<SheetId>();
  const names: string[] = [];
  const widgetIds = new Set<string>();
  const sheets = entries.map((entry, index): SpreadsheetSheetContent => {
    const sheet = parseSheet(entry, refuse, tableStyles, widgetIds);
    const given = isRecord(entry) ? entry : {};
    const id = sheetIdOf(given.id, index, ids);
    ids.add(id);
    const name = uniqueSheetName(
      sanitizeSheetName(typeof given.name === "string" ? given.name : "") || `Sheet${index + 1}`,
      names
    );
    names.push(name);
    return { id, name, ...sheet };
  });

  // A workbook whose every sheet is hidden has nothing to render, so the
  // first one is shown regardless of what the payload said.
  if (sheets.every((sheet) => sheet.hidden)) {
    delete sheets[0].hidden;
  }

  return {
    schema_version: SPREADSHEET_SCHEMA_VERSION,
    kind: "spreadsheet",
    ...whereAny("tableStyles", tableStyles),
    sheets: nameTables(sheets).sheets,
  };
};
