import { describe, expect, it } from "vitest";
import * as Y from "yjs";

import { createYjsUndoManager } from "@/hooks/useYjsHistory";
import { MAX_COLS } from "@/lib/spreadsheet/bounds";
import { parseSpreadsheetContent, type SheetWidget } from "@/lib/spreadsheet/content";

import { SPREADSHEET_ORIGINS, UNDOABLE_SPREADSHEET_ORIGINS } from "./origins";
import {
  copySheet,
  deleteLines,
  ensureSheetContainer,
  ensureWorkbook,
  followMovedCells,
  insertLines,
  isWidgetKey,
  META_NAME,
  readSheetOrder,
  readSheetView,
  renderContent,
  reorderLines,
  SHEET_CELLS,
  SHEET_META,
  sheetContainer,
  sheetPart,
  sheetsRoot,
  workbookFormulas,
  writeCells,
  writeFrozen,
  writeMerge,
  writeTable,
  writeWidget,
  writeWorkbook,
  Y_SHEETS_KEY,
} from "./workbookDoc";

const { EDIT, STRUCTURE, TABLE, WIDGET } = SPREADSHEET_ORIGINS;

const storedCells = (doc: Y.Doc, id = "s1"): Record<string, unknown> =>
  (sheetPart(sheetContainer(doc, id), SHEET_CELLS)?.toJSON() ?? {}) as Record<string, unknown>;

const view = (doc: Y.Doc, id = "s1") => readSheetView(doc, id, workbookFormulas(doc)(id));
const cells = (doc: Y.Doc, id = "s1") => Object.fromEntries(view(doc, id).cells);

/** A workbook seeded from content, as the editor seeds one. */
const seeded = (sheets: unknown[]) => {
  const doc = new Y.Doc();
  ensureWorkbook(doc, parseSpreadsheetContent({ sheets }));
  return doc;
};

/** Each doc's changes into the other, the way peers sync. */
const sync = (a: Y.Doc, b: Y.Doc) => {
  Y.applyUpdate(a, Y.encodeStateAsUpdate(b));
  Y.applyUpdate(b, Y.encodeStateAsUpdate(a));
};

/** Two peers holding the same workbook. */
const peers = (sheets: unknown[]) => {
  const a = seeded(sheets);
  const b = new Y.Doc();
  Y.applyUpdate(b, Y.encodeStateAsUpdate(a));
  return [a, b] as const;
};

describe("ensureWorkbook", () => {
  it("seeds every sheet of the parsed content, in order, and reads back as it", () => {
    const content = parseSpreadsheetContent({
      schema_version: 3,
      sheets: [
        {
          id: "s1",
          name: "Summary",
          cells: { "0:0": "=Data!A1*2", "2:1": "x" },
          frozen: { rows: 1, cols: 0 },
          merges: { "2:1": { rows: 2, cols: 2 } },
        },
        { id: "sx", name: "Data", cells: { "0:0": 5 }, rows: { "3": { height: 40 } } },
      ],
    });
    const doc = new Y.Doc();
    ensureWorkbook(doc, content);
    expect(readSheetOrder(doc)).toEqual([
      { id: "s1", name: "Summary" },
      { id: "sx", name: "Data" },
    ]);
    // The formula is kept by id, and shown in A1.
    expect(String(storedCells(doc)["0:0"])).toContain("`sx!");
    expect(renderContent(doc)).toEqual(content);
  });

  it("is a no-op once the doc already has a workbook", () => {
    const doc = seeded([{ cells: { "0:0": "first" } }]);
    writeCells(doc, "s1", [["0:0", "edited"]], EDIT);
    ensureWorkbook(doc, parseSpreadsheetContent({ sheets: [{ cells: { "0:0": "first" } }] }));
    expect(cells(doc)).toEqual({ "0:0": "edited" });
  });

  it("converges when two peers seed the same empty doc concurrently", () => {
    // Both clients see an empty doc and seed it before syncing. The fixed
    // first-sheet id is what keeps this from producing two sheets.
    const a = seeded([{ cells: { "0:0": "=B1", "0:1": "hello" } }]);
    const b = seeded([{ cells: { "0:0": "=B1", "0:1": "hello" } }]);
    sync(a, b);
    expect(readSheetOrder(a)).toHaveLength(1);
    expect(cells(b)).toEqual({ "0:0": "=B1", "0:1": "hello" });
  });

  it("converts a document from before ids, keeping what it held", () => {
    // The layout before: positions as keys, A1 formulas, a frozen count.
    const doc = new Y.Doc();
    doc.transact(() => {
      const container = ensureSheetContainer(doc, "s1");
      sheetPart(container, SHEET_META)?.set(META_NAME, "Sheet1");
      sheetPart(container, SHEET_META)?.set("frozenRows", 1);
      sheetPart(container, SHEET_CELLS)?.set("0:0", "=SUM(B1:B3)");
      sheetPart(container, SHEET_CELLS)?.set("2:1", 4);
    });
    ensureWorkbook(doc, parseSpreadsheetContent({}));
    expect(String(storedCells(doc)["0:0"])).toContain("`");
    expect(cells(doc)).toEqual({ "0:0": "=SUM(B1:B3)", "2:1": 4 });
    expect(view(doc).formatting.frozen.rows).toBe(1);
    // From then on, an insert moves the formula's references with it.
    insertLines(doc, "s1", "row", 1, 1, STRUCTURE);
    expect(cells(doc)).toEqual({ "0:0": "=SUM(B1:B4)", "3:1": 4 });
  });
});

