/**
 * The persisted shape of a spreadsheet file, and the parser that
 * hydrates it.
 *
 * ``File.content`` holds a JSON snapshot of the whole workbook — the
 * live state is a set of Y.Maps synced over the collaboration provider, and
 * this is what the autosave PATCH writes. The backend normalizer in
 * ``backend/app/services/tenant/files_spreadsheet.py`` validates the
 * same shape; keep the two in step.
 *
 * The shape is ``{schema_version: 3, kind, sheets: [...]}`` — the whole
 * workbook, each sheet carrying its ``id``, ``name``, ``dimensions``,
 * ``cells`` and its formatting (``columns`` / ``rows`` / ``cellStyles`` /
 * ``frozen`` / ``merges``), plus ``cached``: what another app last computed
 * for a formula, shown where our evaluator lacks the function.
 *
 * Everything here is by position (``"r:c"``) with A1 formulas. The live
 * document keys rows and columns by id instead (``workbookDoc.ts``); this is
 * the form everything outside it reads.
 */

import { DEFAULT_COLS, DEFAULT_ROWS, MAX_COLS, MAX_ROWS } from "@/lib/spreadsheet/bounds";
import { type CellRange, type CellValue, parseKey } from "@/lib/spreadsheet/coords";
import { isFormula } from "@/lib/spreadsheet/formula-refs";
import {
  DEFAULT_SHEET_ID,
  MAX_SHEETS,
  newSheetId,
  type SheetId,
  sanitizeSheetName,
  uniqueSheetName,
} from "@/lib/spreadsheet/sheets";
import {
  type CellFmt,
  type ColumnFmt,
  type RowFmt,
  type SpreadsheetFormatting,
  sanitizeFormatting,
} from "@/lib/spreadsheet/styles";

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
  merges: Record<string, CellSpan>;
  cached: Record<string, CellValue>;
}

/** How many rows and columns a merged block covers. */
export interface CellSpan {
  rows: number;
  cols: number;
}

/** At most this many merged blocks per sheet, as the backend allows. */
export const MAX_MERGES = 10_000;

export interface SpreadsheetContent {
  schema_version: number;
  kind: "spreadsheet";
  sheets: SpreadsheetSheetContent[];
}

const isRecord = (v: unknown): v is Record<string, unknown> =>
  typeof v === "object" && v !== null && !Array.isArray(v);

const clampDim = (value: unknown, fallback: number, max: number): number => {
  const n = typeof value === "number" && Number.isFinite(value) ? Math.trunc(value) : fallback;
  return Math.min(Math.max(n, fallback), max);
};

/** Keep only the scalar entries under canonical ``"r:c"`` keys. Mirrors the
 *  backend's key canonicalization so ``"01:2"`` and ``"1:2"`` can't both
 *  survive into the Y.Map as separate cells. */
const sanitizeCells = (raw: unknown): Record<string, CellValue> => {
  const out: Record<string, CellValue> = {};
  if (!isRecord(raw)) return out;
  for (const [key, value] of Object.entries(raw)) {
    const m = /^(\d+):(\d+)$/.exec(key);
    if (!m) continue;
    if (value === null || value === "") continue;
    if (typeof value !== "string" && typeof value !== "number" && typeof value !== "boolean")
      continue;
    out[`${Number(m[1])}:${Number(m[2])}`] = value;
  }
  return out;
};

/** Merged blocks inside the sheet that don't overlap: the first one in
 *  (row, col) order wins a contested cell. */
export const sanitizeMerges = (raw: unknown): Record<string, CellSpan> => {
  if (!isRecord(raw)) return {};
  const blocks: CellRange[] = [];
  for (const [key, value] of Object.entries(raw)) {
    const at = parseKey(key);
    if (!at || !isRecord(value)) continue;
    const { rows, cols } = value;
    if (!Number.isInteger(rows) || !Number.isInteger(cols)) continue;
    const [r1, c1] = at;
    const r2 = r1 + (rows as number) - 1;
    const c2 = c1 + (cols as number) - 1;
    if (r2 < r1 || c2 < c1 || (r2 === r1 && c2 === c1)) continue;
    if (r2 >= MAX_ROWS || c2 >= MAX_COLS) continue;
    blocks.push({ r1, c1, r2, c2 });
  }
  return separateMerges(blocks);
};

