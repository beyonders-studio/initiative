import { useMemo, useState } from "react";

import { type CellRange, type CellValue, keyOf } from "@/lib/spreadsheet/coords";
import { filteredRows } from "@/lib/spreadsheet/filters";
import { type Evaluator, isFormula, plainResult } from "@/lib/spreadsheet/formula";
import type { SheetId } from "@/lib/spreadsheet/sheets";
import type { RowFmt } from "@/lib/spreadsheet/styles";
import { type SheetTable, tableBody } from "@/lib/spreadsheet/tables";
import { collator } from "@/ui/lib/intl";

/**
 * The rows of a sheet its tables' filters hide, worked out from what the cells
 * show now. The row the cursor is on stays while it is there, so that one
 * edited, or a new one being filled in, is not taken away half done; a change
 * of the filters takes it with the rest.
 */
export const useSpreadsheetFilters = ({
  sheetId,
  tables,
  cells,
  evaluator,
  rows,
}: {
  sheetId: SheetId | null;
  tables: Record<string, SheetTable>;
  cells: ReadonlyMap<string, CellValue>;
  evaluator: Evaluator;
  rows: Record<string, RowFmt>;
}) => {
  const filters = useMemo(
    () =>
      JSON.stringify([sheetId, Object.entries(tables).map(([id, { filters }]) => [id, filters])]),
    [sheetId, tables]
  );
  const [stays, setStays] = useState({ row: 0, filters: "" });
  const kept = stays.filters === filters ? stays.row : null;

  return useMemo(() => {
    /** What a cell shows, before its number format. */
    const valueAt = (row: number, col: number): CellValue | undefined => {
      const value = cells.get(keyOf(row, col));
      if (value !== undefined && !isFormula(value)) return plainResult(value).value;
      const result = evaluator.evaluate(row, col);
      return result.error ?? result.value;
    };
    const filtered = new Set<number>();
    for (const table of Object.values(tables)) {
      for (const row of filteredRows(tableBody(table), table.filters, valueAt)) filtered.add(row);
    }
    if (kept !== null) filtered.delete(kept);
    const hidden = { ...rows };
    for (const row of filtered) hidden[row] = { ...rows[row], hidden: true };
    return {
      valueAt,
      /** The rows the filters hide. */
      filtered: filtered as ReadonlySet<number>,
      /** The sheet's row formats, with those rows hidden too. */
      rows: filtered.size > 0 ? hidden : rows,
      /** Say which row the cursor is on. */
      keepRow: (row: number) => {
        if (stays.row !== row) setStays({ row, filters });
      },
    };
  }, [tables, cells, evaluator, rows, kept, stays.row, filters]);
};

/** The runs of lines in a band that are not in ``skipped``, last first. */
export const runsLeft = (
  { start, count }: { start: number; count: number },
  skipped: ReadonlySet<number>
): { start: number; count: number }[] => {
  const runs: { start: number; count: number }[] = [];
  for (let at = start; at < start + count; at++) {
    if (skipped.has(at)) continue;
    const last = runs[0];
    if (last && last.start + last.count === at) last.count++;
    else runs.unshift({ start: at, count: 1 });
  }
  return runs;
};

/** The distinct values a column of a table holds, as its filter tells them
 *  apart, in order: numbers, then text, then true and false, then blank. */
export const columnValues = (
  body: CellRange,
  col: number,
  skipped: ReadonlySet<number>,
  valueAt: (row: number, col: number) => CellValue | undefined,
  keyFor: (value: CellValue | undefined) => string
): Map<string, CellValue> => {
  const found = new Map<string, CellValue>();
  for (let row = body.r1; row <= body.r2; row++) {
    if (skipped.has(row)) continue;
    const value = valueAt(row, col) ?? null;
    const key = keyFor(value);
    if (!found.has(key)) found.set(key, key ? value : null);
  }
  const rank = (value: CellValue) =>
    value === null ? 3 : typeof value === "boolean" ? 2 : typeof value === "string" ? 1 : 0;
  return new Map(
    [...found].sort(
      ([, a], [, b]) =>
        rank(a) - rank(b) ||
        (typeof a === "number" && typeof b === "number"
          ? a - b
          : collator(undefined, { numeric: true }).compare(String(a), String(b)))
    )
  );
};
