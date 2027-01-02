/**
 * An open spreadsheet's side of its formula worker: it sends the workbook
 * once, then only the cells that change, and keeps the results that come back.
 */

import type {
  CellEdit,
  CellResult,
  EvaluatorSheet,
  EvaluatorWorkbook,
  ResultChanges,
} from "./formula";
import type { FormulaReply, FormulaRequest } from "./formula.worker";
import { isFormula } from "./formula-refs";
import type { SheetId } from "./sheets";
import { namedTables } from "./tables";

/** The results of every sheet, by `"r:c"` key. A new object for each answer. */
export type SheetResults = ReadonlyMap<SheetId, ReadonlyMap<string, CellResult>>;

/** Longer than the engine gives itself (`formula-engine.ts`): a worker this
 *  late is stuck. */
const STUCK_MS = 30_000;

const FAILED: CellResult = { value: null, error: "#ERROR!" };

const formulaKeys = (sheet: EvaluatorSheet): string[] =>
  [...sheet.cells].filter(([, raw]) => isFormula(raw)).map(([key]) => key);

const sameMerges = (a: EvaluatorSheet["merges"], b: EvaluatorSheet["merges"]): boolean =>
  a === b || JSON.stringify(a ?? {}) === JSON.stringify(b ?? {});

/** What formulas go by of a workbook's tables: their names, where they are,
 *  their columns and their filters, and nothing of how they look. */
const tablesSaid = ({ sheets }: EvaluatorWorkbook): string =>
  JSON.stringify([
    namedTables(sheets),
    sheets.map(({ tables }) =>
      Object.values(tables ?? {}).flatMap(({ cell, rows, cols, totalRow, filters }) =>
        filters ? [[cell, rows, cols, totalRow, filters]] : []
      )
    ),
  ]);

const sameTables = (a: EvaluatorWorkbook, b: EvaluatorWorkbook): boolean =>
  ![...a.sheets, ...b.sheets].some((sheet) => sheet.tables) || tablesSaid(a) === tablesSaid(b);

/** Whether the two hold the same sheets under the same names, with the same
 *  merged blocks and tables, so one's cells can be told to the other's
 *  workbook. */
const sameSheets = (a: EvaluatorWorkbook, b: EvaluatorWorkbook): boolean =>
  a.sheets.length === b.sheets.length &&
  sameTables(a, b) &&
  a.sheets.every(({ id, name, merges }, at) => {
    const other = b.sheets[at];
    return id === other.id && name === other.name && sameMerges(merges, other.merges);
  });

/** The cells of `after` that `before` holds otherwise. */
export const changedCells = (before: EvaluatorSheet, after: EvaluatorSheet): CellEdit[] => {
  if (before.cells === after.cells && before.cached === after.cached) return [];
  const edits: CellEdit[] = [];
  for (const [key, raw] of after.cells) {
    const cached = after.cached?.get(key);
    if (raw !== before.cells.get(key) || (isFormula(raw) && cached !== before.cached?.get(key))) {
      edits.push([key, raw, cached]);
    }
  }
  for (const key of before.cells.keys()) {
    if (!after.cells.has(key)) edits.push([key, null, undefined]);
  }
  return edits;
};

export class FormulaSession {
  private worker: Worker | null = null;
  private timer: ReturnType<typeof setTimeout> | undefined;
  /** The workbook the worker has, and the one it should have. */
  private sent: EvaluatorWorkbook | null = null;
  private wanted: EvaluatorWorkbook | null = null;
  private results = new Map<SheetId, Map<string, CellResult>>();

  constructor(private readonly onResults: (results: SheetResults) => void) {}

  /** Bring the results up to date with `workbook`. While the worker is busy,
   *  only the latest one waits. */
  sync(workbook: EvaluatorWorkbook): void {
    this.wanted = workbook;
    if (this.timer === undefined) this.send();
  }

  close(): void {
    clearTimeout(this.timer);
    this.timer = undefined;
    this.worker?.terminate();
    this.worker = null;
    this.sent = null;
  }

  private send(): void {
    const { sent, wanted } = this;
    if (!wanted || wanted === sent) return;
    // A spreadsheet without a formula never starts the engine.
    if (!sent && !wanted.sheets.some((sheet) => formulaKeys(sheet).length > 0)) {
      this.results = new Map();
      this.onResults(new Map());
      return;
    }
    this.sent = wanted;
    if (sent && sameSheets(sent, wanted)) {
      const edits = wanted.sheets
        .map((sheet, at): [SheetId, CellEdit[]] => [sheet.id, changedCells(sent.sheets[at], sheet)])
        .filter(([, cells]) => cells.length > 0);
      if (edits.length > 0) this.post({ edits });
      return;
    }
    this.results = new Map();
    this.post({ workbook: wanted, engineUrl: __FORMULA_ENGINE_URL__ });
  }

  private post(request: FormulaRequest): void {
    try {
      this.worker ??= this.start();
    } catch {
      // No worker to be had: an old browser, or a test.
      this.take(null);
      return;
    }
    this.timer = setTimeout(() => this.take(null), STUCK_MS);
    this.worker.postMessage(request);
  }

  private start(): Worker {
    const worker = new Worker(new URL("./formula.worker.ts", import.meta.url), { type: "module" });
    worker.onmessage = ({ data }: MessageEvent<FormulaReply>) => this.take(data);
    worker.onerror = () => this.take(null);
    return worker;
  }

  private take(changes: ResultChanges | null): void {
    clearTimeout(this.timer);
    this.timer = undefined;
    if (!changes) {
      // Every formula says so, and the next edit starts a fresh worker.
      const sheets = this.sent?.sheets ?? [];
      this.close();
      this.results = new Map(
        sheets.map((sheet) => [
          sheet.id,
          new Map(formulaKeys(sheet).map((key) => [key, FAILED] as const)),
        ])
      );
      this.onResults(new Map(this.results));
      if (sheets !== this.wanted?.sheets) this.send();
      return;
    }
    for (const [id, cells] of changes) {
      const kept = this.results.get(id) ?? new Map<string, CellResult>();
      for (const [key, result] of cells) {
        if (result) kept.set(key, result);
        else kept.delete(key);
      }
      this.results.set(id, kept);
    }
    this.onResults(new Map(this.results));
    this.send();
  }
}
