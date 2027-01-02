import { describe, expect, it } from "vitest";

import { DEFAULT_COLS, DEFAULT_ROWS, MAX_COLS, MAX_ROWS } from "@/lib/spreadsheet/bounds";
import { parseSpreadsheetContent } from "@/lib/spreadsheet/content";
import fixture from "@/lib/spreadsheet/sheet-schema.fixture.json";

describe("parseSpreadsheetContent — junk", () => {
  it("produces a usable workbook from junk", () => {
    for (const junk of [null, undefined, 42, "nope", []]) {
      const out = parseSpreadsheetContent(junk);
      expect(out.sheets).toHaveLength(1);
      expect(out.sheets[0].dimensions).toEqual({ rows: DEFAULT_ROWS, cols: DEFAULT_COLS });
    }
  });
});

describe("parseSpreadsheetContent — v3", () => {
  it("keeps sheets, order, and per-sheet content", () => {
    const out = parseSpreadsheetContent({
      schema_version: 3,
      kind: "spreadsheet",
      sheets: [
        { id: "s1", name: "Summary", cells: { "0:0": "=Data!A1" } },
        { id: "sx", name: "Data", cells: { "0:0": 5 } },
      ],
    });
    expect(out.sheets.map((s) => s.name)).toEqual(["Summary", "Data"]);
    expect(out.sheets.map((s) => s.id)).toEqual(["s1", "sx"]);
    expect(out.sheets[0].cells).toEqual({ "0:0": "=Data!A1" });
  });

  it("de-duplicates names case-insensitively", () => {
    const out = parseSpreadsheetContent({
      schema_version: 3,
      sheets: [
        { id: "a", name: "Budget" },
        { id: "b", name: "BUDGET" },
      ],
    });
    expect(out.sheets.map((s) => s.name)).toEqual(["Budget", "BUDGET 2"]);
  });

  it("re-issues a duplicated id so two tabs never share one container", () => {
    const out = parseSpreadsheetContent({
      schema_version: 3,
      sheets: [
        { id: "same", name: "One" },
        { id: "same", name: "Two" },
      ],
    });
    expect(new Set(out.sheets.map((s) => s.id)).size).toBe(2);
  });

  it("names an unnamed sheet by position and repairs an unusable one", () => {
    const out = parseSpreadsheetContent({
      schema_version: 3,
      sheets: [{ id: "a" }, { id: "b", name: "  ///  " }],
    });
    expect(out.sheets.map((s) => s.name)).toEqual(["Sheet1", "Sheet2"]);
  });

  it("opens on one empty sheet when sheets is empty or not a list", () => {
    expect(parseSpreadsheetContent({ schema_version: 3, sheets: [] }).sheets).toHaveLength(1);
    const notAList = parseSpreadsheetContent({ sheets: {}, cells: { "0:0": "x" } });
    expect(notAList.sheets).toHaveLength(1);
    expect(notAList.sheets[0].cells).toEqual({});
  });

  it("grows a sheet's canvas to cover its furthest cell", () => {
    const out = parseSpreadsheetContent({
      schema_version: 3,
      sheets: [{ id: "a", name: "Big", cells: { "499:2": "far" } }],
    });
    expect(out.sheets[0].dimensions.rows).toBe(500);
  });

  it("drops non-scalar cells and canonicalizes leading-zero keys", () => {
    const out = parseSpreadsheetContent({
      schema_version: 3,
      sheets: [{ id: "a", name: "S", cells: { "01:02": "x", "0:0": { nested: 1 }, "1:1": "" } }],
    });
    expect(out.sheets[0].cells).toEqual({ "1:2": "x" });
  });

  it("gives a sheet without an id the same one every time", () => {
    const sheets = [{}, { id: "s3" }, { id: "no spaces" }, { id: "__proto__" }, { id: "s3" }];
    const ids = () => parseSpreadsheetContent({ sheets }).sheets.map((s) => s.id);
    expect(ids()).toEqual(["s1", "s3", "s3_1", "__proto__", "s5"]);
    expect(ids()).toEqual(ids());
  });

  it("shows the first sheet of a workbook with every sheet hidden", () => {
    const { sheets } = parseSpreadsheetContent({ sheets: [{ hidden: true }, { hidden: true }] });
    expect(sheets.map((s) => s.hidden)).toEqual([undefined, true]);
  });
});

/** One sheet of a workbook, parsed. */
const sheet = (fields: Record<string, unknown>) =>
  parseSpreadsheetContent({ sheets: [fields] }).sheets[0];

const LARGE = "9".repeat(400);

