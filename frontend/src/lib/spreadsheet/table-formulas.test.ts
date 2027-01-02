import { beforeAll, describe, expect, it } from "vitest";

import type { CellValue } from "./coords";
import type { TableFilters } from "./filters";
import { createEvaluator } from "./formula";
import { startEngineForTests } from "./formula-engine.testing";
import { columnNames, renameInFormula, withoutTable } from "./table-refs";

beforeAll(startEngineForTests);

// Sales in A1:B5, with a total row, and formulas beside and below it.
const sheet = (cells: Record<string, CellValue>, filters?: TableFilters) => ({
  id: "s1",
  name: "Sheet1",
  cells: new Map<string, CellValue>(
    Object.entries({
      "0:0": "Who",
      "0:1": "Net Amount",
      "1:0": "Ada",
      "1:1": 10,
      "2:0": "Ben",
      "2:1": 20,
      "3:0": "Ada",
      "3:1": 40,
      "4:0": "Total",
      ...cells,
    })
  ),
  tables: {
    t1: {
      cell: "0:0",
      rows: 5,
      cols: 2,
      name: "Sales",
      headerRow: true,
      totalRow: true,
      ...(filters && { filterButtons: true, filters }),
    },
  },
});

const at = (row: number, formula: string, filters?: TableFilters) => {
  const { value, error } = createEvaluator({
    sheets: [sheet({ [`${row}:3`]: formula }, filters)],
    activeSheetId: "s1",
  }).evaluate(row, 3);
  return error ?? value;
};

describe("formulas that name a table", () => {
  it.each<[string, CellValue]>([
    ["=SUM(Sales[Net Amount])", 70],
    ["=sum(sales[net amount])", 70],
    ["=ROWS(Sales)", 3],
    ["=COUNTA(Sales[#All])", 9],
    ["=Sales[[#Headers],[Net Amount]]", "Net Amount"],
    ["=Sales[@[Net Amount]]*2", 40],
    ["=SUM(Sales[Gross])", "#REF!"],
    ["=SUM(Sales[Net Amount],B2:B3)", 100],
  ])("%s", (formula, expected) => {
    expect(at(2, formula)).toBe(expected);
  });

  it("totals the rows a filter shows", () => {
    const ada: TableFilters = { 0: { values: ["Ada"] } };
    expect(at(0, "=SUBTOTAL(109,Sales[Net Amount])", ada)).toBe(50);
    expect(at(0, "=SUBTOTAL(9,B2:B4)", ada)).toBe(50);
    expect(at(0, "=SUM(Sales[Net Amount])", ada)).toBe(70);
    expect(at(0, "=SUBTOTAL(109,Sales[Net Amount])", { 0: { values: ["Cy"] } })).toBe(0);
    expect(at(0, "=SUBTOTAL(109,Sales[Net Amount])")).toBe(70);
    // The cells beside the table are in the rows it hides.
    const beside = { "0:3": "=SUBTOTAL(9,F2:F4)", "1:5": 1, "2:5": 2, "3:5": 4 };
    const workbook = { sheets: [sheet(beside, ada)], activeSheetId: "s1" };
    expect(createEvaluator(workbook).evaluate(0, 3).value).toBe(5);
  });
});

describe("a formula as its table changes", () => {
  const place = { sheet: "s1", row: 2, col: 3 };

  it("follows a new name and new headings", () => {
    const formula = '=SUM(Sales[Net Amount],Sales[@Who])&"Sales[Who]"';
    expect(renameInFormula(formula, { table: "Sales", name: "Orders" }, false)).toBe(
      '=SUM(Orders[Net Amount],Orders[@Who])&"Sales[Who]"'
    );
    expect(
      renameInFormula(formula, { table: "Sales", columns: new Map([["who", "Sold by"]]) }, false)
    ).toBe('=SUM(Sales[Net Amount],Sales[@[Sold by]])&"Sales[Who]"');
  });

  it("names cells once the table is gone", () => {
    const range = { r1: 0, c1: 0, r2: 4, c2: 1 };
    const columns = columnNames(range, true, sheet({}).cells);
    const table = {
      sheet: "s1",
      sheetName: "Sheet1",
      name: "Sales",
      range,
      columns,
      headerRow: true,
      totalRow: true,
    };
    expect(withoutTable("=SUM(Sales[Net Amount])", table, place, (cells) => cells)).toBe(
      "=SUM($B$2:$B$4)"
    );
  });
});