describe("rows and columns by id", () => {
  it("lands a collaborator's typing in its row while another inserts above it", () => {
    const [a, b] = peers([{ cells: { "5:0": "five" } }]);
    insertLines(a, "s1", "row", 0, 2, STRUCTURE);
    writeCells(b, "s1", [["5:1", "typed beside five"]], EDIT);
    sync(a, b);
    expect(cells(a)).toEqual({ "7:0": "five", "7:1": "typed beside five" });
    expect(cells(b)).toEqual(cells(a));
  });

  it("keeps both rows when two people insert at the same spot at once", () => {
    const [a, b] = peers([{ cells: { "0:0": "top", "1:0": "bottom" } }]);
    insertLines(a, "s1", "row", 1, 1, STRUCTURE);
    writeCells(a, "s1", [["1:0", "from a"]], EDIT);
    insertLines(b, "s1", "row", 1, 1, STRUCTURE);
    writeCells(b, "s1", [["1:0", "from b"]], EDIT);
    sync(a, b);
    const values = Object.values(cells(a));
    expect(values).toHaveLength(4);
    expect(cells(a)["0:0"]).toBe("top");
    expect(cells(a)["3:0"]).toBe("bottom");
    expect(cells(b)).toEqual(cells(a));
  });

  it("writes one entry for an insert, however large the sheet", () => {
    const big: Record<string, number> = {};
    for (let r = 0; r < 2000; r++) big[`${r}:0`] = r;
    const doc = seeded([{ cells: big }]);
    let size = 0;
    doc.on("update", (update: Uint8Array) => {
      size += update.length;
    });
    insertLines(doc, "s1", "row", 0, 1, STRUCTURE);
    expect(size).toBeLessThan(200);
  });

  it("deletes a row's cells with it, and undo brings both back", () => {
    const doc = seeded([{ cells: { "0:0": "a", "1:0": "b", "2:0": "=A2&A3" } }]);
    const um = createYjsUndoManager(doc, {
      getScope: (d) => [d.getMap(Y_SHEETS_KEY)],
      trackedOrigins: UNDOABLE_SPREADSHEET_ORIGINS,
    });
    deleteLines(doc, "s1", "row", 1, 1, STRUCTURE);
    expect(cells(doc)).toEqual({ "0:0": "a", "1:0": "=#REF!&A2" });
    um?.undo();
    expect(cells(doc)).toEqual({ "0:0": "a", "1:0": "b", "2:0": "=A2&A3" });
  });

  it("only takes back your own change on undo", () => {
    const [a, b] = peers([{ cells: { "0:0": "a" } }]);
    const um = createYjsUndoManager(a, {
      getScope: (d) => [d.getMap(Y_SHEETS_KEY)],
      trackedOrigins: UNDOABLE_SPREADSHEET_ORIGINS,
    });
    insertLines(a, "s1", "row", 0, 1, STRUCTURE);
    writeCells(b, "s1", [["3:0", "theirs"]], EDIT);
    sync(a, b);
    um?.undo();
    expect(cells(a)).toEqual({ "0:0": "a", "3:0": "theirs" });
  });

  it("sorts by moving rows, so a formula keeps reading its own row", () => {
    const doc = seeded([
      {
        cells: { "0:0": 3, "0:1": "=A1*2", "1:0": 1, "1:1": "=A2*2", "2:0": 2, "2:1": "=A3*2" },
      },
    ]);
    reorderLines(doc, "s1", "row", [1, 2, 0], SPREADSHEET_ORIGINS.SORT);
    expect(cells(doc)).toEqual({
      "0:0": 1,
      "0:1": "=A1*2",
      "1:0": 2,
      "1:1": "=A2*2",
      "2:0": 3,
      "2:1": "=A3*2",
    });
  });

  it("grows a frozen band when a row is inserted inside it, and merged blocks too", () => {
    const doc = seeded([{ cells: {} }]);
    writeFrozen(doc, "s1", { rows: 2, cols: 0 }, EDIT);
    writeMerge(doc, "s1", { r1: 0, c1: 0, r2: 2, c2: 1 }, true, EDIT);
    insertLines(doc, "s1", "row", 1, 1, STRUCTURE);
    expect(view(doc).formatting.frozen.rows).toBe(3);
    expect(view(doc).merges).toEqual({ "0:0": { rows: 4, cols: 2 } });
    deleteLines(doc, "s1", "row", 3, 1, STRUCTURE);
    expect(view(doc).merges).toEqual({ "0:0": { rows: 3, cols: 2 } });
    // Its top row gone, it is still the block on screen, and unmerges.
    deleteLines(doc, "s1", "row", 0, 1, STRUCTURE);
    expect(view(doc).merges).toEqual({ "0:0": { rows: 2, cols: 2 } });
    writeMerge(doc, "s1", { r1: 0, c1: 0, r2: 1, c2: 1 }, false, EDIT);
    expect(view(doc).merges).toEqual({});
    // Unmerging a range takes every block it overlaps, wherever it starts.
    writeMerge(doc, "s1", { r1: 0, c1: 1, r2: 1, c2: 2 }, true, EDIT);
    writeMerge(doc, "s1", { r1: 1, c1: 0, r2: 1, c2: 1 }, false, EDIT);
    expect(view(doc).merges).toEqual({});
  });

  it("keeps a cell two inserts at once pushed past the last column", () => {
    const [a, b] = peers([{ cells: { [`0:${MAX_COLS - 2}`]: "edge" } }]);
    insertLines(a, "s1", "col", 0, 1, STRUCTURE);
    insertLines(b, "s1", "col", 0, 1, STRUCTURE);
    sync(a, b);
    expect(cells(a)).toEqual({});
    // Everyone gone, the room writes the workbook as it reads.
    writeWorkbook(a, renderContent(a).sheets, { replace: true });
    deleteLines(a, "s1", "col", 0, 1, STRUCTURE);
    expect(cells(a)).toEqual({ [`0:${MAX_COLS - 1}`]: "edge" });
  });
});

