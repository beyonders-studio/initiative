/**
 * The Yjs layout of a multi-sheet spreadsheet, and everything that reads or
 * writes it: the editor in the browser and the server's renderer alike.
 *
 * Everything hangs off a single top-level ``Y.Map`` named ``"sheets"``,
 * keyed by sheet id. Each value is a container ``Y.Map``:
 *
 * ```
 * sheets
 *   └── <sheetId>            Y.Map
 *         ├── meta           Y.Map  name, order, rows, cols, frozenRows, frozenCols, hidden
 *         ├── rowOrder       Y.Map  rowId -> LineEntry   (only lines added, moved or deleted)
 *         ├── colOrder       Y.Map  colId -> LineEntry
 *         ├── cells          Y.Map  "rowId:colId" -> scalar (formulas by id)
 *         ├── columns        Y.Map  colId -> ColumnFmt
 *         ├── rows           Y.Map  rowId -> RowFmt
 *         ├── cellStyles     Y.Map  "rowId:colId" -> CellFmt
 *         ├── merges         Y.Map  "rowId:colId" -> "rowId:colId" (top-left -> bottom-right)
 *         ├── cached         Y.Map  "rowId:colId" -> scalar
 *         ├── widget:<id>    Y.Map  at -> {from, to} (corners as "rowId:colId"), widget
 *         ├── table:<id>     Y.Map  at -> {from, to}, name, style, each part that is
 *         │                         on, and filter:<colId> -> ColumnFilter
 *         ├── panel:<id>     Y.Map  at -> {from, to}, table, column (a colId), title
 *         └── bars:<id>      Y.Map  at -> {from, to}, color, gradient, min, max
 * workbook
 *   └── style:<name>         the parts of a table style of the workbook's own
 * ```
 *
 * A widget, a table, a filter panel or a block of data bars is an entry of its sheet's container rather than of a
 * map of them: a sheet made before them has no such map, and two people
 * placing a first one at once would each make one, of which Yjs keeps
 * only one. Its corners and its settings are entries of their own, so a move
 * and a settings change made at once both stay.
 *
 * Rows and columns are ids (``axis.ts``), so an edit writes only its own
 * entries: an insert adds one id, a sort rewrites order keys, and a
 * collaborator's typing never lands in the wrong row. Formulas store their
 * references by id too (``formula-refs.ts``), so no structural change
 * rewrites one. ``frozenRows``/``frozenCols`` name the last frozen line, so a
 * line inserted inside the band grows it. A merged block and whatever is placed
 * over the cells are kept by the lines at their corners, so each moves and stretches with its
 * cells.
 *
 * Everything outside the live document — saved content, the API, exports —
 * is by position with A1 formulas. {@link readSheetView} and
 * {@link renderContent} turn the document into that; {@link writeWorkbook}
 * writes it back, keeping the ids the document already has.
 *
 * One top-level type means undo/redo needs a single scope entry: a
 * ``Y.UndoManager`` tracks any nested type whose parent chain reaches a
 * scoped one, so sheets added later are covered without re-registering. The
 * layout's version sits in a map of its own, outside undo's reach.
 */

import * as Y from "yjs";

import { MAX_WIDGETS, newPlacedWidgetId } from "@/lib/widgets/definition";
import { type OwnTableStyles, sanitizeTableStyles } from "@/ui/table-style";

import { Axis, type LineAxis, newLineId, reorderEntries } from "./axis";
import { DEFAULT_COLS, DEFAULT_ROWS, MAX_COLS, MAX_ROWS } from "./bounds";
import {
  type CellSpan,
  MAX_WIDGETS_TO_CHECK,
  type SheetWidget,
  SPREADSHEET_SCHEMA_VERSION,
  type SpreadsheetContent,
  type SpreadsheetSheetContent,
  sanitizeWidgets,
  separateMerges,
  whereAny,
  widgetRange,
} from "./content";
import {
  type CellRange,
  type CellValue,
  isScalar,
  keyOf,
  parseKey,
  rangeContains,
  rangesOverlap,
} from "./coords";
import { type DataBars, dataBarsRange, sanitizeDataBars } from "./dataBars";
import { type FilterPanel, filterPanelRange, sanitizeFilterPanels } from "./filterPanels";
import type { ColumnFilter } from "./filters";
import {
  type FormulaSheets,
  isFormula,
  moveStoredReferences,
  showFormula,
  storeFormula,
} from "./formula-refs";
import { SPREADSHEET_SEED_ORIGINS } from "./origins";
import { type SheetId, type SheetMeta, sheetNameKey, uniqueSheetName } from "./sheets";
import {
  type CellFmt,
  type ColumnFmt,
  MAX_FROZEN,
  type RowFmt,
  type SpreadsheetFormatting,
  sanitizeCellFmt,
  sanitizeColumnFmt,
  sanitizeRowFmt,
} from "./styles";
import {
  columnNames,
  type FormulaPlace,
  freeTableName,
  type NamedTable,
  newTableName,
  renameInFormula,
  type TableRename,
  tableNameKey,
  withoutTable,
} from "./table-refs";
import {
  namedTables,
  type SheetTable,
  sanitizeTables,
  type TableSettings,
  tableRange,
} from "./tables";

export const Y_SHEETS_KEY = "sheets";
/** Where the layout's version is kept. */
const Y_WORKBOOK_KEY = "workbook";
const FORMAT_KEY = "format";
/** Rows and columns by id. A document without it is the positional layout
 *  that came before, whose formulas are A1 text. */
const FORMAT = 2;

/** Keys of a sheet container. */
export const SHEET_META = "meta";
export const SHEET_CELLS = "cells";
export const SHEET_COLUMNS = "columns";
export const SHEET_ROWS = "rows";
export const SHEET_CELLSTYLES = "cellStyles";
const SHEET_ROW_ORDER = "rowOrder";
const SHEET_COL_ORDER = "colOrder";
const SHEET_MERGES = "merges";
const SHEET_CACHED = "cached";
const WIDGET_KEY = "widget:";
const TABLE_KEY = "table:";
const PANEL_KEY = "panel:";
const BARS_KEY = "bars:";
/** What is placed over a sheet's cells, by the key of each kind. */
const PLACED_KINDS = [WIDGET_KEY, TABLE_KEY, PANEL_KEY, BARS_KEY] as const;
type PlacedKind = (typeof PLACED_KINDS)[number];
/** A table's entry keeps a column's filter by the column's id. */
const FILTER = "filter:";
/** The workbook's map keeps a table style of its own by name. */
const STYLE = "style:";
/** Where a placed entry keeps its corners. */
const PLACED_AT = "at";
const WIDGET_SETTINGS = "widget";

/** Keys inside a sheet's ``meta`` map. */
export const META_NAME = "name";
const META_ORDER = "order";
const META_ROWS = "rows";
const META_COLS = "cols";
const META_FROZEN_ROWS = "frozenRows";
const META_FROZEN_COLS = "frozenCols";
const META_HIDDEN = "hidden";

/** The maps every sheet container carries, in creation order. */
const SHEET_PARTS = [
  SHEET_META,
  SHEET_ROW_ORDER,
  SHEET_COL_ORDER,
  SHEET_CELLS,
  SHEET_COLUMNS,
  SHEET_ROWS,
  SHEET_CELLSTYLES,
  SHEET_MERGES,
  SHEET_CACHED,
] as const;

