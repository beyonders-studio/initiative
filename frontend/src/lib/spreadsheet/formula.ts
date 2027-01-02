/**
 * Formula evaluation for spreadsheet cells.
 *
 * Formulas live in the cell map as ordinary ``"=..."`` strings (see
 * {@link isFormula}); Formualizer (`formula-engine.ts`) works them out. A
 * {@link FormulaBook} keeps one of its workbooks in step with ours: it is
 * filled once, then handed only the cells that change, and says which results
 * changed with them.
 *
 * The grid's book lives in a worker (`useEvaluator.ts`). The server and the
 * tests read one directly through {@link createEvaluator}, once the engine is
 * started.
 */

import type { Workbook } from "formualizer/pkg/formualizer_wasm_bg.js";

import type { CellSpan, SpreadsheetSheetContent } from "@/lib/spreadsheet/content";
import {
  type CellRange,
  type CellValue,
  keyOf,
  parseKey,
  rangesOverlap,
} from "@/lib/spreadsheet/coords";
import { type FilteredTable, filteredRows, overShownRows } from "@/lib/spreadsheet/filteredTotals";
import {
  type EngineLimits,
  errorCode,
  hasFunction,
  newWorkbook,
} from "@/lib/spreadsheet/formula-engine";
import { engineError } from "@/lib/spreadsheet/formula-fixes";
import { isFormula } from "@/lib/spreadsheet/formula-refs";
import { DEFAULT_SHEET_ID, type SheetId, sheetNameKey } from "@/lib/spreadsheet/sheets";
import { type NamedTable, spelledForEngine, tableNameKey } from "@/lib/spreadsheet/table-refs";
import { namedTables, type SheetTable, tableBody } from "@/lib/spreadsheet/tables";

export { isFormula };

/** The result of evaluating a cell: a scalar value, or an Excel-style
 *  error token (``error`` non-null, ``value`` null). */
export interface CellResult {
  value: CellValue;
  error: string | null;
  /** The value is the one its file was saved with, and the formula uses a
   *  function we don't have. */
  saved?: true;
  /** How many rows and columns its results fill, when more than its own cell. */
  fills?: [rows: number, cols: number];
}

export interface Evaluator {
  /** Evaluate the cell at (0-based) ``row`` / ``col``. Non-formula cells
   *  return their stored scalar as a formula reads it (text without its
   *  leading apostrophe) with no error, and an empty one that a formula's
   *  results reach returns its share of them. ``sheetId`` defaults to the
   *  workbook's active sheet. */
  evaluate: (row: number, col: number, sheetId?: SheetId) => CellResult;
  /** What each formula cell of a sheet gives, and each cell its results
   *  fill, by ``"r:c"`` key. */
  results: (sheetId: SheetId) => ReadonlyMap<string, CellResult>;
}

/** One sheet as the evaluator sees it: an identity plus a cell map. */
export interface EvaluatorSheet {
  id: SheetId;
  /** The user-facing name a cross-sheet reference spells. */
  name: string;
  cells: ReadonlyMap<string, CellValue>;
  /** What the app a formula came from last computed for it (an xlsx
   *  import), which stands in where a function can't be evaluated here. */
  cached?: ReadonlyMap<string, CellValue>;
  /** Merged blocks, by their top-left cell. */
  merges?: Readonly<Record<string, CellSpan>>;
  /** Its tables, which formulas name and whose filters leave rows out of
   *  their totals. */
  tables?: Record<string, SheetTable>;
}

export interface EvaluatorWorkbook {
  sheets: readonly EvaluatorSheet[];
  /** The sheet an unqualified reference resolves against. */
  activeSheetId: SheetId;
}

/** A saved workbook's sheets, as the evaluator takes them. */
export const evaluatorWorkbook = (
  sheets: readonly Pick<
    SpreadsheetSheetContent,
    "id" | "name" | "cells" | "cached" | "merges" | "tables"
  >[],
  activeSheetId: SheetId
): EvaluatorWorkbook => ({
  sheets: sheets.map(({ id, name, cells, cached, merges, tables }) => ({
    id,
    name,
    cells: new Map(Object.entries(cells)),
    cached: new Map(Object.entries(cached ?? {})),
    merges,
    tables,
  })),
  activeSheetId,
});

/** One cell as it now is: its key, what it holds, and its saved value. */
export type CellEdit = [key: string, raw: CellValue, cached: CellValue | undefined];

/** Results that changed, by sheet: `null` for a cell that has none now. */
export type ResultChanges = Map<SheetId, Map<string, CellResult | null>>;

