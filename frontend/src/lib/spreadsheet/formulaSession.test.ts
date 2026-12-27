import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { CellValue } from "./coords";
import type { EvaluatorWorkbook } from "./formula";
import { FakeWorker, startEngineForTests } from "./formula-engine.testing";
import { FormulaSession, type SheetResults } from "./formulaSession";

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

  it("send the workbook again when cells are merged", () => {
    const { session, shown } = open();
    const before = workbook({ "0:0": "=SEQUENCE(2)" });
    session.sync(before);
    const [worker] = FakeWorker.started;
    worker.answer();
    expect(shown("1:0")?.value).toBe(2);
    const merges = { "0:0": { rows: 2, cols: 1 } };
    session.sync({ ...before, sheets: [{ ...before.sheets[0], merges }] });
    worker.answer();
    expect(shown("0:0")?.error).toBe("#SPILL!");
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