describe("followMovedCells", () => {
  it("points every formula that read a cut block at where it landed", () => {
    const doc = seeded([
      { id: "s1", name: "Data", cells: { "0:0": 1, "1:0": "=A1*2" } },
      { id: "s2", name: "Report", cells: { "0:0": "=Data!A2+SUM(Data!A1:A2)+Data!A3" } },
    ]);
    // A1:A2 cut and pasted at C5, as the paste writes it.
    doc.transact(() => {
      writeCells(
        doc,
        "s1",
        [
          ["0:0", null],
          ["1:0", null],
          ["4:2", 1],
          ["5:2", "=A1*2"],
        ],
        EDIT
      );
      followMovedCells(
        doc,
        { sheetId: "s1", range: { r1: 0, c1: 0, r2: 1, c2: 0 } },
        {
          sheetId: "s1",
          row: 4,
          col: 2,
        }
      );
    });
    expect(cells(doc)).toEqual({ "4:2": 1, "5:2": "=C5*2" });
    expect(cells(doc, "s2")).toEqual({ "0:0": "=Data!C6+SUM(Data!C5:C6)+Data!A3" });
  });
});

describe("reading what browsers wrote", () => {
  it("drops entries no client should have written, and bounds the rest", () => {
    const doc = seeded([{ cells: { "0:0": "kept" } }]);
    doc.transact(() => {
      const container = sheetContainer(doc, "s1");
      sheetPart(container, SHEET_CELLS)?.set("not a key", "x");
      sheetPart(container, SHEET_CELLS)?.set("1:1", { nested: true });
      sheetPart(container, SHEET_META)?.set("rows", 1e9);
      sheetPart(container, SHEET_META)?.set("frozenRows", 50_000);
      sheetPart(container, "cellStyles")?.set("0:0", {
        format: { type: "fixed", decimals: 500 },
      });
    });
    const read = view(doc);
    expect(Object.fromEntries(read.cells)).toEqual({ "0:0": "kept" });
    expect(read.dimensions.rows).toBe(100_000);
    expect(read.formatting.frozen.rows).toBe(8);
    expect(read.formatting.cellStyles["0:0"]?.format).toEqual({ type: "fixed", decimals: 10 });
  });

  it("names two sheets given the same name at once apart, the same way everywhere", () => {
    const [a, b] = peers([{ name: "Sheet1" }]);
    for (const [doc, id] of [
      [a, "sA"],
      [b, "sB"],
    ] as const) {
      doc.transact(() => {
        ensureSheetContainer(doc, id);
        sheetPart(sheetContainer(doc, id), SHEET_META)?.set(META_NAME, "Sheet2");
        sheetPart(sheetContainer(doc, id), SHEET_META)?.set("order", 1);
      });
    }
    sync(a, b);
    expect(readSheetOrder(a).map((s) => s.name)).toEqual(["Sheet1", "Sheet2", "Sheet2 2"]);
    expect(readSheetOrder(b)).toEqual(readSheetOrder(a));
  });
});