/** Our own circular-reference token (Excel surfaces this as a warning, not
 *  a cell error, but a token keeps it visible and out of the math). */
const CYCLE_ERROR = "#CYCLE!";
/** A formula that can't be read, or that its evaluator ran out of time for. */
export const GENERIC_ERROR = "#ERROR!";
/** A reference naming a sheet that doesn't exist (renamed away, deleted). */
const REF_ERROR = "#REF!";
/** The errors a spreadsheet app saves as a formula's last result, that a
 *  formula can write. */
const SAVED_ERROR = /^#(NULL!|DIV\/0!|VALUE!|REF!|NAME\?|NUM!|N\/A|SPILL!|CALC!)$/;
/** Sheet name used when the caller hands us a bare cell map (a single
 *  anonymous sheet — the shape most unit tests want). */
const LONE_SHEET_NAME = "Sheet1";
/** Cells read back from the engine at a time. */
const PAGE = 20_000;

const NO_RESULTS: ReadonlyMap<string, CellResult> = new Map();

/** A stored value as a formula reads it: text written with a leading
 *  apostrophe is that text, without the mark. */
const literal = (raw: CellValue): CellValue =>
  typeof raw === "string" && raw.startsWith("'") ? raw.slice(1) : raw;

export const failed = (error: string): CellResult => ({ value: null, error });

/** What a cell that holds no formula gives. */
export const plainResult = (raw: CellValue): CellResult => ({ value: literal(raw), error: null });

/** A value the engine gives, as a cell shows it. Dates and times arrive as
 *  the numbers our formats read. */
const toResult = (value: unknown): CellResult => {
  const error = errorCode(value);
  if (error) return failed(error === "#CIRC!" ? CYCLE_ERROR : error);
  if (typeof value === "number") {
    return Number.isFinite(value) ? { value, error: null } : failed("#NUM!");
  }
  if (typeof value === "bigint") return { value: Number(value), error: null };
  if (value == null || typeof value === "string" || typeof value === "boolean") {
    return { value: value ?? null, error: null };
  }
  return failed("#VALUE!");
};

/** The names a formula uses, past its text, quoted sheet names, errors and what
 *  a table's name has in brackets. */
const NAMES =
  /"(?:[^"]|"")*"|'(?:[^']|'')*'|#[A-Z0-9/]+[!?]?|\[(?:[^[\]']|'.|\[(?:[^[\]']|'.)*\])*\]|([\p{L}_\\][\p{L}\p{N}_.]*)(\s*\(|!)?/gu;
const REFERENCE_OR_BOOLEAN = /^([a-z]{1,3}\d*|true|false)$/i;

/** Whether a formula uses a function or a name the engine doesn't know, other
 *  than the `tables` of the workbook. */
const usesUnknownName = (formula: string, tables: ReadonlySet<string>): boolean => {
  for (const [, name, after] of formula.matchAll(NAMES)) {
    if (!name || after === "!" || (!after && tables.has(tableNameKey(name)))) continue;
    if (after ? !hasFunction(name) : !REFERENCE_OR_BOOLEAN.test(name)) return true;
  }
  return false;
};

/** `cached` as a formula writes it. */
const written = (cached: CellValue): string => {
  if (typeof cached !== "string") return String(cached ?? '""').toUpperCase();
  return SAVED_ERROR.test(cached) ? cached : `"${cached.replaceAll('"', '""')}"`;
};

/** The formula, giving `cached` where it would give `#NAME?`, which is error
 *  type 5. */
const orSaved = (formula: string, cached: CellValue): string => {
  const body = `(${formula.slice(1)})`;
  return `=IF(IFERROR(ERROR.TYPE(${body})=5,FALSE),${written(cached)},${body})`;
};

const asWorkbook = (
  source: ReadonlyMap<string, CellValue> | EvaluatorWorkbook
): EvaluatorWorkbook =>
  source instanceof Map
    ? {
        sheets: [{ id: DEFAULT_SHEET_ID, name: LONE_SHEET_NAME, cells: source }],
        activeSheetId: DEFAULT_SHEET_ID,
      }
    : (source as EvaluatorWorkbook);

/** A rectangle of cells, 1-based, as the engine names one. */
interface Rect {
  sheet: string;
  startRow: number;
  startColumn: number;
  endRow: number;
  endColumn: number;
}

/** One cell as the engine describes it. */
interface Snapshot {
  address: { row: number; column: number };
  value: unknown;
  staleness: "current" | "dirty" | "neverEvaluated";
  spill:
    | { role: "anchor"; extent: Rect }
    | { role: "member"; anchor: { row: number; column: number } }
    | null;
}

