/**
 * Tables' names in formulas: ``Sales[Amount]`` is a table's column, and
 * ``Sales[[#Totals],[Amount]]`` its cell in the total row, as Excel writes
 * them. ``[@Amount]`` is the cell of the formula's own row, in its own table.
 */
import { cutText, isLongerThan } from "@/ui/lib/cut";

import {
  type CellRange,
  type CellValue,
  colIndexToLetter,
  keyOf,
  letterToColIndex,
  rangeContains,
} from "./coords";
import { bracketEnd, isFormula, quoteEnd } from "./formula-refs";
import { formatSheetPrefix, type SheetId } from "./sheets";

/** The longest name Excel gives a table. */
const MAX_TABLE_NAME = 255;
const NAME_START = /^[\p{L}_\\]/u;
const NAME_CHAR = /[\p{L}\p{N}_.\\]/u;

/** Names are the same whatever their case, as sheets' are. */
export const tableNameKey = (name: string): string => name.toLowerCase();

/** Whether a name would be read as a cell: ``Q1``, or ``R1C1`` as Excel's other
 *  notation writes one. */
const readsAsCell = (name: string): boolean => {
  const a1 = /^([a-z]{1,3})(\d+)$/i.exec(name);
  if (a1 && letterToColIndex(a1[1]) < 16_384 && Number(a1[2]) <= 1_048_576) return true;
  return /^(r\d*|c\d*|r\d*c\d*)$/i.test(name);
};

/** Whether a formula can name a table this. */
export const isTableName = (name: unknown): name is string =>
  typeof name === "string" &&
  !isLongerThan(name, MAX_TABLE_NAME) &&
  NAME_START.test(name) &&
  [...name].every((char) => NAME_CHAR.test(char)) &&
  !readsAsCell(name) &&
  !/^(true|false)$/i.test(name);

/** ``name``, or it with the first number that makes it free. ``taken`` holds
 *  names by {@link tableNameKey}, and gains it. ``reached`` keeps the number each
 *  name got to, for naming many at once. */
export const freeTableName = (
  name: string,
  taken: Set<string>,
  reached?: Map<string, number>
): string => {
  const base = cutText(name, MAX_TABLE_NAME - 6);
  let free = name;
  let n = reached?.get(tableNameKey(base)) ?? 2;
  for (; taken.has(tableNameKey(free)); n++) free = `${base}_${n}`;
  reached?.set(tableNameKey(base), n);
  taken.add(tableNameKey(free));
  return free;
};

/** The name a new table gets: the first free ``Table1``, ``Table2``… from
 *  number ``n`` on. */
export const newTableName = (taken: Set<string>, n = 1): string => {
  while (taken.has(`table${n}`)) n++;
  taken.add(`table${n}`);
  return `Table${n}`;
};

/** The names of a table's columns: the text in its header, a blank one's being
 *  ``Column`` and its place, and a repeated one's with a number after it. */
