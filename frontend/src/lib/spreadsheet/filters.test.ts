import { describe, expect, it } from "vitest";

import { barCss, drawnBars, sanitizeDataBars } from "./dataBars";
import { type ColumnFilter, filteredRows, sanitizeFilters } from "./filters";

const body = { r1: 1, r2: 5, c1: 0, c2: 0 };
const column = [null, "Tea", "teapot", 3, "", 10];
const hiddenBy = (filter: ColumnFilter) => filteredRows(body, { 0: filter }, (row) => column[row]);

describe("a column's filter", () => {
  it.each<[string, ColumnFilter, number[]]>([
    ["values, whatever their case", { values: ["TEA", 3] }, [2, 4, 5]],
    ["blanks", { values: [], blanks: true }, [1, 2, 3, 5]],
    ["text it begins with", { conditions: [{ test: "beginsWith", value: "tea" }] }, [3, 4, 5]],
    ["numbers, and no text", { conditions: [{ test: "greater", value: 2 }] }, [1, 2, 4]],
    [
      "both of two tests",
      {
        conditions: [
          { test: "greater", value: 2 },
          { test: "less", value: 10 },
        ],
      },
      [1, 2, 4, 5],
    ],
    [
      "either of two tests",
      {
        conditions: [
          { test: "equals", value: "tea" },
          { test: "equals", value: 10 },
        ],
        any: true,
      },
      [2, 3, 4],
    ],
  ])("shows %s", (_, filter, hidden) => {
    expect(hiddenBy(filter)).toEqual(hidden);
  });

  it("is dropped where it says nothing or its column is gone", () => {
    const tea = { values: ["Tea", ""] };
    expect(
      sanitizeFilters(
        { 0: tea, 1: { conditions: [{ test: "like", value: 1 }] }, 2: tea, x: tea },
        2
      )
    ).toEqual({ 0: { values: ["Tea"] } });
  });
});

describe("data bars", () => {
  const bars = sanitizeDataBars({
    b1: { cell: "0:0", rows: 3, cols: 1, color: "#88cccc" },
    b2: { cell: "0:1", rows: 3, cols: 1, color: "red; }" },
  });

  it("start at zero and run to the cell's share of the largest", () => {
    expect(Object.keys(bars)).toEqual(["b1"]);
    const bar = drawnBars(bars, [
      ["0:0", 50],
      ["1:0", -50],
      ["2:0", "none"],
    ]);
    expect(bar(0, 0, 50)).toMatchObject({ from: 0.5, to: 1, color: "#88cccc" });
    expect(bar(1, 0, -50)).toMatchObject({ from: 0, to: 0.5 });
    expect(bar(2, 0, "none")).toBeNull();
    expect(barCss(bar(0, 0, 50) as never)).toContain("transparent 50%");
  });
});