/** A cell of `range` that a merged block hides under its top-left cell. */
const hiddenCell = (merges: readonly CellRange[], range: CellRange): string | null => {
  for (const merge of merges) {
    if (!rangesOverlap(merge, range)) continue;
    const row = Math.min(merge.r2, range.r2);
    const col = Math.min(merge.c2, range.c2);
    if (row !== merge.r1 || col !== merge.c1) return keyOf(row, col);
  }
  return null;
};

interface BookSheet {
  /** Its name in the engine: ours, unless two sheets share one. */
  name: string;
  cells: Map<string, CellValue>;
  /** The formula cells, and the saved value behind each that needs one. */
  formulas: Map<string, CellValue | undefined>;
  /** Formulas the engine can't read. */
  unread: Set<string>;
  merges: CellRange[];
  /** Cells a merge hides, held against results that would fill them. */
  blocked: Set<string>;
  results: Map<string, CellResult>;
  /** The engine's sheet that says which rows of this one a filter hides: a 1
   *  in the first column. */
  hides?: string;
}

/** How often a filter and what it reads are worked out again for each other. */
const FILTER_ROUNDS = 5;

/** A workbook in the engine, kept in step with ours. */
export class FormulaBook implements Evaluator {
  /** Give back what the engine holds for it. */
  readonly close: () => void;
  private readonly book: Workbook;
  private readonly sheets = new Map<SheetId, BookSheet>();
  private readonly idByName = new Map<string, SheetId>();
  private readonly activeId: SheetId;
  private readonly tables: NamedTable[];
  private readonly tableNames: ReadonlySet<string>;
  /** Tables showing some of their rows, which a subtotal counts alone. */
  private readonly filtered: FilteredTable[];
  /** Whether the last evaluation reached every formula. */
  private finished = true;

  constructor({ sheets, activeSheetId }: EvaluatorWorkbook, limits?: EngineLimits) {
    const { book, free } = newWorkbook({ limits });
    this.book = book;
    this.close = free;
    for (const { id, name, merges } of sheets) {
      // The first sheet keeps a duplicated name. Names are kept unique on
      // write, so this only matters for a snapshot that arrived malformed.
      let named = name;
      try {
        book.addSheet(named);
      } catch {
        named = `sheet ${id}`;
        book.addSheet(named);
      }
      this.idByName.set(named, id);
      this.sheets.set(id, {
        name: named,
        cells: new Map(),
        formulas: new Map(),
        unread: new Set(),
        merges: Object.entries(merges ?? {}).map(([key, { rows, cols }]) => {
          const [r1, c1] = parseKey(key) as [number, number];
          return { r1, c1, r2: r1 + rows - 1, c2: c1 + cols - 1 };
        }),
        blocked: new Set(),
        results: new Map(),
      });
    }
    const named = sheets.map((sheet) => ({
      ...sheet,
      name: this.sheets.get(sheet.id)?.name ?? sheet.name,
    }));
    this.tables = namedTables(named).filter(({ name, sheetName, range, columns, ...parts }) => {
      try {
        book.addTable({
          name,
          sheet: sheetName,
          range: [range.r1 + 1, range.c1 + 1, range.r2 + 1, range.c2 + 1],
          headers: [...columns],
          headerRow: parts.headerRow,
          totalsRow: parts.totalRow,
        });
        return true;
      } catch {
        return false; // a formula that names it says so
      }
    });
    this.tableNames = new Set(this.tables.map(({ name }) => tableNameKey(name)));
    this.filtered = sheets.flatMap(({ id, tables }) =>
      Object.values(tables ?? {}).flatMap(({ filters, ...table }) =>
        filters ? [{ sheet: id, body: tableBody(table), filters, hidden: [] }] : []
      )
    );
    if (this.filtered.length > 0) {
      for (const sheet of this.sheets.values()) {
        sheet.hides = `filtered ${sheet.name}`;
        book.addSheet(sheet.hides);
      }
    }
    this.activeId = this.sheets.has(activeSheetId)
      ? activeSheetId
      : (sheets[0]?.id ?? DEFAULT_SHEET_ID);
    this.change(
      sheets.map(({ id, cells, cached }) => [
        id,
        Array.from(cells, ([key, raw]): CellEdit => [key, raw, cached?.get(key)]),
      ])
    );
  }