export type SheetContainer = Y.Map<unknown>;

export const sheetsRoot = (doc: Y.Doc): Y.Map<unknown> => doc.getMap(Y_SHEETS_KEY);

export const sheetContainer = (doc: Y.Doc | null, id: SheetId | null): SheetContainer | null => {
  if (!doc || !id) return null;
  const container = sheetsRoot(doc).get(id);
  return container instanceof Y.Map ? (container as SheetContainer) : null;
};

/** One of a container's maps, or ``null`` when the sheet (or the doc) isn't
 *  there — the caller renders nothing rather than creating structure as a
 *  side effect of reading. */
export const sheetPart = (container: SheetContainer | null, key: string): Y.Map<unknown> | null => {
  if (!container) return null;
  const part = container.get(key);
  return part instanceof Y.Map ? (part as Y.Map<unknown>) : null;
};

/** Whether a key of a sheet container is one of its widgets. */
export const isWidgetKey = (key: string): boolean => key.startsWith(WIDGET_KEY);

/** Whether a key of a sheet container is something placed over its cells. */
export const isPlacedKey = (key: string): boolean =>
  PLACED_KINDS.some((kind) => key.startsWith(kind));

/** What a sheet has placed of one kind, each its entry by id. */
const placedEntries = (
  container: SheetContainer | null,
  kind: PlacedKind
): Map<string, Y.Map<unknown>> => {
  const entries = new Map<string, Y.Map<unknown>>();
  container?.forEach((value, key) => {
    if (key.startsWith(kind) && value instanceof Y.Map) {
      entries.set(key.slice(kind.length), value as Y.Map<unknown>);
    }
  });
  return entries;
};

/** Where a placed entry says it sits. */
const placedCorners = (entry: Y.Map<unknown>): { from?: unknown; to?: unknown } =>
  (entry.get(PLACED_AT) ?? {}) as { from?: unknown; to?: unknown };

/**
 * Create (or complete) the container for one sheet. Must run inside a
 * ``doc.transact``. Idempotent: an existing container keeps its data and
 * only gains any map it was missing, so two peers racing to add the same
 * sheet id converge instead of clobbering each other.
 */
export const ensureSheetContainer = (doc: Y.Doc, id: SheetId): SheetContainer => {
  const root = sheetsRoot(doc);
  let container = root.get(id);
  if (!(container instanceof Y.Map)) {
    container = new Y.Map();
    root.set(id, container);
  }
  const typed = container as SheetContainer;
  for (const part of SHEET_PARTS) {
    if (!(typed.get(part) instanceof Y.Map)) typed.set(part, new Y.Map());
  }
  return typed;
};

const isCurrent = (doc: Y.Doc): boolean => doc.getMap(Y_WORKBOOK_KEY).get(FORMAT_KEY) === FORMAT;

const LINE_ID_RE = /^[A-Za-z0-9]{1,16}$/;

const splitKey = (key: string): [string, string] | null => {
  const colon = key.indexOf(":");
  const row = key.slice(0, colon);
  const col = key.slice(colon + 1);
  return colon > 0 && LINE_ID_RE.test(row) && LINE_ID_RE.test(col) ? [row, col] : null;
};

const readNumber = (map: Y.Map<unknown> | null, key: string, fallback: number, max: number) => {
  const value = map?.get(key);
  return typeof value === "number" && Number.isInteger(value) && value > 0
    ? Math.min(value, max)
    : fallback;
};

/** The workbook's sheets in tab order. Ties on ``order`` (concurrent adds)
 *  break by id so every peer lists them the same way, and so does a name two
 *  people chose at once: the later sheet reads as a free variant of it. */
