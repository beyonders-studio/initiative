import { describe, expect, it } from "vitest";

import {
  overTable,
  sanitizeTableStyles,
  type TableStyleSpec,
  tableCellLook,
  tableStyleOf,
} from "@/ui/table-style";

import fixture from "./table-style.fixture.json";

describe("tableCellLook", () => {
  it.each(fixture.cases.map((each) => [each.note, each] as const))("%s", (_, each) => {
    const { shape, spot, look } = each;
    const [top, left] = spot;
    const span = "row_span" in each ? (each.row_span as number) : 1;
    const on = shape as Record<string, number | boolean | undefined>;
    const drawn = tableCellLook(
      tableStyleOf(each.style, sanitizeTableStyles(fixture.own)) as TableStyleSpec,
      {
        rows: shape.rows,
        cols: shape.cols,
        headerRows: Number(on.header_rows ?? 0),
        totalRow: Boolean(on.total_row),
        firstColumn: Boolean(on.first_column),
        lastColumn: Boolean(on.last_column),
        rowStripes: Boolean(on.row_stripes),
        columnStripes: Boolean(on.column_stripes),
      },
      { top, left, bottom: top + span - 1, right: left },
      "stripe" in each ? (each.stripe as number) : undefined
    );
    expect(drawn).toEqual(look);
  });
});

describe("overTable", () => {
  it("lets a cell's own formatting win, a side of its border at a time", () => {
    const line = { style: "thin", color: "#000000" } as const;
    const own = { style: "medium", color: "#ff0000" } as const;
    expect(
      overTable(
        { bold: true, fill: "#eeeeee", border: { top: line, bottom: line } },
        { bold: undefined, fill: "#ff0000", border: { top: own } }
      )
    ).toEqual({ bold: true, fill: "#ff0000", border: { top: own, bottom: line } });
  });
});
