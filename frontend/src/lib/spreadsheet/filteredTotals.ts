/**
 * Totals over what a filter shows: `SUBTOTAL` leaves out the rows of a table
 * its filters hide, as Excel's does. The engine has no hidden rows, so it is
 * given the rows that show instead (`FILTER`), from a sheet that says which
 * those are (`formula.ts`).
 */
import type { CellRange } from "./coords";
import { filteredRows, type TableFilters } from "./filters";
import { bracketEnd, extractReferences, quoteEnd } from "./formula-refs";
import { formatSheetPrefix, type SheetId } from "./sheets";
import { type FormulaPlace, type NamedTable, tableCells } from "./table-refs";

export { filteredRows };

export interface FilteredTable {
  sheet: SheetId;
  body: CellRange;
  filters: TableFilters;
  /** The rows hidden as they were last worked out. */
  hidden: number[];
}

const CALL = /subtotal\s*\($/i;

/** The parts of a call's arguments that open at ``at``, and where it closes. */
const argumentsAt = (formula: string, at: number): { parts: [number, number][]; end: number } => {
  const parts: [number, number][] = [];
  let depth = 0;
  let start = at;
  let i = at;
  while (i < formula.length) {
    const char = formula[i];
    if (char === '"' || char === "'") {
      i = quoteEnd(formula, i);
      continue;
    }
    if (char === "[") {
      i = bracketEnd(formula, i);
      continue;
    }
    if (char === ")" && depth === 0) break;
    if (char === "(" || char === "{") depth++;
    else if (char === ")" || char === "}") depth--;
    else if (char === "," && depth === 0) {
      parts.push([start, i]);
      start = i + 1;
    }
    i++;
  }
  parts.push([start, i]);
  return { parts, end: i };
};

/** ``formula`` with each block a ``SUBTOTAL`` reads that a filter hides rows
 *  of made the rows that show. ``hides`` names the sheet saying which rows of
 *  a sheet are hidden. */
export const overShownRows = (
  formula: string,
  tables: readonly NamedTable[],
  filtered: readonly FilteredTable[],
  at: FormulaPlace,
  sheets: {
    idOf: (name: string) => SheetId | undefined;
    hides: (id: SheetId) => string | undefined;
  }
): string => {
  let out = "";
  let last = 0;
  for (let i = 0; i < formula.length; i++) {
    if (formula[i] === '"' || formula[i] === "'") {
      i = quoteEnd(formula, i) - 1;
      continue;
    }
    if (formula[i] !== "(" || !CALL.test(formula.slice(Math.max(0, i - 20), i + 1))) continue;
    const { parts, end } = argumentsAt(formula, i + 1);
    for (const [from, to] of parts.slice(1)) {
      const text = formula.slice(from, to).trim();
      const read = cellsRead(text, tables, at, sheets.idOf);
      const hides = read && sheets.hides(read.sheet);
      if (
        !hides ||
        // A filter hides whole rows, those of the cells beside its table too.
        !filtered.some(
          ({ sheet, body }) =>
            sheet === read.sheet && body.r1 <= read.range.r2 && read.range.r1 <= body.r2
        )
      ) {
        continue;
      }
      const rows = `$A$${read.range.r1 + 1}:$A$${read.range.r2 + 1}`;
      out += `${formula.slice(last, from)}FILTER(${text},${formatSheetPrefix(hides)}${rows}=0,"")`;
      last = to;
    }
    i = end;
  }
  return out + formula.slice(last);
};

/** The block a text is a reference to, by address or by a table's name. */
const cellsRead = (
  text: string,
  tables: readonly NamedTable[],
  at: FormulaPlace,
  idOf: (name: string) => SheetId | undefined
): { sheet: SheetId; range: CellRange } | null => {
  const [ref] = extractReferences(`=${text}`);
  if (ref?.start !== 1 || ref.end !== text.length + 1) return tableCells(text, tables, at);
  const sheet = ref.sheet === null ? at.sheet : idOf(ref.sheet);
  const { r1, c1, r2, c2 } = ref;
  return sheet === undefined || r2 === Number.MAX_SAFE_INTEGER
    ? null
    : { sheet, range: { r1, c1, r2, c2 } };
};
