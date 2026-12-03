/**
 * Formula evaluation for spreadsheet cells.
 *
 * Formulas live in the cell map as ordinary ``"=..."`` strings (see
 * {@link isFormula}); this module turns one into its computed value. We
 * lean on ``fast-formula-parser`` for the parsing + Excel function set
 * (SUM, AVERAGE, IF, …) and supply the surrounding machinery it lacks:
 * resolving A1 references against our sparse ``r:c`` maps, working out
 * referenced formula cells first, memoizing results, detecting circular
 * references, and a budget that keeps one formula from holding the tab.
 *
 * A workbook has several sheets, so a reference resolves in two steps: the
 * sheet qualifier (``Sheet2!A1``, absent for a local reference — the parser
 * fills in the formula's own sheet) picks the cell map, then the
 * coordinates pick the cell. Results and the cycle check are kept per
 * sheet, so a cycle that only closes by hopping sheets
 * (``Sheet1!A1 = Sheet2!A1 = Sheet1!A1``) is caught exactly like a local
 * one.
 *
 * {@link createEvaluator} is bound to one immutable snapshot of the whole
 * workbook. The editor rebuilds it whenever any sheet's cells change (every
 * local edit, remote peer write, or undo/redo produces fresh maps), so a
 * ``useMemo`` keyed on those maps recomputes for free. Each cell is
 * worked out at most once per snapshot thanks to the result cache.
 */

import FormulaParser, {
  type CellRef,
  FormulaError,
  FormulaHelpers,
  type RangeRef,
  Types,
} from "fast-formula-parser";

import { MAX_COLS, MAX_ROWS, usedRange } from "@/lib/spreadsheet/bounds";
import { type CellValue, keyOf } from "@/lib/spreadsheet/coords";
import { isFormula } from "@/lib/spreadsheet/formula-refs";
import { DEFAULT_SHEET_ID, type SheetId, sheetNameKey } from "@/lib/spreadsheet/sheets";

export { isFormula };

// Every function that reads a range has the library flatten it, and the
// library's own flatten concatenates as it goes, which takes time in the
// square of the range's size. The helpers are one shared object, so a
// linear flatten put on it serves every function.
FormulaHelpers.flattenDeep = (array) => array.flat(Number.POSITIVE_INFINITY);

/** Collect the numbers a variadic argument list flattens to — literals,
 *  cell references and ranges alike, which is what makes ``MEDIAN(A1:A9)``
 *  and ``MEDIAN(1,2,3)`` the same call. */
const numbersOf = (params: unknown[]): number[] => {
  const out: number[] = [];
  FormulaHelpers.flattenParams(params, Types.NUMBER, true, (item) => {
    if (typeof item === "number" && Number.isFinite(item)) out.push(item);
  });
  return out;
};

/** Everything an argument list flattens to, types intact — for the
 *  functions that count or compare rather than add. */
const valuesOf = (params: unknown[]): unknown[] => {
  const out: unknown[] = [];
  FormulaHelpers.flattenParams(params, null, true, (item) => out.push(item));
  return out;
};

/** The parser hands functions on its context list itself as the first
 *  argument. Only the two members our overrides use are named here. */
interface FunctionContext {
  /** Resolve an unretrieved reference argument to its value(s). */
  retrieveRef: (valueOrRef: unknown) => unknown;
  utils: { extractRefValue: (param: unknown) => { val: unknown; isArray: boolean } };
}

/** Excel's equality: text compares without regard to case, everything
 *  else by value. Shared by the functions that match rather than compute. */
const sameValue = (a: unknown, b: unknown): boolean =>
  typeof a === "string" && typeof b === "string" ? a.toLowerCase() === b.toLowerCase() : a === b;

const str = (param: unknown, fallback?: string): string =>
  String(FormulaHelpers.accept(param, Types.STRING, fallback));
const num = (param: unknown, fallback?: number): number =>
  Number(FormulaHelpers.accept(param, Types.NUMBER, fallback));

/** Sum of squared deviations — the shared half of VAR and STDEV. */
const sumSquaredDeviations = (values: number[]): number => {
  const mean = values.reduce((a, b) => a + b, 0) / values.length;
  return values.reduce((acc, v) => acc + (v - mean) ** 2, 0);
};