export const columnNames = (
  range: CellRange,
  headerRow: boolean | undefined,
  cells: { get: (key: string) => CellValue | undefined }
): string[] => {
  const taken = new Set<string>();
  const names: string[] = [];
  for (let col = range.c1; col <= range.c2; col++) {
    const held = headerRow ? cells.get(keyOf(range.r1, col)) : null;
    const text = held == null || isFormula(held) ? "" : String(held).replace(/^'/, "");
    const name = text.trim() ? text : `Column${col - range.c1 + 1}`;
    let free = name;
    for (let n = 2; taken.has(free.toLowerCase()); n++) free = `${name}${n}`;
    taken.add(free.toLowerCase());
    names.push(free);
  }
  return names;
};

/** One part in a table's brackets: a column, or rows such as ``#Totals``, and
 *  where its text is in the formula. */
interface RefItem {
  text: string;
  /** Rows rather than a column. */
  rows: boolean;
  start: number;
  end: number;
  /** In brackets of its own, or right after the table's. */
  nested: boolean;
  /** The last of a run of columns: ``[First]:[Last]``. */
  through: boolean;
}

interface TableRef {
  /** The table, or ``null`` for the one the formula is in. */
  table: string | null;
  start: number;
  /** Where its brackets open. */
  open: number;
  end: number;
  /** Written with ``@``: this row's cells. */
  thisRow: boolean;
  items: RefItem[];
}

const unescaped = (text: string): string => text.replace(/'(.)/gsu, "$1");
const escaped = (text: string): string => text.replace(/['[\]#@]/g, "'$&");

const itemsIn = (formula: string, open: number, end: number): RefItem[] => {
  const items: RefItem[] = [];
  const last = formula[end - 1] === "]" ? end - 1 : end;
  const item = (start: number, stop: number, nested: boolean, through: boolean) => {
    const raw = formula.slice(start, stop);
    items.push({
      text: unescaped(raw),
      rows: raw.startsWith("#"),
      start,
      end: stop,
      nested,
      through,
    });
  };
  let through = false;
  for (let i = open + 1; i < last; i++) {
    if (formula[i] === "'") i++;
    else if (formula[i] === ":") through = true;
    else if (formula[i] === "[") {
      const close = bracketEnd(formula, i);
      item(i + 1, close - 1, true, through);
      through = false;
      i = close - 1;
    }
  }
  const from = formula[open + 1] === "@" ? open + 2 : open + 1;
  if (items.length === 0 && from < last) item(from, last, false, false);
  return items;
};

/** Every place a formula names a table with something in brackets. */
const tableRefsIn = (formula: string): TableRef[] => {
  const refs: TableRef[] = [];
  let from = 1;
  for (let i = 1; i < formula.length; ) {
    if (formula[i] === '"' || formula[i] === "'") i = from = quoteEnd(formula, i);
    else if (formula[i] !== "[") i++;
    else {
      const end = bracketEnd(formula, i);
      let start = i;
      while (start > from && NAME_CHAR.test(formula[start - 1])) start--;
      const items = itemsIn(formula, i, end);
      const thisRow =
        formula[i + 1] === "@" || items.some(({ rows, text }) => rows && /^#this row$/i.test(text));
      // Brackets with nothing before them name this row's cells or nothing we
      // know: another workbook's are ``[Book.xlsx]Sheet1!A1``.
      if (start < i || thisRow) {
        const table = start < i ? formula.slice(start, i) : null;
        refs.push({ table, start, open: i, end, thisRow, items });
      }
      i = from = end;
    }
  }
  return refs;
};

/** ``formula`` with its references to tables put through ``map``, which gives
 *  one's new text or ``null`` to leave it. */
const mapTableRefs = (formula: string, map: (ref: TableRef) => string | null): string => {
  let out = "";
  let last = 0;
  for (const ref of tableRefsIn(formula)) {
    out += formula.slice(last, ref.start) + (map(ref) ?? formula.slice(ref.start, ref.end));
    last = ref.end;
  }
  return out + formula.slice(last);
};

/** A change of a table's name, or of its columns' by their lower-cased names. */
export interface TableRename {
  /** The table, by the name formulas have for it now. */
  table: string;
  name?: string;
  columns?: ReadonlyMap<string, string>;
}

/** A formula under a table's new names; ``inside`` when it is in the table,
 *  whose own row it can name without naming the table. */
export const renameInFormula = (
  formula: string,
  { table, name, columns }: TableRename,
  inside: boolean
): string => {
  const key = tableNameKey(table);
  const renamed = mapTableRefs(formula, (ref) => {
    if (ref.table === null ? !inside : tableNameKey(ref.table) !== key) return null;
    let out = ref.table === null ? "" : (name ?? ref.table);
    let last = ref.open;
    for (const item of ref.items) {
      const now = item.rows ? undefined : columns?.get(item.text.toLowerCase());
      if (now === undefined) continue;
      const bare = ref.thisRow && !item.nested && !/^[\p{L}\p{N}_]+$/u.test(now);
      const text = escaped(now);
      out += formula.slice(last, item.start) + (bare ? `[${text}]` : text);
      last = item.end;
    }
    return out + formula.slice(last, ref.end);
  });
  return name === undefined
    ? renamed
    : mapBareNames(renamed, (bare) => (tableNameKey(bare) === key ? name : null));
};

/** ``formula`` with each name that has no bracket, call or sheet after it put
 *  through ``map``: ``ROWS(Sales)`` is the table's cells. */
const mapBareNames = (formula: string, map: (name: string) => string | null): string => {
  let out = "";
  let i = 0;
  while (i < formula.length) {
    const char = formula[i];
    let end = i + 1;
    if (char === '"' || char === "'") end = quoteEnd(formula, i);
    else if (char === "[") end = bracketEnd(formula, i);
    else if (NAME_CHAR.test(char) || char === "$") {
      while (end < formula.length && (NAME_CHAR.test(formula[end]) || formula[end] === "$")) end++;
      const name = formula.slice(i, end);
      const named = !/^\s*[[(!]/.test(formula.slice(end, end + 8)) && formula[i - 1] !== "!";
      out += (named && map(name)) || name;
      i = end;
      continue;
    }
    out += formula.slice(i, end);
    i = end;
  }
  return out;
};

/** A table as formulas find it. */
export interface NamedTable {
  name: string;
  sheet: SheetId;
  sheetName: string;
  range: CellRange;
  headerRow: boolean;
  totalRow: boolean;
  columns: readonly string[];
}

/** Where a reference to ``table`` on row ``row`` points; ``null`` where the
 *  table has no such part. */
const cellsOf = (ref: TableRef, table: NamedTable, row: number): CellRange | null => {
  const { range, headerRow, totalRow } = table;
  const first = range.r1 + (headerRow ? 1 : 0);
  const last = range.r2 - (totalRow ? 1 : 0);
  const spans: Record<string, [number, number]> = {
    "#all": [range.r1, range.r2],
    "#data": [first, last],
    "#headers": [range.r1, first - 1],
    "#totals": [last + 1, range.r2],
    "#this row": [row, row],
  };
  const rows = ref.thisRow && !ref.items.some((item) => item.rows) ? [spans["#this row"]] : [];
  const columns: number[] = [];
  for (const item of ref.items) {
    if (item.rows) {
      const span = spans[item.text.toLowerCase()];
      if (!span) return null;
      rows.push(span);
      continue;
    }
    const at = table.columns.findIndex((name) => name.toLowerCase() === item.text.toLowerCase());
    if (at < 0 || (columns.length > 0 && !item.through)) return null;
    columns.push(at);
  }
  if (rows.length === 0) rows.push(spans["#data"]);
  if (columns.length === 0) columns.push(0, table.columns.length - 1);
  const r1 = Math.min(...rows.map(([from]) => from));
  const r2 = Math.max(...rows.map(([, to]) => to));
  if (r1 > r2 || (ref.thisRow && (row < first || row > last))) return null;
  return {
    r1,
    r2,
    c1: range.c1 + Math.min(...columns),
    c2: range.c1 + Math.max(...columns),
  };
};

/** Where the formula is that names a table. */
export interface FormulaPlace {
  sheet: SheetId;
  row: number;
  col: number;
}

const tableOf = (
  ref: TableRef,
  tables: readonly NamedTable[],
  at: FormulaPlace
): NamedTable | undefined =>
  tables.find((table) =>
    ref.table === null
      ? table.sheet === at.sheet && rangeContains(table.range, at.row, at.col)
      : tableNameKey(table.name) === tableNameKey(ref.table)
  );

/** The cells a whole text names, where it is one reference to a table. */
export const tableCells = (
  text: string,
  tables: readonly NamedTable[],
  at: FormulaPlace
): { sheet: SheetId; range: CellRange } | null => {
  const [ref] = tableRefsIn(`=${text}`);
  if (ref?.start !== 1 || ref.end !== text.length + 1) return null;
  const table = tableOf(ref, tables, at);
  const range = table ? cellsOf(ref, table, at.row) : null;
  return table && range ? { sheet: table.sheet, range } : null;
};

/** A formula as the engine reads it: a reference to the formula's own table
 *  names it, and a table alone is its cells. */
export const spelledForEngine = (
  formula: string,
  tables: readonly NamedTable[],
  at: FormulaPlace
): string => {
  const own = mapTableRefs(formula, (ref) => {
    const table = ref.table === null ? tableOf(ref, tables, at) : undefined;
    return table ? `${table.name}${formula.slice(ref.open, ref.end)}` : null;
  });
  const names = new Set(tables.map(({ name }) => tableNameKey(name)));
  return mapBareNames(own, (name) => (names.has(tableNameKey(name)) ? `${name}[#Data]` : null));
};

/** A formula with the cells ``table``'s name stands for, for when the table is
 *  made plain cells. ``store`` spells them as the formula keeps references. */
export const withoutTable = (
  formula: string,
  table: NamedTable,
  at: FormulaPlace,
  store: (cells: string) => string
): string => {
  const written = (range: CellRange, thisRow: boolean): string => {
    const cell = (row: number, col: number) =>
      `$${colIndexToLetter(col)}${thisRow ? "" : "$"}${row + 1}`;
    const from = cell(range.r1, range.c1);
    const to = cell(range.r2, range.c2);
    const prefix = table.sheet === at.sheet ? "" : formatSheetPrefix(table.sheetName);
    return store(`${prefix}${from}${from === to ? "" : `:${to}`}`);
  };
  return mapTableRefs(spelledForEngine(formula, [table], at), (ref) => {
    if (tableOf(ref, [table], at) === undefined) return null;
    const range = cellsOf(ref, table, at.row);
    return range ? written(range, ref.thisRow) : "#REF!";
  });
};