describe("parseSpreadsheetContent — what a sheet holds", () => {
  it("keeps whole merged blocks inside the grid, the first of any overlap", () => {
    const { merges } = sheet({
      merges: {
        "0:0": { rows: 2, cols: 2 },
        // Overlaps the block above, which comes first.
        "1:1": { rows: 2, cols: 2 },
        "00:5": { rows: 1, cols: 3 },
        // One cell is no merge; nor is a block past the grid's edge.
        "4:4": { rows: 1, cols: 1 },
        "9:999": { rows: 1, cols: 2 },
        "99999:0": { rows: 2, cols: 1 },
        "7:0": { rows: true, cols: 2 },
        "8:0": { rows: 2 },
        bad: { rows: 2, cols: 2 },
        // Starts below the first block, beside the overlap that was dropped.
        "2:0": { rows: 1, cols: 2 },
        "3:2": { rows: 2, cols: 1 },
      },
    });
    expect(merges).toEqual({
      "0:0": { rows: 2, cols: 2 },
      "0:5": { rows: 1, cols: 3 },
      "2:0": { rows: 1, cols: 2 },
      "3:2": { rows: 2, cols: 1 },
    });
  });

  it("keeps a cached value for a formula alone, blank text too", () => {
    const { cached } = sheet({
      cells: { "0:0": "=NOSUCH()", "0:1": 3, "0:2": "'=1+1", "1:0": "=A1", "1:1": "=B1" },
      cached: {
        "0:0": "hit",
        "0:1": 3,
        "0:2": 2,
        "01:0": true,
        "1:1": "",
        "2:0": 1,
        "9:9": [1],
      },
    });
    expect(cached).toEqual({ "0:0": "hit", "1:0": true, "1:1": "" });
  });

  it("holds nothing where there is nothing to hold", () => {
    const kept = Object.keys(sheet({ merges: {}, cached: { "0:0": 1 }, tables: {}, extra: 1 }));
    expect(kept.sort()).toEqual(
      ["cellStyles", "cells", "columns", "dimensions", "frozen", "id", "name", "rows"].sort()
    );
  });

  it("takes the size of the grid from whole numbers, up to its edge", () => {
    expect(sheet({ dimensions: { rows: 120.5, cols: true } }).dimensions).toEqual({
      rows: DEFAULT_ROWS,
      cols: DEFAULT_COLS,
    });
    expect(sheet({ dimensions: { rows: 1e9, cols: 1e9 } }).dimensions).toEqual({
      rows: MAX_ROWS,
      cols: MAX_COLS,
    });
  });

  it("keeps a table's style only where it is ours or the workbook's", () => {
    const table = { rows: 2, cols: 2 };
    const { sheets, tableStyles } = parseSpreadsheetContent({
      tableStyles: { Mine: { whole: { bold: true } } },
      sheets: [
        {
          tables: {
            a: { ...table, cell: "0:0", style: "Mine" },
            b: { ...table, cell: "4:0", style: "header-gray" },
            c: { ...table, cell: "8:0", style: "no-such-style" },
          },
        },
      ],
    });
    expect(tableStyles).toEqual({ Mine: { whole: { bold: true } } });
    expect(Object.values(sheets[0].tables ?? {}).map(({ style }) => style)).toEqual([
      "Mine",
      "header-gray",
      undefined,
    ]);
  });

  it("keeps a widget once in the workbook, by its id and place", () => {
    const widget = { type: "stat", binding: { source: "query" }, anything: 1 };
    const at = { cell: "01:0", rows: 2, cols: 2, widget };
    const { sheets } = parseSpreadsheetContent({
      sheets: [
        {
          widgets: {
            w: at,
            "no spaces": at,
            off: { ...at, cell: "99999:0" },
            bare: { ...at, widget: 1 },
          },
        },
        { widgets: { w: at } },
      ],
    });
    // What the widget itself holds is the server's to check, so all of it stays.
    expect(sheets.map(({ widgets }) => widgets)).toEqual([
      { w: { ...at, cell: "1:0" } },
      undefined,
    ]);
  });

  it("keeps an id or a name that objects have a use for", () => {
    const at = '{"cell": "0:0", "rows": 1, "cols": 1, "color": "red"}';
    const placed = `{"__proto__": ${at}, "constructor": ${at.replace("0:0", "5:0")}}`;
    const look = '{"whole": {"bold": true}}';
    const { sheets, tableStyles } = parseSpreadsheetContent(
      JSON.parse(`{
        "tableStyles": {"__proto__": ${look}, "constructor": ${look}},
        "sheets": [{"tables": ${placed}, "dataBars": ${placed}}]
      }`)
    );
    for (const held of [tableStyles, sheets[0].tables, sheets[0].dataBars]) {
      expect(Object.keys(held ?? {})).toEqual(["__proto__", "constructor"]);
      expect(Object.getPrototypeOf(held)).toBe(Object.prototype);
    }
  });
});