const variance = (values: number[], sample: boolean): number | FormulaError => {
  const n = values.length;
  if (sample ? n < 2 : n < 1) return FormulaError.DIV0;
  return sumSquaredDeviations(values) / (sample ? n - 1 : n);
};

// fast-formula-parser ships ~280 of Excel's functions, but a number of
// everyday ones are unimplemented stubs or absent altogether. They're
// registered here through the same FormulaHelpers plumbing the built-ins
// use, so they accept literals, cell references and ranges alike.
const CUSTOM_FUNCTIONS = {
  // --- aggregates --------------------------------------------------------
  // Excel: MIN or MAX of nothing is 0. A reduce rather than a spread, which
  // runs out of stack on a long range.
  MIN: (...numbers: unknown[]): number => {
    const values = numbersOf(numbers);
    return values.length === 0 ? 0 : values.reduce((a, b) => Math.min(a, b));
  },
  MAX: (...numbers: unknown[]): number => {
    const values = numbersOf(numbers);
    return values.length === 0 ? 0 : values.reduce((a, b) => Math.max(a, b));
  },
  COUNTA: (...ranges: unknown[]): number =>
    valuesOf(ranges).filter((item) => item !== null && item !== undefined && item !== "").length,
  COUNTBLANK: (...ranges: unknown[]): number =>
    valuesOf(ranges).filter((item) => item === null || item === undefined || item === "").length,
  MEDIAN: (...numbers: unknown[]): number | FormulaError => {
    const values = numbersOf(numbers).sort((a, b) => a - b);
    if (values.length === 0) return FormulaError.NUM;
    const mid = Math.floor(values.length / 2);
    return values.length % 2 === 1 ? values[mid] : (values[mid - 1] + values[mid]) / 2;
  },
  // ``k`` counts from the largest for LARGE and the smallest for SMALL, and
  // is 1-based in both.
  LARGE: (array: unknown, k: unknown): number | FormulaError => {
    const values = numbersOf([array]).sort((a, b) => b - a);
    const at = Math.trunc(num(k));
    return at >= 1 && at <= values.length ? values[at - 1] : FormulaError.NUM;
  },
  SMALL: (array: unknown, k: unknown): number | FormulaError => {
    const values = numbersOf([array]).sort((a, b) => a - b);
    const at = Math.trunc(num(k));
    return at >= 1 && at <= values.length ? values[at - 1] : FormulaError.NUM;
  },
  /** Position in the sorted order, ties sharing the best rank. ``order``
   *  0 (or omitted) ranks largest first, anything else smallest first. */
  RANK: (value: unknown, array: unknown, order?: unknown): number | FormulaError => {
    const target = num(value);
    const descending = num(order, 0) === 0;
    const values = numbersOf([array]);
    if (!values.includes(target)) return FormulaError.NA;
    const ahead = values.filter((v) => (descending ? v > target : v < target)).length;
    return ahead + 1;
  },
  STDEV: (...numbers: unknown[]): number | FormulaError => {
    const result = variance(numbersOf(numbers), true);
    return result instanceof FormulaError ? result : Math.sqrt(result);
  },
  STDEVP: (...numbers: unknown[]): number | FormulaError => {
    const result = variance(numbersOf(numbers), false);
    return result instanceof FormulaError ? result : Math.sqrt(result);
  },
  VAR: (...numbers: unknown[]): number | FormulaError => variance(numbersOf(numbers), true),
  VARP: (...numbers: unknown[]): number | FormulaError => variance(numbersOf(numbers), false),

  // --- text --------------------------------------------------------------
  UPPER: (text: unknown): string => str(text).toUpperCase(),
  /** Replace occurrences of ``oldText``; with ``instance`` given, only that
   *  one (1-based). Case-sensitive, like Excel's. */
  SUBSTITUTE: (
    text: unknown,
    oldText: unknown,
    newText: unknown,
    instance?: unknown
  ): string | FormulaError => {
    const haystack = str(text);
    const needle = str(oldText);
    const replacement = str(newText);
    if (needle === "") return haystack;
    const which = instance === undefined ? null : Math.trunc(num(instance));
    if (which !== null && which < 1) return FormulaError.VALUE;
    let out = "";
    let at = 0;
    let seen = 0;
    for (;;) {
      const hit = haystack.indexOf(needle, at);
      if (hit < 0) break;
      seen++;
      const take = which === null || seen === which;
      out += haystack.slice(at, hit) + (take ? replacement : needle);
      at = hit + needle.length;
    }
    return out + haystack.slice(at);
  },
  /** Join with a delimiter, optionally dropping the empties. */
  TEXTJOIN: (delimiter: unknown, ignoreEmpty: unknown, ...texts: unknown[]): string => {
    const separator = str(delimiter, "");
    const skipEmpty = FormulaHelpers.accept(ignoreEmpty, Types.BOOLEAN, true) !== false;
    const parts = valuesOf(texts)
      .map((item) => (item === null || item === undefined ? "" : String(item)))
      .filter((part) => !skipEmpty || part !== "");
    return parts.join(separator);
  },
  /** Text that reads as a number, as a number. */
  VALUE: (text: unknown): number | FormulaError => {
    const raw = FormulaHelpers.accept(text, null);
    if (typeof raw === "number") return raw;
    const trimmed = String(raw ?? "").trim();
    if (trimmed === "") return FormulaError.VALUE;
    const parsed = Number(trimmed.replace(/,/g, ""));
    return Number.isFinite(parsed) ? parsed : FormulaError.VALUE;
  },
  /** Case-*insensitive* position of one string inside another — the
   *  difference from FIND, which the shipped implementation loses. */
  SEARCH: (findText: unknown, withinText: unknown, startNum?: unknown): number | FormulaError => {
    const needle = str(findText).toLowerCase();
    const haystack = str(withinText);
    const from = Math.trunc(num(startNum, 1));
    if (from < 1 || from > haystack.length) return FormulaError.VALUE;
    const at = haystack.toLowerCase().indexOf(needle, from - 1);
    return at < 0 ? FormulaError.VALUE : at + 1;
  },

  // --- lookup & logic ----------------------------------------------------
  /** Position of a value in a one-dimensional range. ``matchType`` 0 is an
   *  exact match; 1 (the default) and -1 want sorted data and take the
   *  closest value not past the target. */
  MATCH: (lookup: unknown, array: unknown, matchType?: unknown): number | FormulaError => {
    const target = FormulaHelpers.accept(lookup, null);
    const values = valuesOf([array]);
    const mode = Math.trunc(num(matchType, 1));
    if (mode === 0) {
      const at = values.findIndex((v) => sameValue(v, target));
      return at < 0 ? FormulaError.NA : at + 1;
    }
    let best = -1;
    for (let i = 0; i < values.length; i++) {
      const v = values[i];
      if (typeof v !== "number" || typeof target !== "number") continue;
      if (mode > 0 ? v <= target : v >= target) best = i;
      else break;
    }
    return best < 0 ? FormulaError.NA : best + 1;
  },
  /**
   * Value at a position in a range.
   *
   * The shipped implementation answers with a freshly built cell reference
   * that carries no sheet, so the result is read from whichever sheet the
   * *formula* lives on — ``=INDEX(Data!A2:A9,4)`` written on another tab
   * returns that tab's A5. This one resolves the range to its values first,
   * which keeps the sheet the reference named.
   *
   * INDEX is on the library's fixed list of functions that receive their
   * arguments unretrieved, hence the context and the manual unwrapping.
   * Excel's rarely-used reference form (an INDEX as a range endpoint) is
   * not supported: this always yields a value.
   */
  INDEX: (context: unknown, ranges: unknown, rowNum: unknown, colNum: unknown): unknown => {
    const ctx = context as FunctionContext;
    const asIndex = (param: unknown, fallback: number): number => {
      if (param === null || param === undefined) return fallback;
      const { val, isArray } = ctx.utils.extractRefValue(param);
      return Math.trunc(
        Number(FormulaHelpers.accept({ value: val, isArray }, Types.NUMBER, fallback))
      );
    };
    const row = asIndex(rowNum, 1);
    // 0 means "not given" — Excel's own ``column_num`` is 1-based.
    const col = asIndex(colNum, 0);
    const data = ctx.retrieveRef(ranges);
    const grid: unknown[][] = Array.isArray(data)
      ? (data as unknown[][]).map((line) => (Array.isArray(line) ? line : [line]))
      : [[data]];
    if (grid.length === 0) return FormulaError.REF;

    // A single row takes its one index along the columns, matching Excel's
    // shorthand for a horizontal range.
    const [r, c] = col === 0 && grid.length === 1 ? [1, row] : col === 0 ? [row, 1] : [row, col];
    const line = grid[r - 1];
    if (!line || c < 1 || c > line.length) return FormulaError.REF;
    return line[c - 1];
  },
  /** Pick the ``index``-th of the following arguments, 1-based.
   *
   *  CHOOSE is on the library's fixed list of context-taking functions, so
   *  it is handed the parser context ahead of its own arguments however it
   *  was registered — hence the leading parameter we don't use. */
  CHOOSE: (_context: unknown, index: unknown, ...choices: unknown[]): unknown => {
    const at = Math.trunc(num(index));
    if (at < 1 || at > choices.length) return FormulaError.VALUE;
    return FormulaHelpers.accept(choices[at - 1], null);
  },
  /** Compare one value against condition/result pairs, with an optional
   *  trailing default. */
  SWITCH: (value: unknown, ...rest: unknown[]): unknown => {
    const target = FormulaHelpers.accept(value, null);
    const pairs = Math.floor(rest.length / 2);
    for (let i = 0; i < pairs; i++) {
      if (sameValue(FormulaHelpers.accept(rest[i * 2], null), target)) {
        return FormulaHelpers.accept(rest[i * 2 + 1], null);
      }
    }
    // An odd argument left over is the default.
    return rest.length % 2 === 1
      ? FormulaHelpers.accept(rest[rest.length - 1], null)
      : FormulaError.NA;
  },

  // A formula reads the workbook and nothing else. The library ships two
  // functions that reach outside it; both are answered as unknown names, the
  // same as any function we don't implement.
  WEBSERVICE: (): FormulaError => FormulaError.NAME,
  FILTERXML: (): FormulaError => FormulaError.NAME,
};

