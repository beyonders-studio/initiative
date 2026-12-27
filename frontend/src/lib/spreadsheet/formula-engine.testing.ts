import { readFileSync } from "node:fs";

import { vi } from "vitest";

import { FormulaBook } from "./formula";
import type { FormulaReply, FormulaRequest } from "./formula.worker";
import { startFormulaEngine } from "./formula-engine";

/** Start the engine from the installed package: a test has nothing to fetch
 *  it from. */
export const startEngineForTests = (): void => {
  const file = "node_modules/formualizer/pkg/formualizer_wasm_bg.wasm";
  startFormulaEngine(new WebAssembly.Module(readFileSync(file)));
};

/** The formula worker, answering with the real engine when told to. */
export class FakeWorker {
  static started: FakeWorker[] = [];
  onmessage: ((event: { data: FormulaReply }) => void) | null = null;
  requests: FormulaRequest[] = [];
  terminate = vi.fn();
  private book: FormulaBook | null = null;

  constructor() {
    FakeWorker.started.push(this);
  }
  postMessage(request: FormulaRequest) {
    this.requests.push(request);
  }
  answer() {
    const request = this.requests.at(-1) as FormulaRequest;
    if ("edits" in request) {
      this.onmessage?.({ data: this.book?.change(request.edits) ?? null });
      return;
    }
    this.book = new FormulaBook(request.workbook);
    const { sheets } = request.workbook;
    this.onmessage?.({
      data: new Map(sheets.map(({ id }) => [id, new Map(this.book?.results(id))])),
    });
  }
}