  /** Take these cells' new values, and work out what follows from them. */
  change(edits: readonly (readonly [SheetId, readonly CellEdit[]])[]): ResultChanges {
    const changes: ResultChanges = new Map();
    for (const { name, blocked } of this.sheets.values()) {
      for (const key of blocked) this.hold(name, key, null);
      blocked.clear();
    }
    for (const [id, cells] of edits) {
      const sheet = this.sheets.get(id);
      if (!sheet) continue;
      for (const edit of cells) this.write(id, sheet, edit, changes);
    }
    do this.workOut(changes);
    while (this.blockHidden(changes));
    // What a filter shows can follow a formula, and a total what it shows.
    for (let round = 0; round < FILTER_ROUNDS && this.hideFiltered(); round++) {
      this.workOut(changes);
    }
    return changes;
  }

  /** Say which rows the filters hide, for the totals that leave them out.
   *  Whether any changed. */
  private hideFiltered(): boolean {
    let changed = false;
    for (const table of this.filtered) {
      const sheet = this.sheets.get(table.sheet);
      if (!sheet?.hides) continue;
      const hidden = filteredRows(table.body, table.filters, (row, col) => {
        const { error, value } = this.evaluate(row, col, table.sheet);
        return error ?? value;
      });
      const [was, now] = [new Set(table.hidden), new Set(hidden)];
      for (const row of new Set([...was, ...now])) {
        if (was.has(row) === now.has(row)) continue;
        this.book.setValue(sheet.hides, row + 1, 1, now.has(row) ? 1 : null);
        changed = true;
      }
      table.hidden = hidden;
    }
    return changed;
  }

  private workOut(changes: ResultChanges): void {
    let delta: { changed: Rect[]; overflowSheets: string[] } | null = null;
    try {
      delta = this.book.evaluateAllWithDelta();
    } catch (error) {
      // Out of time or work: the cells it did not reach say so.
      if (!(error as { resource_reason?: string }).resource_reason) throw error;
    }
    this.finished = delta !== null;
    if (delta && delta.overflowSheets.length === 0) {
      for (const rect of delta.changed) this.readRect(rect, changes);
    } else {
      for (const [id, sheet] of this.sheets) this.readAll(id, sheet, changes);
    }
  }

  /** Hold the cells a merge hides that results now fill, so their formula
   *  gives `#SPILL!`. Whether there were any. */
  private blockHidden(changes: ResultChanges): boolean {
    let found = false;
    for (const [id, sheet] of this.sheets) {
      if (sheet.merges.length === 0) continue;
      for (const [key, result] of [...(changes.get(id) ?? [])]) {
        if (!result?.fills) continue;
        const [row, col] = parseKey(key) as [number, number];
        const [rows, cols] = result.fills;
        const hidden = hiddenCell(sheet.merges, {
          r1: row,
          c1: col,
          r2: row + rows - 1,
          c2: col + cols - 1,
        });
        if (!hidden || sheet.blocked.has(hidden)) continue;
        sheet.blocked.add(hidden);
        this.hold(sheet.name, hidden, "");
        this.record(id, sheet, hidden, null, changes);
        found = true;
      }
    }
    return found;
  }

  /** Empty text is in the way of results, and nothing to a sum. */
  private hold(name: string, key: string, value: "" | null): void {
    const [row, col] = parseKey(key) as [number, number];
    this.book.setValue(name, row + 1, col + 1, value);
  }

  evaluate(row: number, col: number, sheetId: SheetId = this.activeId): CellResult {
    const sheet = this.sheets.get(sheetId);
    if (!sheet) return failed(REF_ERROR);
    const key = keyOf(row, col);
    const raw = sheet.cells.get(key) ?? null;
    if (raw !== null && !isFormula(raw)) return plainResult(raw);
    return sheet.results.get(key) ?? plainResult(null);
  }

  results(sheetId: SheetId): ReadonlyMap<string, CellResult> {
    return this.sheets.get(sheetId)?.results ?? NO_RESULTS;
  }

  private write(
    id: SheetId,
    sheet: BookSheet,
    [key, raw, cached]: CellEdit,
    changes: ResultChanges
  ): void {
    const at = parseKey(key);
    if (!at) return;
    const [row, col] = [at[0] + 1, at[1] + 1];
    if (raw === null) sheet.cells.delete(key);
    else sheet.cells.set(key, raw);
    sheet.unread.delete(key);
    if (!isFormula(raw)) {
      if (sheet.formulas.delete(key)) this.record(id, sheet, key, null, changes);
      this.book.setValue(sheet.name, row, col, literal(raw));
      return;
    }
    const saved =
      cached !== undefined && usesUnknownName(raw, this.tableNames) ? cached : undefined;
    sheet.formulas.set(key, saved);
    try {
      const formula = this.forEngine(raw, { sheet: id, row: at[0], col: at[1] });
      this.book.setFormula(
        sheet.name,
        row,
        col,
        saved === undefined ? formula : orSaved(formula, saved)
      );
    } catch {
      sheet.unread.add(key);
      this.book.setValue(sheet.name, row, col, engineError("#VALUE!"));
      this.record(id, sheet, key, failed(GENERIC_ERROR), changes);
    }
  }