/** The result of evaluating a cell: a scalar value, or an Excel-style
 *  error token (``error`` non-null, ``value`` null). */
export interface CellResult {
  value: CellValue;
  error: string | null;
}

export interface Evaluator {
  /** Evaluate the cell at (0-based) ``row`` / ``col``. Non-formula cells
   *  return their stored scalar as a formula reads it (text without its
   *  leading apostrophe) with no error. ``sheetId`` defaults to the
   *  workbook's active sheet. */
  evaluate: (row: number, col: number, sheetId?: SheetId) => CellResult;
}

/** One sheet as the evaluator sees it: an identity plus a cell map. */
export interface EvaluatorSheet {
  id: SheetId;
  /** The user-facing name a cross-sheet reference spells. */
  name: string;
  cells: ReadonlyMap<string, CellValue>;
  /** What the app a formula came from last computed for it (an xlsx
   *  import), which stands in where a function can't be evaluated here. */
  cached?: ReadonlyMap<string, CellValue>;
}

export interface EvaluatorWorkbook {
  sheets: readonly EvaluatorSheet[];
  /** The sheet an unqualified reference resolves against. */
  activeSheetId: SheetId;
}

/** Our own circular-reference token (Excel surfaces this as a warning, not
 *  a cell error, but a token keeps it visible and out of the math). */
