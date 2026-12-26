import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { CellValue } from "./coords";
import { type EvaluatorWorkbook, FormulaBook } from "./formula";
import type { FormulaReply, FormulaRequest } from "./formula.worker";
import { startEngineForTests } from "./formula-engine.testing";
import { FormulaSession, type SheetResults } from "./formulaSession";

/** A worker that answers when told to, with the real engine. */
class FakeWorker {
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

const workbook = (cells: Record<string, CellValue>, name = "Sheet1"): EvaluatorWorkbook => ({
  sheets: [{ id: "s1", name, cells: new Map(Object.entries(cells)) }],
  activeSheetId: "s1",
});

beforeAll(startEngineForTests);
beforeEach(() => {
  FakeWorker.started = [];
  vi.stubGlobal("Worker", FakeWorker);
});
afterEach(() => vi.useRealTimers());

const open = () => {
  let latest: SheetResults | null = null;
  const session = new FormulaSession((results) => {
    latest = results;
  });
  return { session, shown: (key: string) => latest?.get("s1")?.get(key), any: () => latest };
};

describe("an open spreadsheet's formulas", () => {
  it("start no worker while there are none", () => {
    const { session, any } = open();
    session.sync(workbook({ "0:0": 1 }));
    expect(FakeWorker.started).toHaveLength(0);
    expect(any()).not.toBeNull();
  });

  it("send the workbook once, then the cells that changed", () => {
    const { session, shown } = open();
    session.sync(workbook({ "0:0": 1, "1:0": "=A1*2" }));
    const [worker] = FakeWorker.started;
    worker.answer();
    expect(shown("1:0")?.value).toBe(2);

    // Two edits while it works: only the latest waits.
    session.sync(workbook({ "0:0": 2, "1:0": "=A1*2" }));
    session.sync(workbook({ "0:0": 3, "1:0": "=A1*2" }));
    session.sync(workbook({ "0:0": 4, "1:0": "=A1*2" }));
    worker.answer();
    worker.answer();
    expect(worker.requests.slice(1)).toEqual([
      { edits: [["s1", [["0:0", 2, undefined]]]] },
      { edits: [["s1", [["0:0", 4, undefined]]]] },
    ]);
    expect(shown("1:0")?.value).toBe(8);
  });

  it("send the workbook again when a sheet is renamed", () => {
    const { session } = open();
    session.sync(workbook({ "0:0": "=1" }));
    const [worker] = FakeWorker.started;
    worker.answer();
    session.sync(workbook({ "0:0": "=1" }, "Renamed"));
    expect(worker.requests[1]).toHaveProperty("workbook");
  });

  it("show #ERROR! when the worker is stuck, and start again on the next edit", () => {
    vi.useFakeTimers();
    const { session, shown } = open();
    session.sync(workbook({ "0:0": "=1" }));
    vi.advanceTimersByTime(60_000);
    expect(FakeWorker.started[0].terminate).toHaveBeenCalled();
    expect(shown("0:0")?.error).toBe("#ERROR!");
    session.sync(workbook({ "0:0": "=2" }));
    FakeWorker.started[1].answer();
    expect(shown("0:0")?.value).toBe(2);
  });
});
