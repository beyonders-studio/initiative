/**
 * A table's filters: which of its rows show, by what their cells hold. Kept
 * with the table, so everyone sees the same rows, as in Excel.
 *
 * Pure. Mirrors ``_normalize_filter`` in
 * ``backend/app/services/tenant/files_spreadsheet.py``.
 */
import type { CellRange, CellValue } from "./coords";

export const FILTER_TESTS = [
  "equals",
  "notEquals",
  "contains",
  "notContains",
  "beginsWith",
  "endsWith",
  "greater",
  "greaterOrEqual",
  "less",
  "lessOrEqual",
] as const;
export type FilterTest = (typeof FILTER_TESTS)[number];

export interface FilterCondition {
  test: FilterTest;
  value: string | number;
}

/** What one column of a table shows: the rows holding one of ``values`` (and
 *  the ``blanks``), or the ones that meet ``conditions``, every one of them
 *  unless ``any``. */
export interface ColumnFilter {
  values?: (string | number | boolean)[];
  blanks?: true;
  conditions?: FilterCondition[];
  any?: true;
}

/** Filters by the place of their column in the table, from 0. */
export type TableFilters = Record<string, ColumnFilter>;

const isRecord = (v: unknown): v is Record<string, unknown> =>
  typeof v === "object" && v !== null && !Array.isArray(v);

const isBlank = (value: CellValue | undefined): value is null | undefined | "" =>
  value === null || value === undefined || value === "";

export const sanitizeFilter = (raw: unknown): ColumnFilter | undefined => {
  if (!isRecord(raw)) return undefined;
  if (Array.isArray(raw.conditions)) {
    const conditions = raw.conditions
      .filter(
        (each): each is FilterCondition =>
          isRecord(each) &&
          FILTER_TESTS.includes(each.test as FilterTest) &&
          (typeof each.value === "string" || Number.isFinite(each.value))
      )
      .slice(0, 2)
      .map(({ test, value }) => ({ test, value }));
    if (conditions.length === 0) return undefined;
    return { conditions, ...(raw.any === true ? { any: true } : {}) };
  }
  if (!Array.isArray(raw.values)) return undefined;
  const values = raw.values.filter(
    (value) => ["string", "number", "boolean"].includes(typeof value) && value !== ""
  );
  return { values, ...(raw.blanks === true ? { blanks: true } : {}) };
};

/** Filters by column, for a table ``cols`` wide. */
export const sanitizeFilters = (raw: unknown, cols: number): TableFilters => {
  const out: TableFilters = {};
  for (const [at, filter] of Object.entries(isRecord(raw) ? raw : {})) {
    const kept = /^\d+$/.test(at) && Number(at) < cols ? sanitizeFilter(filter) : undefined;
    if (kept) out[String(Number(at))] = kept;
  }
  return out;
};

/** What a filter tells values apart by: text is the same whatever its case. */
export const filterKey = (value: CellValue | undefined): string =>
  isBlank(value)
    ? ""
    : typeof value === "string"
      ? `s${value.toLowerCase()}`
      : `${typeof value === "number" ? "n" : "b"}${value}`;

const meets = (value: CellValue | undefined, { test, value: wanted }: FilterCondition): boolean => {
  const text = isBlank(value) ? "" : String(value).toLowerCase();
  const sought = String(wanted).toLowerCase();
  if (test === "equals") return text === sought;
  if (test === "notEquals") return text !== sought;
  if (test === "contains") return text.includes(sought);
  if (test === "notContains") return !text.includes(sought);
  if (test === "beginsWith") return text.startsWith(sought);
  if (test === "endsWith") return text.endsWith(sought);
  // Numbers are compared with numbers, and text with text.
  if (isBlank(value) || typeof value !== typeof wanted) return false;
  const [a, b] = typeof value === "number" ? [value, wanted as number] : [text, sought];
  if (test === "greater") return a > b;
  if (test === "greaterOrEqual") return a >= b;
  return test === "less" ? a < b : a <= b;
};

/** Whether a cell's value shows under a filter. */
const passing = (filter: ColumnFilter): ((value: CellValue | undefined) => boolean) => {
  const { conditions, values = [], blanks, any } = filter;
  if (conditions) {
    return (value) =>
      any
        ? conditions.some((each) => meets(value, each))
        : conditions.every((each) => meets(value, each));
  }
  const shown = new Set(values.map(filterKey));
  if (blanks) shown.add("");
  return (value) => shown.has(filterKey(value));
};

/** The rows of a table's ``body`` its filters hide. ``valueAt`` is what a cell
 *  shows, and ``except`` a column whose own filter is left out. */
export const filteredRows = (
  body: CellRange,
  filters: TableFilters | undefined,
  valueAt: (row: number, col: number) => CellValue | undefined,
  except?: number
): number[] => {
  const tests = Object.entries(filters ?? {})
    .filter(([at]) => Number(at) !== except)
    .map(([at, filter]) => ({ col: body.c1 + Number(at), passes: passing(filter) }));
  const hidden: number[] = [];
  if (tests.length === 0) return hidden;
  for (let row = body.r1; row <= body.r2; row++) {
    if (!tests.every(({ col, passes }) => passes(valueAt(row, col)))) hidden.push(row);
  }
  return hidden;
};