const CYCLE_ERROR = "#CYCLE!";
const GENERIC_ERROR = "#ERROR!";
/** A reference naming a sheet that doesn't exist (renamed away, deleted). */
const REF_ERROR = "#REF!";
/** The errors a spreadsheet app saves as a formula's last result. */
const SAVED_ERRORS: ReadonlySet<string> = new Set([
  "#NULL!",
  "#DIV/0!",
  "#VALUE!",
  "#REF!",
  "#NAME?",
  "#NUM!",
  "#N/A",
  "#GETTING_DATA",
  "#SPILL!",
  "#CALC!",
  "#FIELD!",
  "#BLOCKED!",
  "#UNKNOWN!",
  "#CONNECT!",
  "#BUSY!",
]);
/** Sheet name used when the caller hands us a bare cell map (a single
 *  anonymous sheet — the shape most unit tests want). */
const LONE_SHEET_NAME = "Sheet1";

/**
 * What one evaluator may spend before the formulas it has yet to work out
 * show ``#ERROR!``: a unit for each cell read (a range costs every cell it
 * covers), and for each character of a formula parsed again because it
 * read a formula cell not yet worked out. A sum over a full 100,000-row
 * column costs 100,000; the whole budget is a few seconds of work.
 */
const WORK_BUDGET = 10_000_000;

