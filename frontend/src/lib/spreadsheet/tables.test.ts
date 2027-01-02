import { describe, expect, it } from "vitest";

import type { CellValue } from "./coords";
import {
  grownTables,
  nameTables,
  regionAround,
  sanitizeTables,
  sortedTable,
  tableAt,
  tableLooks,
} from "./tables";

const cellMap = (...keys: string[]) => new Map<string, CellValue>(keys.map((key) => [key, "x"]));
const range = (r1: number, c1: number, r2: number, c2: number) => ({ r1, c1, r2, c2 });
const format = { style: "header-gray", headerRow: true, rowStripes: true };

describe("sanitizeTables", () => {
  it("keeps the first of two that overlap, and only the parts that are on", () => {
    const table = { cell: "1:1", rows: 3, cols: 2, style: "header-gray", headerRow: true };
    expect(
      sanitizeTables({
        b: { ...table, cell: "2:2" },
        a: { ...table, totalRow: false, rowStripes: "yes", other: 1 },
        c: { ...table, cell: "4:1", style: "no-such-style" },
        d: { ...table, cell: "9:9", rows: 0 },
      })
    ).toEqual({ a: table, c: { ...table, cell: "4:1", style: "no-such-style" } });
  });
});

describe("nameTables", () => {
  it("tells tables apart whatever the case of their names, and names the rest", () => {
    const named = (...names: (string | undefined)[]) => ({
      tables: Object.fromEntries(
        names.map((name, at) => [names.length - at, { cell: `${at}:0`, rows: 1, cols: 1, name }])
      ),
    });
    const { sheets } = nameTables([
      named("Sales", undefined, "SALES"),
      named("sales", "Table1", undefined),
    ]);
    // The ids count down the sheet, and come out of an object counting up.
    expect(
      sheets.map(({ tables }) =>
        Object.values(tables)
          .map(({ name }) => name)
          .reverse()
      )
    ).toEqual([
      ["Sales", "Table2", "SALES_2"],
      ["sales_3", "Table1", "Table3"],
    ]);
  });
});

describe("tableLooks", () => {
  const tables = { t: tableAt(range(1, 1, 5, 2), format) };

  it("draws nothing outside a table, and stripes the rows under its header", () => {
    const look = tableLooks(tables, {});
    expect(look(0, 1)).toBeUndefined();
    expect(look(2, 1)?.fill).toBeDefined();
    expect(look(3, 1)?.fill).toBeUndefined();
    expect(look(4, 1)?.fill).toBe(look(2, 1)?.fill);
  });

  it("leaves hidden rows out of the stripes", () => {
    const look = tableLooks(tables, { "3": { hidden: true } });
    expect(look(4, 1)?.fill).toBeUndefined();
    expect(look(5, 1)?.fill).toBe(look(2, 1)?.fill);
  });

  it("draws the line between two cells once", () => {
    const look = tableLooks(tables, {});
    expect(look(2, 1)?.border?.bottom).toBeDefined();
    expect(look(3, 1)?.border?.top).toBeUndefined();
    expect(look(1, 1)?.border?.top).toBeDefined();
  });
});

describe("regionAround", () => {
  it("takes the filled block round a cell, up to the empty lines", () => {
    const cells = cellMap("1:1", "1:2", "2:1", "3:3", "5:1", "1:5");
    expect(regionAround(cells, 2, 2)).toEqual(range(1, 1, 3, 3));
    expect(regionAround(cells, 8, 8)).toEqual(range(8, 8, 8, 8));
  });
});

describe("grownTables", () => {
  const tables = { t: tableAt(range(0, 0, 2, 1), format) };

  it("takes in the empty rows right under a table as they are filled", () => {
    expect(grownTables(tables, cellMap("0:0"), ["3:0", "4:1", "6:0"])).toEqual([
      ["t", range(0, 0, 4, 1)],
    ]);
  });

  it("leaves a row with something in it, one beside the table, and one under a total", () => {
    expect(grownTables(tables, cellMap("3:1"), ["3:0"])).toEqual([]);
    expect(grownTables(tables, cellMap(), ["3:2"])).toEqual([]);
    const total = { t: { ...tables.t, totalRow: true } };
    expect(grownTables(total, cellMap(), ["3:0"])).toEqual([]);
  });
});

describe("sortedTable", () => {
  const table = { ...tableAt(range(0, 0, 4, 1), format), totalRow: true };
  const cells = new Map<string, CellValue>([
    ["0:0", "Name"],
    ["1:0", "c"],
    ["1:1", "=A2"],
    ["1:2", "beside"],
    ["2:0", "b"],
    ["3:0", "a"],
    ["4:0", "Total"],
  ]);
  const red = { style: { color: "#ff0000" } };

  it("moves its own cells and their formats, between its header and its total", () => {
    const sorted = sortedTable(table, cells, { "1:0": red }, {}, 0, "asc");
    expect(Object.fromEntries(sorted?.cells ?? [])).toEqual({
      "1:0": "a",
      "1:1": null,
      "3:0": "c",
      "3:1": "=A4",
    });
    expect(Object.fromEntries(sorted?.formats ?? [])).toMatchObject({
      "1:0": undefined,
      "3:0": red,
    });
    expect(sortedTable(table, cells, {}, {}, 0, "desc")).toBeNull();
  });

  it("leaves a hidden row where it is", () => {
    const sorted = sortedTable(table, cells, {}, { "3": { hidden: true } }, 0, "asc");
    expect(sorted?.cells.map(([key]) => key)).toEqual(["1:0", "1:1", "2:0", "2:1"]);
  });
});