/** ``blocks`` by their top-left cell, leaving out one that overlaps a block
 *  before it in (row, col) order, at most {@link MAX_MERGES} of them. */
export const separateMerges = (blocks: CellRange[]): Record<string, CellSpan> => {
  blocks.sort((a, b) => a.r1 - b.r1 || a.c1 - b.c1);
  const out: Record<string, CellSpan> = {};
  let kept = 0;
  // The kept blocks reaching the row being looked at: one that ends above it
  // can't overlap it or anything after it.
  let open: CellRange[] = [];
  for (const b of blocks) {
    if (kept >= MAX_MERGES) break;
    open = open.filter((k) => k.r2 >= b.r1);
    if (open.some((k) => b.c1 <= k.c2 && k.c1 <= b.c2)) continue;
    open.push(b);
    kept++;
    out[`${b.r1}:${b.c1}`] = { rows: b.r2 - b.r1 + 1, cols: b.c2 - b.c1 + 1 };
  }
  return out;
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

/** Read one ``sheets[i]`` entry of a payload. */
const parseSheet = (
  raw: unknown,
  fallbackId: SheetId,
  fallbackName: string
): SpreadsheetSheetContent => {
  const src = isRecord(raw) ? raw : {};
  const cells = sanitizeCells(src.cells);
  const bounds = boundsOf(cells);
  const dims = isRecord(src.dimensions) ? src.dimensions : {};
  const formatting: SpreadsheetFormatting = sanitizeFormatting(src);
  return {
    id: typeof src.id === "string" && src.id ? src.id : fallbackId,
    name: sanitizeSheetName(typeof src.name === "string" ? src.name : "") || fallbackName,
    ...(src.hidden === true ? { hidden: true as const } : {}),
    dimensions: {
      rows: clampDim(dims.rows, Math.max(DEFAULT_ROWS, bounds.rows), MAX_ROWS),
      cols: clampDim(dims.cols, Math.max(DEFAULT_COLS, bounds.cols), MAX_COLS),
    },
    cells,
    columns: formatting.columns,
    rows: formatting.rows,
    cellStyles: formatting.cellStyles,
    frozen: formatting.frozen,
    merges: sanitizeMerges(src.merges),
    // Only a formula has a value someone else computed.
    cached: Object.fromEntries(
      Object.entries(sanitizeCells(src.cached)).filter(([key]) => isFormula(cells[key]))
    ),
  };
};

/**
 * Coerce an arbitrary ``file.content`` blob into the canonical v3
 * workbook. Never throws — the backend is the authority on hard rejects,
 * the client stays forgiving — and never returns zero sheets, because an
 * editor with no sheet to show has nothing to render.
 *
 * Sheet ids and names are made unique here rather than trusted: a duplicate
 * name would make ``=Sheet2!A1`` ambiguous, and a duplicate id would make
 * two tabs share one Yjs container.
 */
export const parseSpreadsheetContent = (raw: unknown): SpreadsheetContent => {
  const src = isRecord(raw) ? raw : {};
  const rawSheets = Array.isArray(src.sheets) ? src.sheets.slice(0, MAX_SHEETS) : null;
  // A workbook with no sheets opens on one empty one.
  const entries = rawSheets && rawSheets.length > 0 ? rawSheets : [{}];

  const seenIds = new Set<SheetId>();
  const names: string[] = [];
  const sheets = entries.map((entry, index) => {
    const sheet = parseSheet(
      entry,
      index === 0 ? DEFAULT_SHEET_ID : newSheetId(),
      `Sheet${index + 1}`
    );
    if (seenIds.has(sheet.id)) sheet.id = newSheetId();
    seenIds.add(sheet.id);
    sheet.name = uniqueSheetName(sheet.name, names);
    names.push(sheet.name);
    return sheet;
  });

  // A workbook whose every sheet is hidden has nothing to render, so the
  // first one is shown regardless of what the payload said.
  if (sheets.length > 0 && sheets.every((sheet) => sheet.hidden)) {
    delete sheets[0].hidden;
  }

  return { schema_version: SPREADSHEET_SCHEMA_VERSION, kind: "spreadsheet", sheets };
};