describe("parseSpreadsheetContent — what is refused", () => {
  const refuse = () => {
    throw new Error("refused");
  };

  it("saves a small grid as small, and every widget that may be valid", () => {
    const widget = { type: "stat", binding: {} };
    const widgets = Object.fromEntries(
      Array.from({ length: 1_001 }, (_, n) => [`w${n}`, { cell: "0:0", rows: 1, cols: 1, widget }])
    );
    const content = {
      sheets: [
        { dimensions: { rows: 3, cols: 2 }, frozen: { rows: 7, cols: 1 }, widgets },
        { widgets: { w0: widgets.w0 } },
      ],
    };
    const read = (sheets: ReturnType<typeof parseSpreadsheetContent>["sheets"]) =>
      sheets.map(({ dimensions, frozen, widgets = {} }) => [
        dimensions.rows,
        dimensions.cols,
        frozen.rows,
        Object.keys(widgets).length,
      ]);
    expect(read(parseSpreadsheetContent(content, refuse).sheets)).toEqual([
      [3, 2, 3, 1_000],
      [DEFAULT_ROWS, DEFAULT_COLS, 0, 1],
    ]);
    // To be edited in, it has the usual size, and the widgets a workbook may have.
    expect(read(parseSpreadsheetContent(content).sheets)).toEqual([
      [DEFAULT_ROWS, DEFAULT_COLS, 7, 50],
      [DEFAULT_ROWS, DEFAULT_COLS, 0, 0],
    ]);
  });

  const cells = (held: Record<string, unknown>) => ({ sheets: [{ cells: held }] });

  it.each<[string, unknown]>([
    ["another version", { schema_version: 2, sheets: [] }],
    ["a version that is no number", { schema_version: true }],
    ["a version of nothing", { schema_version: null }],
    ["cells beside the sheets, with no sheets", { schema_version: 3, cells: {} }],
    ["sheets that are no list", { sheets: {} }],
    ["sheets of nothing", { sheets: null }],
    ["a sheet that is a list", { sheets: [[]] }],
    ["cells that are a list", { sheets: [{ cells: [] }] }],
    ["formatting that is a list", { sheets: [{ columns: [] }] }],
    ["merged blocks of nothing", { sheets: [{ merges: null }] }],
    ["a cell that holds more than a value", cells({ "0:0": { nested: 1 } })],
    ["a number that is none", cells({ "0:0": Number.POSITIVE_INFINITY })],
    ["a cell that is nowhere", cells({ A1: 1 })],
    ["a cell past the grid", cells({ "100000:0": 1 })],
    ["a cell past any number", cells({ [`${LARGE}:0`]: 1 })],
  ])("%s", (_, content) => {
    expect(() => parseSpreadsheetContent(content, refuse)).toThrow("refused");
    // The browser shows what it can of it.
    expect(parseSpreadsheetContent(content).sheets[0].cells).toEqual({});
  });

  it.each<[string, unknown]>([
    ["no content", null],
    ["a list", []],
    ["a workbook of nothing", {}],
    ["a sheet of nothing", { schema_version: 3, kind: "spreadsheet", sheets: [null] }],
    ["an empty cell", cells({ "0:0": null, "1:0": "" })],
    [
      "malformed looks",
      {
        tableStyles: [],
        sheets: [{ frozen: [], columns: { x: 1, [LARGE]: {} }, filterPanels: [], dataBars: 1 }],
      },
    ],
  ])("but not %s", (_, content) => {
    expect(parseSpreadsheetContent(content, refuse)).toEqual(parseSpreadsheetContent(null));
  });
});

describe("schema fixture — nothing the model defines is dropped", () => {
  /** Every leaf in a value, as a dotted path, with data-keyed maps
   *  generalised so ``columns.0.width`` and ``columns.7.width`` are one
   *  path rather than two. */
  const leafPaths = (value: unknown, prefix = "", out = new Set<string>()): Set<string> => {
    if (value === null || typeof value !== "object") {
      if (prefix) out.add(prefix);
      return out;
    }
    for (const [key, child] of Object.entries(value as Record<string, unknown>)) {
      const segment = /^\d+(:\d+)?$/.test(key) ? "*" : key;
      leafPaths(child, prefix ? `${prefix}.${segment}` : segment, out);
    }
    return out;
  };

  it("round-trips every field in sheet-schema.fixture.json", () => {
    const out = parseSpreadsheetContent({
      schema_version: 3,
      kind: "spreadsheet",
      // The fixture sheet is hidden, and a workbook with nothing on show
      // has its first sheet revealed — so it needs a companion to stay
      // hidden and prove the flag survives.
      sheets: [{ id: "visible", name: "Visible" }, fixture.sheet],
    });
    const kept = leafPaths(out.sheets[1]);
    expect([...leafPaths(fixture.sheet)].filter((path) => !kept.has(path))).toEqual([]);
  });
});