describe("writeWorkbook", () => {
  it("writes only what differs, keeping the ids the document has", () => {
    const doc = seeded([{ cells: { "0:0": "a", "1:0": "=A1" } }]);
    insertLines(doc, "s1", "row", 0, 1, STRUCTURE);
    const before = Y.encodeStateVector(doc);
    const content = renderContent(doc);
    content.sheets[0].cells["2:0"] = '=A2&"!"';
    writeWorkbook(doc, content.sheets, { replace: true });
    const update = Y.encodeStateAsUpdate(doc, before);
    expect(update.length).toBeLessThan(150);
    expect(cells(doc)).toEqual({ "1:0": "a", "2:0": '=A2&"!"' });
    expect(sheetsRoot(doc).size).toBe(1);
  });
});

describe("widgets", () => {
  it("keep their id through saved content, and shrink with their cells", () => {
    const doc = seeded([{ cells: { "0:0": 1 } }]);
    const widget: SheetWidget["widget"] = { type: "stat", binding: { source: "query" } };
    writeWidget(doc, "s1", "w1", { range: { r1: 1, c1: 2, r2: 4, c2: 3 }, widget }, WIDGET);
    const placed = { cell: "1:2", rows: 4, cols: 2, widget };
    expect(renderContent(doc).sheets[0].widgets).toEqual({ w1: placed });
    expect(view(seeded(renderContent(doc).sheets)).widgets).toEqual({ w1: placed });

    // A save counts them, once it has checked each: the grid shows only so many.
    const crowded = seeded([{}]);
    for (let n = 0; n < 51; n++)
      writeWidget(
        crowded,
        "s1",
        `w${n}`,
        { range: { r1: 0, c1: 0, r2: 0, c2: 0 }, widget },
        WIDGET
      );
    expect(Object.keys(view(crowded).widgets)).toHaveLength(50);
    expect(Object.keys(renderContent(crowded).sheets[0].widgets ?? {})).toHaveLength(51);

    deleteLines(doc, "s1", "row", 2, 1, STRUCTURE);
    expect(view(doc).widgets).toEqual({ w1: { ...placed, rows: 3 } });
    // Once none of its cells is left, neither is it, nor in a copy of the sheet.
    deleteLines(doc, "s1", "row", 1, 3, STRUCTURE);
    expect(renderContent(doc).sheets[0].widgets).toBeUndefined();
    copySheet(doc, "s1", "s2");
    expect(view(doc, "s2").widgets).toEqual({});
    expect(Array.from(sheetContainer(doc, "s2")?.keys() ?? []).some(isWidgetKey)).toBe(false);
  });

  it("placed, moved and changed by two people at once, keep what each did", () => {
    const [a, b] = peers([{ cells: { "0:0": 1 } }]);
    const widget: SheetWidget["widget"] = { type: "stat", binding: { source: "query" } };
    writeWidget(a, "s1", "wa", { range: { r1: 0, c1: 2, r2: 1, c2: 3 }, widget }, WIDGET);
    writeWidget(b, "s1", "wb", { range: { r1: 4, c1: 2, r2: 5, c2: 3 }, widget }, WIDGET);
    sync(a, b);
    writeWidget(a, "s1", "wa", { range: { r1: 2, c1: 2, r2: 3, c2: 3 } }, WIDGET);
    writeWidget(b, "s1", "wa", { widget: { ...widget, title: "Open" } }, WIDGET);
    sync(a, b);

    const placed = { rows: 2, cols: 2, widget };
    expect(view(a).widgets).toEqual({
      wa: { ...placed, cell: "2:2", widget: { ...widget, title: "Open" } },
      wb: { ...placed, cell: "4:2" },
    });
    expect(view(b).widgets).toEqual(view(a).widgets);
  });
});