  private forEngine(raw: string, at: { sheet: SheetId; row: number; col: number }): string {
    if (this.tables.length === 0 && this.filtered.length === 0) return raw;
    const formula = spelledForEngine(raw, this.tables, at);
    if (this.filtered.length === 0) return formula;
    return overShownRows(formula, this.tables, this.filtered, at, {
      idOf: (name) =>
        [...this.sheets].find(([, sheet]) => sheetNameKey(sheet.name) === sheetNameKey(name))?.[0],
      hides: (id) => this.sheets.get(id)?.hides,
    });
  }

  private readRect(rect: Rect, changes: ResultChanges): void {
    const id = this.idByName.get(rect.sheet);
    const sheet = id === undefined ? undefined : this.sheets.get(id);
    if (id === undefined || !sheet) return;
    let offset: number | null = 0;
    while (offset !== null) {
      const page: { items: Snapshot[]; nextOffset: number | null } = this.book.rangePage(rect, {
        offset,
        limit: PAGE,
      });
      for (const cell of page.items) this.read(id, sheet, cell, changes);
      offset = page.nextOffset;
    }
  }

  /** Read every formula again, and every cell their results fill or filled. */
  private readAll(id: SheetId, sheet: BookSheet, changes: ResultChanges): void {
    for (const key of new Set([...sheet.formulas.keys(), ...sheet.results.keys()])) {
      const [row, column] = (parseKey(key) as [number, number]).map((n) => n + 1);
      const cell = this.readCell(id, sheet, { row, column }, changes);
      if (cell.spill?.role === "anchor") this.readRect(cell.spill.extent, changes);
    }
  }

  private readCell(
    id: SheetId,
    sheet: BookSheet,
    at: Snapshot["address"],
    changes: ResultChanges
  ): Snapshot {
    const { cell }: { cell: Snapshot } = this.book.inspectCell({ sheet: sheet.name, ...at });
    this.read(id, sheet, cell, changes);
    return cell;
  }

  private read(id: SheetId, sheet: BookSheet, cell: Snapshot, changes: ResultChanges): void {
    const key = keyOf(cell.address.row - 1, cell.address.column - 1);
    if (sheet.unread.has(key)) return;
    if (!sheet.formulas.has(key) && cell.spill?.role !== "member") {
      if (sheet.results.has(key)) this.record(id, sheet, key, null, changes);
      return;
    }
    // `NOW()` and what reads it are due again as soon as they are worked out.
    const reached = this.finished || cell.staleness === "current";
    const result = reached ? toResult(cell.value) : failed(GENERIC_ERROR);
    const saved = sheet.formulas.get(key);
    if (saved !== undefined && (result.error ?? result.value) === saved) result.saved = true;
    if (cell.spill?.role === "anchor") {
      const { startRow, startColumn, endRow, endColumn } = cell.spill.extent;
      result.fills = [endRow - startRow + 1, endColumn - startColumn + 1];
    } else if (cell.spill) {
      // A formula whose own value stays as its results grow past it is not
      // among the changes.
      const { anchor } = cell.spill;
      if (!sheet.results.get(keyOf(anchor.row - 1, anchor.column - 1))?.fills) {
        this.readCell(id, sheet, anchor, changes);
      }
    }
    this.record(id, sheet, key, result, changes);
  }

  private record(
    id: SheetId,
    sheet: BookSheet,
    key: string,
    result: CellResult | null,
    changes: ResultChanges
  ): void {
    if (result) sheet.results.set(key, result);
    else sheet.results.delete(key);
    let changed = changes.get(id);
    if (!changed) {
      changed = new Map();
      changes.set(id, changed);
    }
    changed.set(key, result);
  }
}

/** An evaluator over one snapshot of the workbook. Whoever makes one closes
 *  it: the engine keeps its cells until then. */
export const createEvaluator = (
  source: ReadonlyMap<string, CellValue> | EvaluatorWorkbook,
  limits?: EngineLimits
): FormulaBook => new FormulaBook(asWorkbook(source), limits);
