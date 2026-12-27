/**
 * The worker one open spreadsheet's formulas are worked out in, so a long
 * calculation never holds the page.
 *
 * The filename is part of the contract: Formualizer is WebAssembly, and a
 * worker takes its policy from the response that served its own script, so the
 * backend matches this bundle's built path to answer with a policy that admits
 * WebAssembly. See `formula.worker.test.ts`.
 */

import type { SheetId } from "@/lib/spreadsheet/sheets";

import { type CellEdit, type EvaluatorWorkbook, FormulaBook, type ResultChanges } from "./formula";
import { startFormulaEngine } from "./formula-engine";

/** A workbook to start from, or the cells that changed since. */
export type FormulaRequest =
  | { workbook: EvaluatorWorkbook; engineUrl: string }
  | { edits: [SheetId, CellEdit[]][] };

/** The results that changed, or `null` when they could not be worked out. */
export type FormulaReply = ResultChanges | null;

let starting: Promise<void> | null = null;
let book: FormulaBook | null = null;

/** The engine is served gzipped (`vite.config.ts`), and unpacked here. */
const start = async (url: string): Promise<void> => {
  const response = await fetch(url);
  if (!response.ok || !response.body) throw new Error(`formula engine: ${response.status}`);
  const wasm = response.body.pipeThrough(new DecompressionStream("gzip"));
  const headers = { "Content-Type": "application/wasm" };
  startFormulaEngine(await WebAssembly.compileStreaming(new Response(wasm, { headers })));
};

const answer = async (request: FormulaRequest): Promise<FormulaReply> => {
  if ("edits" in request) return book ? book.change(request.edits) : null;
  starting ??= start(request.engineUrl);
  await starting;
  book?.close();
  book = new FormulaBook(request.workbook);
  return new Map(
    request.workbook.sheets.map(({ id }) => [id, new Map(book?.results(id))] as const)
  );
};

self.onmessage = async ({ data }: MessageEvent<FormulaRequest>) => {
  self.postMessage(await answer(data).catch(() => null));
};