const isScalar = (v: unknown): v is CellValue =>
  v == null || typeof v === "string" || typeof v === "number" || typeof v === "boolean";

/** A stored value as a formula reads it: text written with a leading
 *  apostrophe is that text, without the mark. */
const literal = (raw: CellValue): CellValue =>
  typeof raw === "string" && raw.startsWith("'") ? raw.slice(1) : raw;

/** Thrown out of a parse to stop it: when the formula reads a formula cell
 *  not worked out yet (the evaluator works that out and parses again), or
 *  when the budget is spent. */
const STOP = new Error("evaluation stopped");

/** The reference hooks of whichever evaluator is parsing. */
interface ReferenceHooks {
  cell: (ref: CellRef) => unknown;
  range: (ref: RangeRef) => unknown[][];
}

/**
 * One parser serves every evaluator.
 *
 * Building a ``FormulaParser`` costs milliseconds (it constructs a grammar)
 * and an evaluator is rebuilt on every edit. Its hooks dispatch through
 * {@link activeHooks} to whichever evaluator is parsing: evaluation is
 * synchronous, and no parse starts another (a formula cell is worked out
 * before the formula reading it is parsed, see {@link createEvaluator}).
 */
let sharedParser: FormulaParser | null = null;
let activeHooks: ReferenceHooks | null = null;

const formulaParser = (): FormulaParser => {
  sharedParser ??= new FormulaParser({
    onCell: (ref) => (activeHooks ? activeHooks.cell(ref) : new FormulaError(REF_ERROR)),
    onRange: (ref) => (activeHooks ? activeHooks.range(ref) : [[new FormulaError(REF_ERROR)]]),
    functions: CUSTOM_FUNCTIONS,
  });
  return sharedParser;
};

/**
 * Give a bare decimal literal its leading zero (``.7`` → ``0.7``), which
 * Excel and Sheets accept but the library's lexer rejects. A ``.`` counts
 * as one when a digit follows and no name or number precedes it; string
 * literals and quoted sheet names are passed through untouched.
 */
const padBareDecimals = (body: string): string => {
  let out = "";
  let quote: string | null = null;
  for (let i = 0; i < body.length; i++) {
    const ch = body[i];
    // A doubled (escaped) quote closes and reopens, which leaves it quoted.
    if (quote) {
      if (ch === quote) quote = null;
    } else if (ch === '"' || ch === "'") {
      quote = ch;
    } else if (ch === "." && /\d/.test(body[i + 1] ?? "") && !/[\w.]/.test(body[i - 1] ?? "")) {
      out += "0";
    }
    out += ch;
  }
  return out;
};

const asWorkbook = (
  source: ReadonlyMap<string, CellValue> | EvaluatorWorkbook
): EvaluatorWorkbook =>
  source instanceof Map
    ? {
        sheets: [{ id: DEFAULT_SHEET_ID, name: LONE_SHEET_NAME, cells: source }],
        activeSheetId: DEFAULT_SHEET_ID,
      }
    : (source as EvaluatorWorkbook);

/** One sheet's part of an evaluator: its cells, the formulas worked out so
 *  far, and those begun and not finished. A formula that reads one of the
 *  latter is part of a cycle. */
