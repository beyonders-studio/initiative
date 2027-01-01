import { describe, expect, it } from "vitest";

import { type CellValue, keyOf } from "./coords";
import { type SortDirection, sortCellTexts, sortSheetByColumn } from "./sort";

/** Build a cell Map from a "r:c" -> value record for terse fixtures. */
const cellMap = (obj: Record<string, CellValue>): Map<string, CellValue> =>
  new Map(Object.entries(obj));

/** Column ``col`` top-to-bottom once the sheet is sorted by ``by``. */
const sorted = (
  obj: Record<string, CellValue>,
  col: number,
  options: { column?: number; direction?: SortDirection; startRow?: number } = {}
): CellValue[] | null => {
  const cells = cellMap(obj);
  const order = sortSheetByColumn(cells, {}, {}, { column: 0, direction: "asc", ...options });
  if (!order) return null;
  const start = options.startRow ?? 0;
  return [
    ...Array.from({ length: start }, (_, r) => cells.get(keyOf(r, col)) ?? null),
    ...order.map((r) => cells.get(keyOf(r, col)) ?? null),
  ];
};

describe("sortSheetByColumn", () => {
  it("sorts numbers ascending and keeps other columns aligned", () => {
    const cells = { "0:0": 3, "0:1": "c", "1:0": 1, "1:1": "a", "2:0": 2, "2:1": "b" };
    expect(sorted(cells, 0)).toEqual([1, 2, 3]);
    expect(sorted(cells, 1)).toEqual(["a", "b", "c"]);
    expect(sorted(cells, 0, { direction: "desc" })).toEqual([3, 2, 1]);
  });

  it("orders text naturally and case-insensitively, after numbers and before booleans", () => {
    expect(sorted({ "0:0": "item10", "1:0": "item2", "2:0": "Item1" }, 0)).toEqual([
      "Item1",
      "item2",
      "item10",
    ]);
    expect(sorted({ "0:0": true, "1:0": "x", "2:0": 5 }, 0)).toEqual([5, "x", true]);
  });

  it("always sinks blanks to the bottom, even descending, and is stable", () => {
    const cells = { "0:0": 2, "1:0": null, "2:0": 1, "3:0": "" };
    expect(sorted(cells, 0)).toEqual([1, 2, null, ""]);
    expect(sorted(cells, 0, { direction: "desc" })).toEqual([2, 1, null, ""]);
    const ties = { "0:0": 1, "0:1": "first", "1:0": 1, "1:1": "second", "2:0": 1, "2:1": "third" };
    expect(sorted({ ...ties, "3:0": 0 }, 1)).toEqual([null, "first", "second", "third"]);
  });

  it("leaves rows above startRow where they are", () => {
    const cells = { "0:0": "Header", "1:0": 3, "2:0": 1, "3:0": 2 };
    expect(sorted(cells, 0, { startRow: 1 })).toEqual(["Header", 1, 2, 3]);
  });

  it("leaves rows below endRow where they are", () => {
    const order = sortSheetByColumn(
      cellMap({ "0:0": 3, "1:0": 1, "2:0": 2, "3:0": 0 }),
      {},
      {},
      { column: 0, direction: "asc", endRow: 2 }
    );
    expect(order).toEqual([1, 2, 0]);
  });

  it("takes rows that only hold formatting into the band", () => {
    const order = sortSheetByColumn(
      cellMap({ "0:0": 2, "1:0": 1 }),
      {},
      { "3": { height: 50 } },
      {
        column: 0,
        direction: "asc",
      }
    );
    expect(order).toEqual([1, 0, 2, 3]);
  });

  it("changes nothing when already sorted, or empty", () => {
    expect(sorted({ "0:0": 1, "1:0": 2, "2:0": 3 }, 0)).toBeNull();
    expect(sorted({}, 0)).toBeNull();
  });

  it("sorts by a non-zero column", () => {
    const cells = { "0:0": "a", "0:1": 3, "1:0": "b", "1:1": 1, "2:0": "c", "2:1": 2 };
    expect(sorted(cells, 1, { column: 1 })).toEqual([1, 2, 3]);
    expect(sorted(cells, 0, { column: 1 })).toEqual(["b", "c", "a"]);
  });
});

describe("sortCellTexts", () => {
  const texts = ["10", "", "-2", "b", "1,000", "0x10", "1.2", "-10", "1.11", "$5", "12%"];
  const order = (descending: boolean) =>
    sortCellTexts(texts, descending).map((index) => texts[index]);

  it("reads the text as typed into a sheet: numbers by value, then text, blanks last", () => {
    expect(order(false)).toEqual([
      "-10",
      "-2",
      "12%",
      "1.11",
      "1.2",
      "$5",
      "10",
      "1,000",
      "0x10",
      "b",
      "",
    ]);
    expect(order(true)).toEqual([
      "b",
      "0x10",
      "1,000",
      "10",
      "$5",
      "1.2",
      "1.11",
      "12%",
      "-2",
      "-10",
      "",
    ]);
  });
});