describe("tables", () => {
  const format = { style: "header-gray", headerRow: true };

  it("are kept, grow as rows are inserted in them, and go with their cells", () => {
    const doc = seeded([{ id: "s1", name: "One" }]);
    writeTable(doc, "s1", "t1", { range: { r1: 1, c1: 1, r2: 3, c2: 2 }, format }, TABLE);
    const table = { cell: "1:1", rows: 3, cols: 2, name: "Table1", ...format };
    expect(renderContent(doc).sheets[0].tables).toEqual({ t1: table });
    expect(view(seeded(renderContent(doc).sheets)).tables).toEqual({ t1: table });

    insertLines(doc, "s1", "row", 2, 2, STRUCTURE);
    expect(view(doc).tables).toEqual({ t1: { ...table, rows: 5 } });
    copySheet(doc, "s1", "s2");
    expect(Object.values(view(doc, "s2").tables)).toEqual([
      { ...table, rows: 5, name: "Table1_2" },
    ]);

    deleteLines(doc, "s1", "row", 1, 5, STRUCTURE);
    expect(view(doc).tables).toEqual({});
  });

  it("keep what two people change at once", () => {
    const [a, b] = peers([{ id: "s1", name: "One" }]);
    writeTable(a, "s1", "t1", { range: { r1: 0, c1: 0, r2: 3, c2: 2 }, format }, TABLE);
    sync(a, b);
    writeTable(a, "s1", "t1", { format: { rowStripes: true } }, TABLE);
    writeTable(b, "s1", "t1", { format: { headerRow: false } }, TABLE);
    sync(a, b);
    expect(view(a).tables).toEqual({
      t1: {
        cell: "0:0",
        rows: 4,
        cols: 3,
        name: "Table1",
        style: "header-gray",
        rowStripes: true,
      },
    });
    expect(view(b).tables).toEqual(view(a).tables);
  });

  const sales = (formula: string) =>
    seeded([
      {
        id: "s1",
        name: "One",
        cells: { "0:0": "Who", "0:1": "Amount", "1:0": "Ada", "1:1": 4, "4:0": formula },
        tables: {
          t1: {
            cell: "0:0",
            rows: 2,
            cols: 2,
            name: "Sales",
            ...format,
            filterButtons: true,
            filters: { 1: { values: ["4"] } },
          },
        },
        filterPanels: { p1: { cell: "0:3", rows: 4, cols: 2, table: "t1", column: 1 } },
        dataBars: { b1: { cell: "1:1", rows: 1, cols: 1, color: "#123456" } },
      },
    ]);
  const formulaOf = (doc: Y.Doc, sheet = "s1") => view(doc, sheet).cells.get("4:0");

  it("carry their names and headings into formulas", () => {
    const doc = sales("=SUM(Sales[Amount])");
    writeCells(doc, "s1", new Map([["0:1", "Paid"]]), "edit");
    expect(formulaOf(doc)).toBe("=SUM(Sales[Paid])");
    writeTable(doc, "s1", "t1", { format: { name: "Orders" } }, TABLE);
    expect(formulaOf(doc)).toBe("=SUM(Orders[Paid])");

    copySheet(doc, "s1", "s2");
    const [name] = Object.values(view(doc, "s2").tables).map((table) => table.name);
    expect(name).not.toBe("Orders");
    expect(formulaOf(doc, "s2")).toBe(`=SUM(${name}[Paid])`);

    writeTable(doc, "s1", "t1", null, TABLE);
    expect(formulaOf(doc)).toBe("=SUM($B$2)");
  });

  it("keep filters, panels and bars with their columns", () => {
    const doc = sales("x");
    expect(renderContent(doc)).toEqual(renderContent(seeded(renderContent(doc).sheets)));
    insertLines(doc, "s1", "col", 1, 1, STRUCTURE);
    const moved = view(doc);
    expect(moved.tables.t1.filters).toEqual({ 2: { values: ["4"] } });
    expect(moved.filterPanels.p1).toMatchObject({ cell: "0:4", column: 2 });
    expect(moved.dataBars.b1).toMatchObject({ cell: "1:2" });
    // A filter is its header's button.
    writeTable(doc, "s1", "t1", { format: { headerRow: false } }, TABLE);
    expect(view(doc).tables.t1.filters).toBeUndefined();
    expect(view(doc).filterPanels).toEqual({});
  });
});