interface SheetState {
  sheet: EvaluatorSheet;
  results: Map<string, CellResult>;
  started: Set<string>;
}

/** A formula cell waiting to be worked out. */
interface Waiting {
  state: SheetState;
  row: number;
  col: number;
}

/**
 * An evaluator over one snapshot of the workbook.
 *
 * A formula is parsed only once every formula cell it reads is worked out.
 * When a parse reads one that isn't, the parse stops, the cells it read go
 * on a stack above it, and it is parsed again once they are done; a range
 * hands over all of its unfinished cells at once. So a chain of 10,000
 * formulas, each reading the one above, is worked out in a loop rather
 * than 10,000 parses deep, and a cell is read only where the formula's own
 * logic reads it (``IF`` reads one branch), which keeps cycle detection
 * exact: a formula reading a cell whose parse has begun and not finished
 * is in a cycle.
 */
export const createEvaluator = (
  source: ReadonlyMap<string, CellValue> | EvaluatorWorkbook
): Evaluator => {
  const workbook = asWorkbook(source);
  const byId = new Map<SheetId, SheetState>();
  const byName = new Map<string, SheetState>();
  for (const sheet of workbook.sheets) {
    const state: SheetState = { sheet, results: new Map(), started: new Set() };
    byId.set(sheet.id, state);
    // First sheet wins a duplicated name — names are kept unique on write,
    // so this only matters for a snapshot that arrived malformed.
    if (!byName.has(sheetNameKey(sheet.name))) byName.set(sheetNameKey(sheet.name), state);
  }
  const activeId = byId.has(workbook.activeSheetId)
    ? workbook.activeSheetId
    : (workbook.sheets[0]?.id ?? DEFAULT_SHEET_ID);

  let spent = 0;
  const spend = (units: number): void => {
    spent += units;
    if (spent > WORK_BUDGET) throw STOP;
  };

  // The last row and column (1-based) holding a value on any sheet, worked
  // out the first time a range needs it.
  let filled: { rows: number; cols: number } | null = null;
  const filledExtent = (): { rows: number; cols: number } => {
    if (!filled) {
      filled = { rows: 0, cols: 0 };
      for (const { cells } of workbook.sheets) {
        const used = usedRange(cells);
        if (!used) continue;
        filled.rows = Math.max(filled.rows, used.r2 + 1);
        filled.cols = Math.max(filled.cols, used.c2 + 1);
      }
    }
    return filled;
  };

  // The sheet whose formula is being parsed. The library fills a bare
  // reference's ``sheet`` in from the position we pass, so this is only the
  // fallback — but "the formula's own sheet" is the right answer, and the
  // *active* sheet would be the wrong one for a formula the user isn't
  // looking at.
  let current: SheetState | undefined;
  // The unfinished formula cells the parse in progress has read.
  const waiting: Waiting[] = [];

  const sheetNamed = (name: string | undefined): SheetState | undefined =>
    name === undefined ? current : byName.get(sheetNameKey(name));

  // One cell (0-based) as a formula reads it. Errors are FormulaError
  // instances so the library propagates them through arithmetic, exactly
  // like Excel. An unfinished formula cell is noted in ``waiting``, for the
  // hook to stop the parse once it has noted all it reads.
  const read = (
    state: SheetState | undefined,
    row: number,
    col: number
  ): CellValue | FormulaError => {
    if (!state) return new FormulaError(REF_ERROR);
    const key = keyOf(row, col);
    const raw = state.sheet.cells.get(key) ?? null;
    if (!isFormula(raw)) return literal(raw);
    const done = state.results.get(key);
    if (done) return done.error ? new FormulaError(done.error) : done.value;
    if (state.started.has(key)) return new FormulaError(CYCLE_ERROR);
    waiting.push({ state, row, col });
    return null;
  };

  const hooks: ReferenceHooks = {
    cell: ({ sheet, row, col }) => {
      spend(1);
      const value = read(sheetNamed(sheet), row - 1, col - 1);
      if (waiting.length > 0) throw STOP;
      return value;
    },
    range: ({ sheet, from, to }) => {
      // A range past the sheet's ceiling, as a whole column (``A:A``) or
      // row (``1:1``) is, stops at the last row or column holding a value
      // on any sheet, so a range keeps its shape whichever sheet it names.
      const lastRow = to.row > MAX_ROWS ? Math.max(from.row, filledExtent().rows) : to.row;
      const lastCol = to.col > MAX_COLS ? Math.max(from.col, filledExtent().cols) : to.col;
      spend((lastRow - from.row + 1) * (lastCol - from.col + 1));
      const state = sheetNamed(sheet);
      const grid: (CellValue | FormulaError)[][] = [];
      for (let r = from.row; r <= lastRow; r++) {
        const line: (CellValue | FormulaError)[] = [];
        for (let c = from.col; c <= lastCol; c++) line.push(read(state, r - 1, c - 1));
        grid.push(line);
      }
      if (waiting.length > 0) throw STOP;
      return grid;
    },
  };

  const settle = (root: Waiting): void => {
    const stack = [root];
    while (stack.length > 0) {
      const { state, row, col } = stack[stack.length - 1];
      const key = keyOf(row, col);
      if (state.results.has(key)) {
        stack.pop();
        continue;
      }
      const formula = String(state.sheet.cells.get(key));
      const again = state.started.has(key);
      state.started.add(key);
      current = state;
      activeHooks = hooks;
      waiting.length = 0;
      let result: CellResult;
      try {
        if (again) spend(formula.length);
        // Positions are 1-based, and ``sheet`` is what an unqualified
        // reference inside this formula resolves against — the sheet the
        // formula itself lives on, not the one the user is looking at.
        const parsed = formulaParser().parse(padBareDecimals(formula.slice(1)), {
          row: row + 1,
          col: col + 1,
          sheet: state.sheet.name,
        });
        result = toCellResult(parsed);
      } catch (e) {
        result = { value: null, error: errorToken(e) };
      } finally {
        activeHooks = null;
      }
      if (waiting.length > 0) {
        // Work out what it read first, in the order it read them, then
        // parse it again.
        for (let i = waiting.length - 1; i >= 0; i--) stack.push(waiting[i]);
        continue;
      }
      state.started.delete(key);
      // A function we can't evaluate takes the value the cell shows, so a
      // formula reading the cell sees it too; an error the app saved is one.
      const cached = state.sheet.cached?.get(key);
      if (result.error === "#NAME?" && cached !== undefined) {
        result =
          typeof cached === "string" && SAVED_ERRORS.has(cached)
            ? { value: null, error: cached }
            : { value: cached, error: null };
      }
      state.results.set(key, result);
      stack.pop();
    }
  };

  const evaluate = (row: number, col: number, sheetId: SheetId = activeId): CellResult => {
    const state = byId.get(sheetId);
    if (!state) return { value: null, error: REF_ERROR };
    const key = keyOf(row, col);
    const raw = state.sheet.cells.get(key) ?? null;
    if (!isFormula(raw)) return { value: literal(raw), error: null };
    if (!state.results.has(key)) settle({ state, row, col });
    return state.results.get(key) ?? { value: null, error: GENERIC_ERROR };
  };

  return { evaluate };
};

/** Map a thrown parse error to an Excel-style token. The library raises a
 *  generic ``#ERROR!`` for an unimplemented/unknown function; surface that
 *  as ``#NAME?`` to match Excel and read better in the grid. */
const errorToken = (e: unknown): string => {
  if (e instanceof FormulaError) {
    if (/is not implemented/i.test(e.message)) return "#NAME?";
    return e.name;
  }
  return GENERIC_ERROR;
};

/** Normalize whatever ``parser.parse`` returns into a {@link CellResult}. */
const toCellResult = (parsed: unknown): CellResult => {
  if (parsed instanceof FormulaError) return { value: null, error: parsed.name };
  // A range/array result used where a scalar is expected: take the
  // top-left, matching Excel's implicit intersection well enough for v1.
  if (Array.isArray(parsed)) return toCellResult(parsed[0]?.[0] ?? null);
  if (isScalar(parsed)) return { value: parsed, error: null };
  return { value: null, error: "#VALUE!" };
};