export const readSheetOrder = (doc: Y.Doc | null): SheetMeta[] => {
  if (!doc) return [];
  const out: (SheetMeta & { order: number })[] = [];
  sheetsRoot(doc).forEach((value, id) => {
    if (!(value instanceof Y.Map)) return;
    const meta = sheetPart(value as SheetContainer, SHEET_META);
    const name = meta?.get(META_NAME);
    const order = meta?.get(META_ORDER);
    out.push({
      id,
      name: typeof name === "string" && name ? name : id,
      hidden: meta?.get(META_HIDDEN) === true,
      order: typeof order === "number" && Number.isFinite(order) ? order : Number.MAX_SAFE_INTEGER,
    });
  });
  out.sort((a, b) => a.order - b.order || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
  const taken: string[] = [];
  // ``hidden`` is absent rather than false when a sheet is shown, so a
  // sheet's identity stays the two fields it has always been.
  return out.map(({ id, name, hidden }) => {
    const unique = uniqueSheetName(name, taken);
    taken.push(unique);
    return hidden ? { id, name: unique, hidden } : { id, name: unique };
  });
};

const axesOf = (container: SheetContainer | null): { rows: Axis; cols: Axis } => ({
  rows: new Axis(sheetPart(container, SHEET_ROW_ORDER)?.entries() ?? []),
  cols: new Axis(sheetPart(container, SHEET_COL_ORDER)?.entries() ?? []),
});

/** How the formulas of a workbook find their sheets, for each sheet a
 *  formula can live on. Axes are read once, when first asked for. */
export const workbookFormulas = (
  doc: Y.Doc,
  order: SheetMeta[] = readSheetOrder(doc)
): ((own: SheetId) => FormulaSheets) => {
  const byName = new Map(order.map((s) => [sheetNameKey(s.name), s.id]));
  const byId = new Map(order.map((s) => [s.id, s.name]));
  const axes = new Map<SheetId, { rows: Axis; cols: Axis }>();
  const sheet = (id: SheetId) => {
    const name = byId.get(id);
    if (name === undefined) return undefined;
    let found = axes.get(id);
    if (!found) {
      found = axesOf(sheetContainer(doc, id));
      axes.set(id, found);
    }
    return { name, ...found };
  };
  return (own) => ({ own, idOf: (name) => byName.get(sheetNameKey(name)), sheet });
};

/** One sheet as everything but the document reads it: by position, formulas
 *  in A1. */
export interface SheetView {
  rowAxis: Axis;
  colAxis: Axis;
  cells: Map<string, CellValue>;
  cached: Map<string, CellValue>;
  formatting: SpreadsheetFormatting;
  merges: Record<string, CellSpan>;
  /** Widgets over the cells, by id. */
  widgets: Record<string, SheetWidget>;
  /** Tables, by id. */
  tables: Record<string, SheetTable>;
  /** Filter panels, by id. */
  filterPanels: Record<string, FilterPanel>;
  /** Data bars, by id. */
  dataBars: Record<string, DataBars>;
  dimensions: { rows: number; cols: number };
  /** How far the cells reach: one past the furthest row and column holding
   *  a value. */
  extent: { rows: number; cols: number };
}

/** One past the furthest row and column of ``cells``. */
export const extentOf = (
  cells: Iterable<string>,
  from = { rows: 0, cols: 0 }
): { rows: number; cols: number } => {
  let { rows, cols } = from;
  for (const key of cells) {
    const [r, c] = parseKey(key) as [number, number];
    rows = Math.max(rows, r + 1);
    cols = Math.max(cols, c + 1);
  }
  return { rows, cols };
};

/** Where the cell ``key`` (``rowId:colId``) is, as ``"r:c"``; ``null`` once
 *  its row or column is gone, or past the ceiling. */
const placeOf = (rows: Axis, cols: Axis, key: string): string | null => {
  const ids = splitKey(key);
  if (!ids) return null;
  const r = rows.positionOf(ids[0]);
  const c = cols.positionOf(ids[1]);
  return r === null || c === null || r >= MAX_ROWS || c >= MAX_COLS ? null : `${r}:${c}`;
};

/** How many lines a frozen band covers: up to the line it names (a count, in
 *  the layout before ids). Never more than {@link MAX_FROZEN}, whatever a
 *  client wrote. */
const frozenCount = (value: unknown, axis: Axis): number => {
  if (typeof value === "number") {
    return Number.isInteger(value) ? Math.max(0, Math.min(value, MAX_FROZEN)) : 0;
  }
  if (typeof value !== "string") return 0;
  const pos = axis.positionOf(value);
  const count = pos !== null ? pos + 1 : (axis.slotOf(value) ?? 0);
  return Math.min(count, MAX_FROZEN);
};

/** What a view shows for one stored value. */
const shownValue = (value: CellValue, current: boolean, formulas: FormulaSheets): CellValue =>
  current && isFormula(value) ? showFormula(value, formulas) : value;

/** One sheet's cells by position. */
export const readSheetCells = (
  doc: Y.Doc,
  id: SheetId,
  formulas: FormulaSheets
): Map<string, CellValue> => {
  const container = sheetContainer(doc, id);
  const { rows, cols } = axesOf(container);
  const current = isCurrent(doc);
  const out = new Map<string, CellValue>();
  sheetPart(container, SHEET_CELLS)?.forEach((value, key) => {
    if (!isScalar(value) || value === null || value === "") return;
    const at = placeOf(rows, cols, key);
    if (at) out.set(at, shownValue(value, current, formulas));
  });
  return out;
};

/** Where the cell ``key`` (``rowId:colId``) of sheet ``id`` is now, and what
 *  a view shows for it: for patching a view after one cell changed. ``null``
 *  where it isn't drawn. */
export const readCellAt = (
  doc: Y.Doc,
  id: SheetId,
  key: string,
  view: SheetView,
  formulas: FormulaSheets
): { at: string; value: CellValue } | null => {
  const at = placeOf(view.rowAxis, view.colAxis, key);
  if (!at) return null;
  const value = sheetPart(sheetContainer(doc, id), SHEET_CELLS)?.get(key);
  return {
    at,
    value: isScalar(value) && value !== "" ? shownValue(value, isCurrent(doc), formulas) : null,
  };
};

/** Where the merged block stored as ``key`` → ``value`` lies now. A block
 *  whose end lines were deleted shrinks to what is left of it, like a range;
 *  ``null`` once nothing is. */
const blockOf = (rows: Axis, cols: Axis, key: string, value: unknown): CellRange | null => {
  const start = splitKey(key);
  const end = typeof value === "string" ? splitKey(value) : null;
  const r = start && end ? rows.span(start[0], end[0]) : null;
  const c = start && end ? cols.span(start[1], end[1]) : null;
  return r && c ? { r1: r[0], r2: r[1], c1: c[0], c2: c[1] } : null;
};

/** Merged blocks by position. One left covering a single cell, or
 *  overlapping one before it (two people merging at once), isn't merged. */
const readMerges = (
  container: SheetContainer | null,
  rows: Axis,
  cols: Axis
): Record<string, CellSpan> => {
  const blocks: CellRange[] = [];
  sheetPart(container, SHEET_MERGES)?.forEach((value, key) => {
    const b = blockOf(rows, cols, key, value);
    if (!b || (b.r1 === b.r2 && b.c1 === b.c2) || b.r2 >= MAX_ROWS || b.c2 >= MAX_COLS) return;
    blocks.push(b);
  });
  return separateMerges(blocks);
};

/** What is placed of one kind, by position. Each shrinks with its cells as a
 *  merged block does, and is gone once none of them is left. */
const readPlaced = (
  container: SheetContainer | null,
  kind: PlacedKind,
  rows: Axis,
  cols: Axis
): Record<string, Record<string, unknown>> => {
  const placed: [string, Record<string, unknown>][] = [];
  placedEntries(container, kind).forEach((entry, id) => {
    const { from, to } = placedCorners(entry);
    const b = typeof from === "string" ? blockOf(rows, cols, from, to) : null;
    if (!b) return;
    const size = { rows: b.r2 - b.r1 + 1, cols: b.c2 - b.c1 + 1 };
    const held = Object.fromEntries(entry.entries());
    placed.push([id, { ...held, cell: `${b.r1}:${b.c1}`, ...size }]);
  });
  return Object.fromEntries(placed);
};

const readWidgets = (container: SheetContainer | null, rows: Axis, cols: Axis, max?: number) =>
  sanitizeWidgets(readPlaced(container, WIDGET_KEY, rows, cols), new Set(), max);

/** A sheet's tables, each filter at the place its column has in its table now. */
const readTables = (
  container: SheetContainer | null,
  rows: Axis,
  cols: Axis
): Record<string, SheetTable> =>
  sanitizeTables(
    Object.fromEntries(
      Object.entries(readPlaced(container, TABLE_KEY, rows, cols)).map(([id, entry]) => {
        const first = Number(String(entry.cell).split(":")[1]);
        const filters = Object.entries(entry).flatMap(([key, filter]) => {
          const col = key.startsWith(FILTER) ? cols.positionOf(key.slice(FILTER.length)) : null;
          return col === null || col < first ? [] : [[col - first, filter]];
        });
        return [id, { ...entry, filters: Object.fromEntries(filters) }];
      })
    )
  );

/** A sheet's filter panels, each column by its place in the panel's table. */
const readPanels = (
  container: SheetContainer | null,
  rows: Axis,
  cols: Axis,
  tables: Record<string, SheetTable>
): Record<string, FilterPanel> => {
  const placed = readPlaced(container, PANEL_KEY, rows, cols);
  for (const entry of Object.values(placed)) {
    const table = Object.hasOwn(tables, String(entry.table)) ? tables[String(entry.table)] : null;
    const col = typeof entry.column === "string" ? cols.positionOf(entry.column) : null;
    entry.column = table && col !== null ? col - tableRange(table).c1 : null;
  }
  return sanitizeFilterPanels(placed, tables);
};

/** The table styles a workbook has of its own. */
export const readTableStyles = (doc: Y.Doc | null): OwnTableStyles =>
  sanitizeTableStyles(
    Object.fromEntries(
      [...(doc?.getMap(Y_WORKBOOK_KEY).entries() ?? [])].flatMap(([key, parts]) =>
        key.startsWith(STYLE) ? [[key.slice(STYLE.length), parts]] : []
      )
    )
  );

/** Read one sheet as a {@link SheetView}. Every value is bounded as it is
 *  read: the document is written by browsers directly, so nothing in it is
 *  trusted to have passed the normalizer. */
export const readSheetView = (doc: Y.Doc, id: SheetId, formulas: FormulaSheets): SheetView => {
  const container = sheetContainer(doc, id);
  const meta = sheetPart(container, SHEET_META);
  const { rows, cols } = axesOf(container);

  const byLine = <T>(
    key: string,
    axis: Axis,
    max: number,
    sanitize: (v: unknown) => T | undefined
  ) => {
    const out: Record<string, T> = {};
    sheetPart(container, key)?.forEach((value, lineId) => {
      const pos = axis.positionOf(lineId);
      const fmt = sanitize(value);
      if (pos !== null && pos < max && fmt) out[String(pos)] = fmt;
    });
    return out;
  };
  const cellStyles: Record<string, CellFmt> = {};
  sheetPart(container, SHEET_CELLSTYLES)?.forEach((value, key) => {
    const at = placeOf(rows, cols, key);
    const fmt = sanitizeCellFmt(value);
    if (at && fmt) cellStyles[at] = fmt;
  });
  const cached = new Map<string, CellValue>();
  sheetPart(container, SHEET_CACHED)?.forEach((value, key) => {
    const at = isScalar(value) ? placeOf(rows, cols, key) : null;
    if (at) cached.set(at, value as CellValue);
  });

  const cells = readSheetCells(doc, id, formulas);
  const tables = readTables(container, rows, cols);
  return {
    rowAxis: rows,
    colAxis: cols,
    cells,
    extent: extentOf(cells.keys()),
    cached,
    formatting: {
      columns: byLine<ColumnFmt>(SHEET_COLUMNS, cols, MAX_COLS, sanitizeColumnFmt),
      rows: byLine<RowFmt>(SHEET_ROWS, rows, MAX_ROWS, sanitizeRowFmt),
      cellStyles,
      frozen: {
        rows: frozenCount(meta?.get(META_FROZEN_ROWS), rows),
        cols: frozenCount(meta?.get(META_FROZEN_COLS), cols),
      },
    },
    merges: readMerges(container, rows, cols),
    widgets: readWidgets(container, rows, cols),
    tables,
    filterPanels: readPanels(container, rows, cols, tables),
    dataBars: sanitizeDataBars(readPlaced(container, BARS_KEY, rows, cols)),
    dimensions: {
      rows: readNumber(meta, META_ROWS, DEFAULT_ROWS, MAX_ROWS),
      cols: readNumber(meta, META_COLS, DEFAULT_COLS, MAX_COLS),
    },
  };
};

/** The whole workbook as saved content: by position, formulas in A1. */
export const renderContent = (doc: Y.Doc): SpreadsheetContent => {
  const order = readSheetOrder(doc);
  const formulas = workbookFormulas(doc, order);
  return {
    schema_version: SPREADSHEET_SCHEMA_VERSION,
    kind: "spreadsheet",
    ...whereAny("tableStyles", readTableStyles(doc)),
    sheets: order.map((meta): SpreadsheetSheetContent => {
      const view = readSheetView(doc, meta.id, formulas(meta.id));
      // The canvas covers whatever is in it.
      const { rows, cols } = extentOf(view.cells.keys(), view.dimensions);
      // As many as a save hands on, past the ones the grid shows.
      const widgets = readWidgets(
        sheetContainer(doc, meta.id),
        view.rowAxis,
        view.colAxis,
        MAX_WIDGETS_TO_CHECK
      );
      return {
        id: meta.id,
        name: meta.name,
        ...(meta.hidden ? { hidden: true as const } : {}),
        dimensions: { rows, cols },
        cells: Object.fromEntries(view.cells),
        columns: view.formatting.columns,
        rows: view.formatting.rows,
        cellStyles: view.formatting.cellStyles,
        frozen: view.formatting.frozen,
        ...whereAny("merges", view.merges),
        ...whereAny("widgets", widgets),
        ...whereAny("tables", view.tables),
        ...whereAny("filterPanels", view.filterPanels),
        ...whereAny("dataBars", view.dataBars),
        ...whereAny(
          "cached",
          Object.fromEntries([...view.cached].filter(([key]) => isFormula(view.cells.get(key))))
        ),
      };
    }),
  };
};

/** Make ``target`` hold ``wanted``, writing only the entries that differ. */
const sync = (
  target: Y.Map<unknown>,
  wanted: Map<string, unknown>,
  keep: (key: string) => boolean = () => false
): void => {
  for (const key of Array.from(target.keys())) {
    if (!wanted.has(key) && !keep(key)) target.delete(key);
  }
  for (const [key, value] of wanted) {
    const held = target.get(key);
    const same =
      typeof value === "object" && value !== null
        ? JSON.stringify(held) === JSON.stringify(value)
        : held === value;
    if (!same) target.set(key, value);
  }
};

/**
 * Write saved content into the document, keeping the ids it already has: a
 * position becomes whichever line is there now, and only entries that differ
 * are written. Sheets the document has and the content doesn't are deleted
 * when ``replace`` is set (the content is the whole workbook); otherwise the
 * content's sheets are added beside them, from tab ``firstOrder`` on.
 *
 * A formula naming a sheet resolves against the content's own sheets first,
 * then the document's, so sheets imported together keep pointing at each
 * other whatever names they had to take. Leaves the document in the current
 * layout. Runs under ``origin`` (seeding, by default, which undo never
 * reaches).
 */
export const writeWorkbook = (
  doc: Y.Doc,
  sheets: readonly SpreadsheetSheetContent[],
  {
    replace,
    firstOrder = 0,
    names = new Map(sheets.map((s) => [sheetNameKey(s.name), s.id])),
    tableStyles,
    origin = SPREADSHEET_SEED_ORIGINS.BOOTSTRAP,
  }: {
    replace: boolean;
    firstOrder?: number;
    /** What a sheet name in the content's formulas means, when the sheets
     *  were renamed on their way in. */
    names?: Map<string, SheetId>;
    /** Table styles the workbook gains. */
    tableStyles?: OwnTableStyles;
    origin?: string;
  }
): void => {
  doc.transact(() => {
    const root = sheetsRoot(doc);
    if (replace) {
      const wanted = new Set(sheets.map((s) => s.id));
      for (const id of Array.from(root.keys())) if (!wanted.has(id)) root.delete(id);
    }
    sheets.forEach((sheet, index) => {
      ensureSheetContainer(doc, sheet.id);
      // Names and order first: the formulas below resolve sheets by them.
      writeSheetMeta(doc, sheet.id, { name: sheet.name, order: firstOrder + index });
    });
    const fromDoc = workbookFormulas(doc);
    sheets.forEach((sheet) => {
      const container = sheetContainer(doc, sheet.id) as SheetContainer;
      const { rows, cols } = axesOf(container);
      const own = fromDoc(sheet.id);
      const formulas: FormulaSheets = {
        ...own,
        idOf: (name) => names.get(sheetNameKey(name)) ?? own.idOf(name),
      };
      const cellKey = (key: string) => cellKeyOf(rows, cols, key) as string;
      const byCell = (entries: Record<string, unknown>, map = (v: unknown) => v) =>
        new Map(Object.entries(entries).map(([key, value]) => [cellKey(key), map(value)]));
      const byLine = (entries: Record<string, unknown>, axis: Axis) =>
        new Map(Object.entries(entries).map(([pos, value]) => [axis.idAt(Number(pos)), value]));

      const meta = sheetPart(container, SHEET_META) as Y.Map<unknown>;
      const wantedMeta = new Map<string, unknown>([
        [META_NAME, meta.get(META_NAME)],
        [META_ORDER, meta.get(META_ORDER)],
        [META_ROWS, sheet.dimensions.rows],
        [META_COLS, sheet.dimensions.cols],
      ]);
      for (const [key, count, axis] of [
        [META_FROZEN_ROWS, sheet.frozen.rows, rows],
        [META_FROZEN_COLS, sheet.frozen.cols, cols],
      ] as const) {
        if (count > 0) wantedMeta.set(key, axis.idAt(Math.min(count, MAX_FROZEN) - 1));
      }
      // Absent rather than false for a shown sheet, matching how it is read.
      if (sheet.hidden) wantedMeta.set(META_HIDDEN, true);
      sync(meta, wantedMeta);

      const part = (key: string) => sheetPart(container, key) as Y.Map<unknown>;
      // A cell inserts pushed past the last row or column (two people
      // inserting at once can) is one no content names; it is kept, to come
      // back when a line before it goes.
      const pastCeiling = (key: string) => {
        const ids = splitKey(key);
        const r = ids && rows.positionOf(ids[0]);
        const c = ids && cols.positionOf(ids[1]);
        return r != null && c != null && (r >= MAX_ROWS || c >= MAX_COLS);
      };
      sync(
        part(SHEET_CELLS),
        byCell(sheet.cells, (v) =>
          isFormula(v as CellValue) ? storeFormula(v as string, formulas) : v
        ),
        pastCeiling
      );
      sync(part(SHEET_COLUMNS), byLine(sheet.columns, cols));
      sync(part(SHEET_ROWS), byLine(sheet.rows, rows));
      sync(part(SHEET_CELLSTYLES), byCell(sheet.cellStyles), pastCeiling);
      sync(
        part(SHEET_MERGES),
        new Map(
          Object.entries(sheet.merges ?? {}).map(([key, span]) => {
            const [r, c] = parseKey(key) as [number, number];
            return [
              cellKey(key),
              cellKeyOf(rows, cols, `${r + span.rows - 1}:${c + span.cols - 1}`),
            ];
          })
        )
      );
      const syncPlaced = <T>(
        kind: PlacedKind,
        placed: Record<string, T>,
        rangeOf: (item: T) => CellRange,
        settingsOf: (item: T) => Record<string, unknown>
      ) => {
        const held = placedEntries(container, kind);
        for (const id of held.keys()) if (!Object.hasOwn(placed, id)) container.delete(kind + id);
        for (const [id, item] of Object.entries(placed)) {
          sync(
            held.get(id) ?? container.set(kind + id, new Y.Map()),
            new Map<string, unknown>([
              [PLACED_AT, cornersOf(rows, cols, rangeOf(item))],
              ...Object.entries(settingsOf(item)),
            ])
          );
        }
      };
      syncPlaced(WIDGET_KEY, sheet.widgets ?? {}, widgetRange, ({ widget }) => ({
        [WIDGET_SETTINGS]: widget,
      }));
      const tables = sheet.tables ?? {};
      const columnAt = (table: SheetTable, at: number) => cols.idAt(tableRange(table).c1 + at);
      syncPlaced(TABLE_KEY, tables, tableRange, (table) => {
        const { cell: _, rows: _rows, cols: _cols, filters, ...settings } = table;
        return {
          ...settings,
          ...Object.fromEntries(
            Object.entries(filters ?? {}).map(([at, filter]) => [
              FILTER + columnAt(table, Number(at)),
              filter,
            ])
          ),
        };
      });
      syncPlaced(PANEL_KEY, sheet.filterPanels ?? {}, filterPanelRange, (panel) => ({
        table: panel.table,
        column: columnAt(tables[panel.table], panel.column),
        ...(panel.title ? { title: panel.title } : {}),
      }));
      syncPlaced(
        BARS_KEY,
        sheet.dataBars ?? {},
        dataBarsRange,
        ({ cell: _, rows: _rows, cols: _cols, ...look }) => look
      );
      sync(part(SHEET_CACHED), byCell(sheet.cached ?? {}));
    });
    const workbook = doc.getMap(Y_WORKBOOK_KEY);
    if (replace && tableStyles) {
      for (const name of Object.keys(readTableStyles(doc)))
        if (!Object.hasOwn(tableStyles, name)) workbook.delete(STYLE + name);
    }
    for (const [name, parts] of Object.entries(tableStyles ?? {}))
      workbook.set(STYLE + name, parts);
    if (!isCurrent(doc)) workbook.set(FORMAT_KEY, FORMAT);
  }, origin);
};

/**
 * Make sure ``doc`` holds a workbook in the current layout: seeded from
 * ``content`` when it has none, converted when it holds the layout from
 * before ids. Safe to call on every render: it returns immediately once the
 * doc is current.
 *
 * Two clients opening the same doc at once both run this, which is why the
 * first sheet's id is fixed and the conversion deterministic: the two write
 * the same values to the same keys, so Yjs converges on one workbook
 * instead of two.
 */
export const ensureWorkbook = (doc: Y.Doc | null, content: SpreadsheetContent): void => {
  if (!doc || isCurrent(doc)) return;
  const held = sheetsRoot(doc).size > 0;
  const { sheets, tableStyles } = held ? renderContent(doc) : content;
  writeWorkbook(doc, sheets, { replace: held, tableStyles });
};

// ---------------------------------------------------------------------------
// Writes, by position. Each runs in one transaction under ``origin``.
// ---------------------------------------------------------------------------

const cellKeyOf = (rows: Axis, cols: Axis, at: string): string | null => {
  const p = parseKey(at);
  return p ? `${rows.idAt(p[0])}:${cols.idAt(p[1])}` : null;
};

/** A block's corners as what is placed over it keeps them. */
const cornersOf = (rows: Axis, cols: Axis, { r1, c1, r2, c2 }: CellRange) => ({
  from: `${rows.idAt(r1)}:${cols.idAt(c1)}`,
  to: `${rows.idAt(r2)}:${cols.idAt(c2)}`,
});

/** Every stored formula that may say a table's name put through ``change``,
 *  which is told where it is. Must run inside a ``doc.transact``. */
const rewriteFormulas = (
  doc: Y.Doc,
  table: string,
  change: (stored: string, at: FormulaPlace) => string
): void => {
  const name = tableNameKey(table);
  sheetsRoot(doc).forEach((container, sheet) => {
    const { rows, cols } = axesOf(container as SheetContainer);
    const cells = sheetPart(container as SheetContainer, SHEET_CELLS);
    cells?.forEach((value, key) => {
      if (typeof value !== "string" || !isFormula(value)) return;
      if (!value.includes("[") && !value.toLowerCase().includes(name)) return;
      const [row, col] = parseKey(placeOf(rows, cols, key) ?? "") ?? [-1, -1];
      const next = change(value, { sheet, row, col });
      if (next !== value) cells.set(key, next);
    });
  });
};

/** Give a table of sheet ``id`` another name, or its columns theirs, in every
 *  formula that says them. Must run inside a ``doc.transact``. */
const renameEverywhere = (
  doc: Y.Doc,
  id: SheetId,
  table: SheetTable,
  next: Omit<TableRename, "table">
): void => {
  const { name } = table;
  if (!name) return;
  const range = tableRange(table);
  rewriteFormulas(doc, name, (formula, at) =>
    renameInFormula(
      formula,
      { table: name, ...next },
      at.sheet === id && rangeContains(range, at.row, at.col)
    )
  );
};

/** The names a table's columns have in the document now. */
const columnNamesNow = (container: SheetContainer | null, table: SheetTable): string[] => {
  const { rows, cols } = axesOf(container);
  const cells = sheetPart(container, SHEET_CELLS);
  return columnNames(tableRange(table), table.headerRow, {
    get: (at) => cells?.get(cellKeyOf(rows, cols, at) ?? "") as CellValue | undefined,
  });
};

/** Write cells of sheet ``id`` by position: ``null`` or ``""`` clears one,
 *  and a formula is stored by id. Writing a cell drops the value another app
 *  had computed for it. Writing a table's header names its column, in the
 *  formulas that name it too. */
export const writeCells = (
  doc: Y.Doc,
  id: SheetId,
  writes: Iterable<[string, CellValue]>,
  origin: string
): void => {
  const container = sheetContainer(doc, id);
  const cells = sheetPart(container, SHEET_CELLS);
  if (!cells) return;
  const cached = sheetPart(container, SHEET_CACHED);
  const { rows, cols } = axesOf(container);
  const formulas = workbookFormulas(doc)(id);
  const list = [...writes];
  const written = new Set(list.map(([at]) => at));
  const renamed = Object.values(readTables(container, rows, cols))
    .filter((table) => {
      const { r1, c1, c2 } = tableRange(table);
      if (!table.name || !table.headerRow) return false;
      for (let col = c1; col <= c2; col++) if (written.has(keyOf(r1, col))) return true;
      return false;
    })
    .map((table) => ({ table, before: columnNamesNow(container, table) }));
  doc.transact(() => {
    for (const [at, value] of list) {
      const key = cellKeyOf(rows, cols, at);
      if (!key) continue;
      if (cached?.has(key)) cached.delete(key);
      if (value === null || value === "") {
        if (cells.has(key)) cells.delete(key);
        continue;
      }
      const stored = isFormula(value) ? storeFormula(value, formulas) : value;
      if (cells.get(key) !== stored) cells.set(key, stored);
    }
    for (const { table, before } of renamed) {
      const now = columnNamesNow(container, table);
      const columns = new Map(
        before.flatMap((name, at) => (name === now[at] ? [] : [[name.toLowerCase(), now[at]]]))
      );
      if (columns.size > 0) renameEverywhere(doc, id, table, { columns });
    }
  }, origin);
};

export type FormatPart = "columns" | "rows" | "cellStyles";

/** Rewrite formatting entries of sheet ``id``: columns or rows by index,
 *  cells by ``"r:c"``. ``next`` gets what is stored and returns what should
 *  be, ``undefined`` to clear it. */
export const writeFormats = (
  doc: Y.Doc,
  id: SheetId,
  part: FormatPart,
  at: Iterable<string>,
  next: (prev: unknown) => unknown,
  origin: string
): void => {
  const container = sheetContainer(doc, id);
  const map = sheetPart(container, part);
  if (!map) return;
  const { rows, cols } = axesOf(container);
  doc.transact(() => {
    for (const where of at) {
      const key =
        part === "cellStyles"
          ? cellKeyOf(rows, cols, where)
          : (part === "rows" ? rows : cols).idAt(Number(where));
      if (!key) continue;
      const value = next(map.get(key));
      if (value !== undefined) map.set(key, value);
      else if (map.has(key)) map.delete(key);
    }
  }, origin);
};

const orderPart = (container: SheetContainer | null, axis: LineAxis) =>
  sheetPart(container, axis === "row" ? SHEET_ROW_ORDER : SHEET_COL_ORDER);

/** The last line on ``axis`` that holds a cell, a format, a merge or something
 *  placed. */
const lastUsed = (container: SheetContainer | null, axis: LineAxis): number => {
  const line = axesOf(container)[axis === "row" ? "rows" : "cols"];
  const side = axis === "row" ? 0 : 1;
  let last = -1;
  const see = (id: string | undefined) => {
    const pos = id === undefined ? null : line.positionOf(id);
    if (pos !== null && pos > last) last = pos;
  };
  for (const part of [SHEET_CELLS, SHEET_CELLSTYLES, SHEET_MERGES]) {
    sheetPart(container, part)?.forEach((value, key) => {
      see(splitKey(key)?.[side]);
      if (typeof value === "string") see(splitKey(value)?.[side]);
    });
  }
  for (const kind of PLACED_KINDS) {
    placedEntries(container, kind).forEach((entry) => {
      const { from, to } = placedCorners(entry);
      for (const end of [from, to]) if (typeof end === "string") see(splitKey(end)?.[side]);
    });
  }
  sheetPart(container, axis === "row" ? SHEET_ROWS : SHEET_COLUMNS)?.forEach((_, key) => {
    see(key);
  });
  return last;
};

/**
 * Insert ``count`` lines before position ``at``. Each is one new entry; no
 * other line, cell or formula is written. Refused (``false``) when it would
 * push something past the ceiling, where nothing can show it.
 */
export const insertLines = (
  doc: Y.Doc,
  id: SheetId,
  axis: LineAxis,
  at: number,
  count: number,
  origin: string
): boolean => {
  const container = sheetContainer(doc, id);
  const order = orderPart(container, axis);
  const meta = sheetPart(container, SHEET_META);
  const max = axis === "row" ? MAX_ROWS : MAX_COLS;
  if (!order || !meta || count < 1 || Math.max(lastUsed(container, axis), at) + count >= max) {
    return false;
  }
  const keys = axesOf(container)[axis === "row" ? "rows" : "cols"].keysAt(at, count);
  const dimKey = axis === "row" ? META_ROWS : META_COLS;
  doc.transact(() => {
    for (const key of keys) order.set(newLineId(), { key });
    const size = readNumber(meta, dimKey, axis === "row" ? DEFAULT_ROWS : DEFAULT_COLS, max);
    meta.set(dimKey, Math.min(size + count, max));
  }, origin);
  return true;
};

/**
 * Delete ``count`` lines from position ``at``, with their cells and formats.
 * A deleted line keeps its entry, marked deleted, so a range that ended on it
 * knows where it was and an undo puts it back.
 */
export const deleteLines = (
  doc: Y.Doc,
  id: SheetId,
  axis: LineAxis,
  at: number,
  count: number,
  origin: string
): void => {
  const container = sheetContainer(doc, id);
  const order = orderPart(container, axis);
  const meta = sheetPart(container, SHEET_META);
  if (!order || !meta || count < 1) return;
  const line = axesOf(container)[axis === "row" ? "rows" : "cols"];
  const ids = new Set(Array.from({ length: count }, (_, i) => line.idAt(at + i)));
  const side = axis === "row" ? 0 : 1;
  const dimKey = axis === "row" ? META_ROWS : META_COLS;
  const max = axis === "row" ? MAX_ROWS : MAX_COLS;
  doc.transact(() => {
    for (const lineId of ids) order.set(lineId, { key: line.keyOf(lineId), deleted: true });
    for (const part of [SHEET_CELLS, SHEET_CELLSTYLES, SHEET_CACHED]) {
      const map = sheetPart(container, part);
      for (const key of Array.from(map?.keys() ?? [])) {
        if (ids.has(splitKey(key)?.[side] ?? "")) map?.delete(key);
      }
    }
    const lines = sheetPart(container, axis === "row" ? SHEET_ROWS : SHEET_COLUMNS);
    for (const lineId of ids) if (lines?.has(lineId)) lines.delete(lineId);
    const size = readNumber(meta, dimKey, axis === "row" ? DEFAULT_ROWS : DEFAULT_COLS, max);
    meta.set(dimKey, Math.max(size - count, 1));
  }, origin);
};

/** Put the lines now at ``positions`` in that order, into the slots they
 *  occupy: a sort. Only their order keys change, so cells, formats and the
 *  formulas that point at them all travel with their line. */
export const reorderLines = (
  doc: Y.Doc,
  id: SheetId,
  axis: LineAxis,
  positions: readonly number[],
  origin: string
): void => {
  const container = sheetContainer(doc, id);
  const order = orderPart(container, axis);
  if (!order || positions.length === 0) return;
  const entries = reorderEntries(axesOf(container)[axis === "row" ? "rows" : "cols"], positions);
  doc.transact(() => {
    for (const [lineId, entry] of entries) {
      if (entry) order.set(lineId, entry);
      else order.delete(lineId);
    }
  }, origin);
};

/** Freeze the first ``rows`` rows and ``cols`` columns. The band is kept as
 *  the last line in it, so inserting inside it grows it. */
export const writeFrozen = (
  doc: Y.Doc,
  id: SheetId,
  next: { rows: number; cols: number },
  origin: string
): void => {
  const container = sheetContainer(doc, id);
  const meta = sheetPart(container, SHEET_META);
  if (!meta) return;
  const { rows, cols } = axesOf(container);
  doc.transact(() => {
    for (const [key, count, axis] of [
      [META_FROZEN_ROWS, next.rows, rows],
      [META_FROZEN_COLS, next.cols, cols],
    ] as const) {
      const clamped = Math.max(0, Math.min(Math.trunc(count), MAX_FROZEN));
      if (clamped > 0) meta.set(key, axis.idAt(clamped - 1));
      else if (meta.has(key)) meta.delete(key);
    }
  }, origin);
};

/** Merge the cells of ``range`` into one, or (``merge: false``) unmerge every
 *  block it overlaps. Merging unmerges them too, so no two blocks overlap. */
export const writeMerge = (
  doc: Y.Doc,
  id: SheetId,
  range: CellRange,
  merge: boolean,
  origin: string
): void => {
  const container = sheetContainer(doc, id);
  const merges = sheetPart(container, SHEET_MERGES);
  if (!merges) return;
  const { rows, cols } = axesOf(container);
  doc.transact(() => {
    for (const [key, value] of Array.from(merges.entries())) {
      const b = blockOf(rows, cols, key, value);
      if (b && rangesOverlap(b, range)) {
        merges.delete(key);
      }
    }
    if (merge && (range.r1 !== range.r2 || range.c1 !== range.c2)) {
      merges.set(
        `${rows.idAt(range.r1)}:${cols.idAt(range.c1)}`,
        `${rows.idAt(range.r2)}:${cols.idAt(range.c2)}`
      );
    }
  }, origin);
};

/**
 * Place the widget ``widgetId`` over ``range`` of sheet ``id``, move or size
 * it to another range, or change the widget it is; ``null`` removes it. What
 * ``next`` leaves out stays as it was. Kept by the lines at its corners, like
 * a merged block.
 */
export const writeWidget = (
  doc: Y.Doc,
  id: SheetId,
  widgetId: string,
  next: { range?: CellRange; widget?: SheetWidget["widget"] } | null,
  origin: string
): void => {
  const container = sheetContainer(doc, id);
  if (!container) return;
  const key = WIDGET_KEY + widgetId;
  doc.transact(() => {
    if (!next) {
      container.delete(key);
      return;
    }
    const { range, widget } = next;
    const held = container.get(key);
    const entry: Y.Map<unknown> | null =
      held instanceof Y.Map ? held : range && widget ? container.set(key, new Y.Map()) : null;
    if (!entry) return;
    if (range) {
      const { rows, cols } = axesOf(container);
      entry.set(PLACED_AT, cornersOf(rows, cols, range));
    }
    if (widget) entry.set(WIDGET_SETTINGS, widget);
  }, origin);
};

/** The names tables of the workbook have, by {@link tableNameKey}. */
const tableNames = (doc: Y.Doc): Set<string> => {
  const names = new Set<string>();
  sheetsRoot(doc).forEach((container) => {
    placedEntries(container as SheetContainer, TABLE_KEY).forEach((entry) => {
      const name = entry.get("name");
      if (typeof name === "string") names.add(tableNameKey(name));
    });
  });
  return names;
};

/**
 * Make ``range`` of sheet ``id`` the table ``tableId``, move or size it to
 * another range, or change its settings, a key given as ``undefined`` being
 * cleared and a filter by its column's place in the table; ``null`` removes
 * it, leaving its cells. What ``next`` leaves out stays as it was. Formulas
 * follow a new name, and point at the cells of a table that is removed.
 */
export const writeTable = (
  doc: Y.Doc,
  id: SheetId,
  tableId: string,
  next: {
    range?: CellRange;
    format?: Omit<TableSettings, "filters">;
    filters?: Record<string, ColumnFilter | undefined>;
  } | null,
  origin: string
): void => {
  const container = sheetContainer(doc, id);
  if (!container) return;
  const key = TABLE_KEY + tableId;
  const { rows, cols } = axesOf(container);
  doc.transact(() => {
    const was = readTables(container, rows, cols)[tableId] as SheetTable | undefined;
    if (!next) {
      const shown = readSheetOrder(doc).find((sheet) => sheet.id === id);
      const [named] = was && shown ? tablesNamed(doc, [shown], new Set([tableId])) : [];
      container.delete(key);
      if (named) {
        const formulasOn = workbookFormulas(doc);
        rewriteFormulas(doc, named.name, (formula, at) =>
          withoutTable(formula, named, at, (cells) =>
            storeFormula(`=${cells}`, formulasOn(at.sheet)).slice(1)
          )
        );
      }
      return;
    }
    const held = container.get(key);
    const entry: Y.Map<unknown> | null =
      held instanceof Y.Map ? held : next.range ? container.set(key, new Y.Map()) : null;
    if (!entry) return;
    if (next.range) entry.set(PLACED_AT, cornersOf(rows, cols, next.range));
    const { name, ...format } = next.format ?? {};
    // Every table has a name, and no two have one.
    if (!was?.name || (name && name !== was.name)) {
      const taken = tableNames(doc);
      if (was?.name) taken.delete(tableNameKey(was.name));
      const given = name ? freeTableName(name, taken) : newTableName(taken);
      if (was?.name) renameEverywhere(doc, id, was, { name: given });
      entry.set("name", given);
    }
    for (const [setting, value] of Object.entries(format)) {
      if (value) entry.set(setting, value);
      else entry.delete(setting);
    }
    // Filters are its header's buttons: they go when those do.
    const buttons = entry.get("headerRow") && entry.get("filterButtons");
    if (!buttons) {
      for (const held of Array.from(entry.keys())) if (held.startsWith(FILTER)) entry.delete(held);
    } else if (was) {
      const { c1 } = next.range ?? tableRange(was);
      for (const [at, filter] of Object.entries(next.filters ?? {})) {
        const column = FILTER + cols.idAt(c1 + Number(at));
        if (filter) entry.set(column, filter);
        else entry.delete(column);
      }
    }
  }, origin);
};

/** The tables of ``sheets`` that formulas can name, or those in ``only``. */
const tablesNamed = (doc: Y.Doc, sheets: SheetMeta[], only?: Set<string>): NamedTable[] =>
  namedTables(
    sheets.map(({ id, name }) => {
      const container = sheetContainer(doc, id);
      const { rows, cols } = axesOf(container);
      const tables = Object.entries(readTables(container, rows, cols));
      return {
        id,
        name,
        tables: Object.fromEntries(tables.filter(([table]) => !only || only.has(table))),
        cells: readSheetCells(doc, id, workbookFormulas(doc)(id)),
      };
    })
  );

/** Place a filter panel over ``range`` of sheet ``id`` for a column of one of
 *  its tables, or move it; ``null`` removes it. */
export const writeFilterPanel = (
  doc: Y.Doc,
  id: SheetId,
  panelId: string,
  next: { range: CellRange; of?: { table: string; col: number } } | null,
  origin: string
): void => {
  const container = sheetContainer(doc, id);
  if (!container) return;
  const key = PANEL_KEY + panelId;
  doc.transact(() => {
    const held = container.get(key);
    if (!next) {
      container.delete(key);
      return;
    }
    const entry: Y.Map<unknown> = held instanceof Y.Map ? held : new Y.Map();
    if (held !== entry) {
      if (!next.of) return;
      container.set(key, entry);
    }
    const { rows, cols } = axesOf(container);
    entry.set(PLACED_AT, cornersOf(rows, cols, next.range));
    if (next.of) {
      entry.set("table", next.of.table);
      entry.set("column", cols.idAt(next.of.col));
    }
  }, origin);
};

/** Draw data bars over ``range`` of sheet ``id``, size a block of them to it,
 *  or remove it with ``null``. */
export const writeDataBars = (
  doc: Y.Doc,
  id: SheetId,
  barsId: string,
  next: { range: CellRange; look?: Omit<DataBars, "cell" | "rows" | "cols"> } | null,
  origin: string
): void => {
  const container = sheetContainer(doc, id);
  if (!container) return;
  const key = BARS_KEY + barsId;
  doc.transact(() => {
    const held = container.get(key);
    if (!next) {
      container.delete(key);
      return;
    }
    const entry: Y.Map<unknown> = held instanceof Y.Map ? held : new Y.Map();
    if (held !== entry) {
      if (!next.look) return;
      container.set(key, entry);
    }
    const { rows, cols } = axesOf(container);
    entry.set(PLACED_AT, cornersOf(rows, cols, next.range));
    for (const [setting, value] of Object.entries(next.look ?? {})) entry.set(setting, value);
  }, origin);
};

/** Copy every entry of one sheet into a new container ``copyId``: formulas
 *  copy verbatim, so an unqualified reference now reads the copy's own cells
 *  and a qualified one still reads across, as Excel's "Move or Copy" does.
 *  Its widgets are copies with ids of their own, as many as the workbook has
 *  room for. */
export const copySheet = (doc: Y.Doc, sourceId: SheetId, copyId: SheetId): void => {
  const source = sheetContainer(doc, sourceId);
  const target = ensureSheetContainer(doc, copyId);
  // Those still over cells: one whose lines were all deleted waits unseen
  // for an undo, and neither counts nor is copied.
  const live = (container: SheetContainer | null) => {
    const { rows, cols } = axesOf(container);
    return new Set(Object.keys(readWidgets(container, rows, cols)));
  };
  let room = MAX_WIDGETS;
  sheetsRoot(doc).forEach((container) => {
    room -= live(container as SheetContainer).size;
  });
  const copied = live(source);
  // Entries are plain JSON replaced wholesale, so a shallow copy is a copy.
  for (const part of SHEET_PARTS) {
    const to = sheetPart(target, part);
    sheetPart(source, part)?.forEach((value, key) => {
      to?.set(key, value);
    });
  }
  placedEntries(source, WIDGET_KEY).forEach((entry, widgetId) => {
    if (copied.has(widgetId) && room-- > 0) {
      target.set(WIDGET_KEY + newPlacedWidgetId(), new Y.Map(entry.entries()));
    }
  });
  // These ids are their sheet's, so a copy keeps them.
  for (const kind of [TABLE_KEY, PANEL_KEY, BARS_KEY] as const) {
    placedEntries(source, kind).forEach((entry, placedId) => {
      target.set(kind + placedId, new Y.Map(entry.entries()));
    });
  }
  // A name is one table's in the workbook: the copy's has its own, which the
  // copy's formulas say.
  const taken = tableNames(doc);
  const cells = sheetPart(target, SHEET_CELLS);
  placedEntries(target, TABLE_KEY).forEach((entry) => {
    const table = entry.get("name");
    if (typeof table !== "string") return;
    const name = freeTableName(table, taken);
    entry.set("name", name);
    cells?.forEach((value, key) => {
      if (typeof value !== "string" || !isFormula(value)) return;
      const next = renameInFormula(value, { table, name }, false);
      if (next !== value) cells.set(key, next);
    });
  });
};

/** Change a sheet's name, tab position or visibility. Must run inside a
 *  ``doc.transact``. */
export const writeSheetMeta = (
  doc: Y.Doc,
  id: SheetId,
  fields: { name?: string; order?: number; hidden?: boolean }
): void => {
  const meta = sheetPart(sheetContainer(doc, id), SHEET_META);
  if (!meta) return;
  if (fields.name !== undefined && meta.get(META_NAME) !== fields.name) {
    meta.set(META_NAME, fields.name);
  }
  if (fields.order !== undefined && meta.get(META_ORDER) !== fields.order) {
    meta.set(META_ORDER, fields.order);
  }
  // Absence is the default, so showing a sheet clears the flag instead of
  // storing a negative in every saved workbook.
  if (fields.hidden === true) meta.set(META_HIDDEN, true);
  else if (fields.hidden === false && meta.has(META_HIDDEN)) meta.delete(META_HIDDEN);
};

/** After a cut block lands at ``to``, point every formula in the workbook
 *  that read one of its cells at where that cell went — the moved formulas
 *  among them, which read each other at their new places. Must run inside the
 *  paste's transaction, after the block is written. */
export const followMovedCells = (
  doc: Y.Doc,
  from: { sheetId: SheetId; range: CellRange },
  to: { sheetId: SheetId; row: number; col: number }
): void => {
  const source = axesOf(sheetContainer(doc, from.sheetId));
  const target = axesOf(sheetContainer(doc, to.sheetId));
  const lines = (axis: "rows" | "cols", start: number, end: number, at: number) =>
    new Map(
      Array.from({ length: end - start + 1 }, (_, i) => [
        source[axis].idAt(start + i),
        target[axis].idAt(at + i),
      ])
    );
  const rows = lines("rows", from.range.r1, from.range.r2, to.row);
  const cols = lines("cols", from.range.c1, from.range.c2, to.col);
  const moved = (sheet: SheetId, row: string, col: string) => {
    const r = rows.get(row);
    const c = cols.get(col);
    return sheet === from.sheetId && r && c ? { sheet: to.sheetId, row: r, col: c } : null;
  };
  sheetsRoot(doc).forEach((container, sheetId) => {
    const cells = sheetPart(container as SheetContainer, SHEET_CELLS);
    cells?.forEach((value, key) => {
      if (typeof value !== "string" || !isFormula(value)) return;
      const next = moveStoredReferences(value, sheetId, moved);
      if (next !== value) cells.set(key, next);
    });
  });
};
