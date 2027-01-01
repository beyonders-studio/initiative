/**
 * Parser-free formula helpers.
 *
 * Kept separate from ``formula.ts`` (the evaluator) so the shared document,
 * the server's rendering and the clipboard can rewrite references without
 * pulling the formula engine into their import graph. The only thing shared between the two is the trivial
 * {@link isFormula} predicate.
 *
 * References may be sheet-qualified (``Sheet2!A1``, ``'Q1 Actuals'!A1:B3``),
 * and span cells, whole columns (``A:C``) or whole rows (``2:5``). A single
 * {@link matchReferenceAt} probe recognizes them all, so the rewriting walk
 * and the highlighting walk can never drift apart.
 */

import type { Axis } from "@/lib/spreadsheet/axis";
import { type CellValue, colIndexToLetter, letterToColIndex } from "@/lib/spreadsheet/coords";
import { formatSheetPrefix, type SheetId, unquoteSheetName } from "@/lib/spreadsheet/sheets";

/** A cell holds a formula when its value is a string beginning with "=". */
export const isFormula = (value: CellValue | undefined): value is string =>
  typeof value === "string" && value.startsWith("=");

// A1-style cell reference: optional ``$`` before the column letters and
// before the row digits (``A1``, ``$A1``, ``A$1``, ``$A$1``). Anchored so
// we can probe a single position in the scan below. More letters than a
// column has are a name (``Table1``).
const CELL_AT_START = /^(\$?)([A-Za-z]{1,3})(\$?)(\d+)/;
// One end of a whole-column (``A:C``) or whole-row (``2:5``) range.
const COLUMN_AT_START = /^(\$?)([A-Za-z]{1,3})/;
const ROW_AT_START = /^(\$?)(\d+)/;

// A sheet qualifier: a bare identifier or a ``'``-quoted name (with ``''``
// escaping), followed by ``!``. Mirrors ``quoteSheetName`` in sheets.ts and
// the Sheet / SheetQuoted tokens of the evaluator's grammar.
const SHEET_PREFIX_SRC =
  "(?:'((?:[^']|'')+)'|([A-Za-z_\\u007F-\\uFFFF][A-Za-z0-9_.\\u007F-\\uFFFF]*))!";
const SHEET_PREFIX_AT_START = new RegExp(`^${SHEET_PREFIX_SRC}`);

// Characters that, when they immediately precede or follow a candidate
// match, mean it's part of a longer identifier (a function name like
// ``LOG10``, a defined name, a decimal literal) rather than a standalone
// cell reference. ``(`` after the match marks a function call.
const IDENT_CHAR = /[A-Za-z0-9_.$]/;

/** A matched ref is bogus if what follows it would extend it into a longer
 *  identifier or a function call. ``undefined`` (end of input) is fine. */
const isIdentTail = (c: string | undefined): boolean => {
  const x = c ?? "";
  return x === "(" || IDENT_CHAR.test(x);
};

/** What a reference covers: one cell (or a cell range), whole columns or
 *  whole rows. */
type RefKind = "cell" | "column" | "row";

/** One endpoint of a matched reference. A whole-column endpoint has no row
 *  (``row === null``), a whole-row one no column. */
interface RefEndpoint {
  colAbs: string;
  /** 0-based, or ``null`` for a whole-row endpoint. */
  col: number | null;
  rowAbs: string;
  row: number | null;
  /** The qualifier exactly as written, ``!`` included — ``"Sheet2!"``,
   *  ``"'Q1 Actuals'!"`` — or ``""`` for a local reference. */
  prefixText: string;
  /** The decoded (unquoted) sheet name, or ``null`` for a local ref. */
  sheet: string | null;
  /** How much of the formula the endpoint spans. */
  length: number;
}

/** A reference token located in a formula body: one cell, or a range whose
 *  qualifier (when present) is written on its first endpoint. */
interface RefMatch {
  start: RefEndpoint;
  /** The second endpoint of a range, else ``null`` (only a cell can stand
   *  alone). */
  end: RefEndpoint | null;
  /** How much of the text the whole token spans. */
  length: number;
}

const matchEndpointAt = (body: string, i: number, kind: RefKind): RefEndpoint | null => {
  const prefixMatch = SHEET_PREFIX_AT_START.exec(body.slice(i));
  const prefixText = prefixMatch ? prefixMatch[0] : "";
  const rest = body.slice(i + prefixText.length);
  const sheet = prefixMatch ? unquoteSheetName(prefixMatch[1] ?? prefixMatch[2]) : null;
  if (kind === "cell") {
    const m = CELL_AT_START.exec(rest);
    if (!m || isIdentTail(rest[m[0].length]) || Number(m[4]) < 1) return null;
    return {
      colAbs: m[1],
      col: letterToColIndex(m[2]),
      rowAbs: m[3],
      row: Number(m[4]) - 1,
      prefixText,
      sheet,
      length: prefixText.length + m[0].length,
    };
  }
  const m = (kind === "column" ? COLUMN_AT_START : ROW_AT_START).exec(rest);
  // A range end runs into ``:`` or the end of its token, never on into a
  // longer name (``AB1`` is a cell, ``SUM(`` a call).
  if (!m || isIdentTail(rest[m[0].length])) return null;
  const at = kind === "column" ? letterToColIndex(m[2]) : Number(m[2]) - 1;
  if (at < 0) return null;
  return {
    colAbs: kind === "column" ? m[1] : "",
    col: kind === "column" ? at : null,
    rowAbs: kind === "row" ? m[1] : "",
    row: kind === "row" ? at : null,
    prefixText,
    sheet,
    length: prefixText.length + m[0].length,
  };
};

const matchReferenceAt = (body: string, i: number): RefMatch | null => {
  // Only probe at an identifier boundary so the ``A1`` inside ``FOO_A1``
  // (or a column-letter run that's really a function name) isn't matched.
  const prev = i > 0 ? body[i - 1] : "";
  if (IDENT_CHAR.test(prev)) return null;
  for (const kind of ["cell", "column", "row"] as const) {
    const start = matchEndpointAt(body, i, kind);
    if (!start) continue;
    const afterStart = i + start.length;
    const end = body[afterStart] === ":" ? matchEndpointAt(body, afterStart + 1, kind) : null;
    if (end) return { start, end, length: start.length + 1 + end.length };
    if (kind === "cell") return { start, end: null, length: start.length };
  }
  return null;
};

/** One endpoint as A1 text, at ``row`` / ``col`` (``null`` = the part it
 *  doesn't have), behind ``prefix``. */
const endpointText = (
  endpoint: RefEndpoint,
  row: number | null,
  col: number | null,
  prefix = endpoint.prefixText
): string =>
  `${prefix}${col === null ? "" : `${endpoint.colAbs}${colIndexToLetter(col)}`}${
    row === null ? "" : `${endpoint.rowAbs}${row + 1}`
  }`;

/** The text a matched reference was written as, endpoint by endpoint. */
const asWritten = (match: RefMatch, prefix?: string): string => {
  const start = endpointText(match.start, match.start.row, match.start.col, prefix);
  return match.end ? `${start}:${endpointText(match.end, match.end.row, match.end.col)}` : start;
};

/** Where the quoted run that opens at ``at`` ends: past its closing quote, a
 *  doubled one being the quote itself. */
export const quoteEnd = (formula: string, at: number): number => {
  for (let i = at + 1; i < formula.length; i++) {
    if (formula[i] !== formula[at]) continue;
    if (formula[i + 1] !== formula[at]) return i + 1;
    i++;
  }
  return formula.length;
};

/** Where the bracket that opens at ``at`` ends: past the one that closes it,
 *  an apostrophe taking the next character as it is. */
export const bracketEnd = (formula: string, at: number): number => {
  let open = 0;
  for (let i = at; i < formula.length; i++) {
    if (formula[i] === "'") i++;
    else if (formula[i] === "[") open++;
    else if (formula[i] === "]" && --open === 0) return i + 1;
  }
  return formula.length;
};

/** A formula's body (after ``=``) in runs: code, where references are, and
 *  string literals (``""`` escaping) and what a table's name has in brackets
 *  (``Sales[Amount]``, ``table-refs.ts``), where they aren't. A quoted sheet
 *  name (``'Q1 "Actuals"'!``, ``''`` escaping) is code, quotes and all. */
const formulaRuns = (formula: string): { code: boolean; text: string; at: number }[] => {
  const runs: { code: boolean; text: string; at: number }[] = [];
  let start = 1;
  const cut = (end: number, code: boolean) => {
    if (end > start) runs.push({ code, text: formula.slice(start, end), at: start });
    start = end;
  };
  for (let i = 1; i < formula.length; ) {
    if (formula[i] === "'") i = quoteEnd(formula, i);
    else if (formula[i] === '"' || formula[i] === "[") {
      cut(i, true);
      i = (formula[i] === '"' ? quoteEnd : bracketEnd)(formula, i);
      cut(i, false);
    } else i++;
  }
  cut(formula.length, true);
  return runs;
};

/** Every reference in a formula outside its string literals, with where it
 *  starts in the formula. Only probes at identifier boundaries, so a function
 *  name (``LOG10``) or a name like ``FOO_A1`` is never taken for one. */
const referencesIn = (formula: string): { match: RefMatch; at: number }[] => {
  const out: { match: RefMatch; at: number }[] = [];
  for (const run of formulaRuns(formula)) {
    for (let i = 0; run.code && i < run.text.length; ) {
      const match = matchReferenceAt(run.text, i);
      if (match) out.push({ match, at: run.at + i });
      i += match ? match.length : 1;
    }
  }
  return out;
};

/** A formula with each code run rewritten by ``rewrite``. */
const rewriteCode = (formula: string, rewrite: (code: string) => string): string =>
  `=${formulaRuns(formula)
    .map((run) => (run.code ? rewrite(run.text) : run.text))
    .join("")}`;

/**
 * Rewrite every reference in a formula through ``map``, which returns its
 * replacement text, or ``null`` when it no longer exists (``#REF!``, which
 * drops the qualifier along with it: ``Sheet2!#REF!`` isn't valid input to
 * the evaluator's grammar). Non-formula input is returned unchanged.
 */
const scanReferences = (formula: string, map: (match: RefMatch) => string | null): string => {
  if (!isFormula(formula)) return formula;
  let out = "";
  let last = 0;
  for (const { match, at } of referencesIn(formula)) {
    out += formula.slice(last, at) + (map(match) ?? "#REF!");
    last = at + match.length;
  }
  return out + formula.slice(last);
};

/**
 * Translate every *relative* reference in a formula by ``rowDelta`` /
 * ``colDelta`` — the copy/fill semantics of a spreadsheet. A ``$`` marker
 * pins that component in place (``$A$1`` never moves; ``A$1`` moves only by
 * column; ``$A1`` only by row). A reference pushed off the grid (negative
 * row or column) becomes ``#REF!``, and a range collapses to ``#REF!`` if
 * either endpoint does. Non-formula input is returned unchanged.
 *
 * Sheet-qualified references translate their coordinates like any other and
 * keep pointing at the same sheet, matching Excel: copying ``=Sheet2!A1``
 * one row down gives ``=Sheet2!A2``.
 */
export const translateFormula = (formula: string, rowDelta: number, colDelta: number): string =>
  scanReferences(formula, (match) => {
    const moved = (endpoint: RefEndpoint): string | null => {
      const row = endpoint.row === null ? null : endpoint.row + (endpoint.rowAbs ? 0 : rowDelta);
      const col = endpoint.col === null ? null : endpoint.col + (endpoint.colAbs ? 0 : colDelta);
      if ((row !== null && row < 0) || (col !== null && col < 0)) return null;
      return endpointText(endpoint, row, col);
    };
    const start = moved(match.start);
    const end = match.end ? moved(match.end) : "";
    if (start === null || end === null) return null;
    return match.end ? `${start}:${end}` : start;
  });

/**
 * Name ``sheetName`` on every reference that named no sheet.
 *
 * An unqualified reference means "the sheet this formula lives on", so a
 * formula that *moves* to another sheet — a cut and paste across tabs —
 * would silently start reading the target sheet's cells. Spelling the
 * source sheet out keeps it pointing at the data it was pointing at, which
 * is what a move means.
 *
 * The qualifier goes on a range's left endpoint only (``Sheet1!A1:B3``),
 * matching how a range is written everywhere else. References that already
 * name a sheet are left exactly as they were.
 */
export const qualifyLocalReferences = (formula: string, sheetName: string): string =>
  scanReferences(formula, (match) =>
    asWritten(match, match.start.sheet === null ? formatSheetPrefix(sheetName) : undefined)
  );

// ---------------------------------------------------------------------------
// Stored form: references by row and column id.
// ---------------------------------------------------------------------------

/** How a formula's references find their sheets: by name as A1 text spells
 *  them, by id as the shared document stores them. */
export interface FormulaSheets {
  /** The sheet the formula lives on. */
  own: SheetId;
  /** The sheet a name spells, compared as formulas compare names. */
  idOf: (name: string) => SheetId | undefined;
  /** A sheet's name and its row and column order, or ``undefined`` once it is
   *  gone. */
  sheet: (id: SheetId) => { name: string; rows: Axis; cols: Axis } | undefined;
}

// A stored reference: `` `[sheetId!][$]rowId.[$]colId` `` between backticks,
// which no formula uses. A whole column has no row id, a whole row no
// column id.
const STORED_REF = /^`(?:([A-Za-z0-9_-]+)!)?(\$?)([A-Za-z0-9]*)\.(\$?)([A-Za-z0-9]*)`/;

/**
 * A formula as the shared document stores it: every reference by the ids of
 * its row and column (and sheet, when it names one), so inserting, deleting
 * or moving lines never has to rewrite it. A reference to a sheet that
 * doesn't exist is kept as written.
 */
export const storeFormula = (formula: string, sheets: FormulaSheets): string =>
  scanReferences(formula, (match) => {
    const id = match.start.sheet === null ? sheets.own : sheets.idOf(match.start.sheet);
    const target = id === undefined ? undefined : sheets.sheet(id);
    if (id === undefined || !target) return asWritten(match);
    const stored = (endpoint: RefEndpoint, qualified: boolean) =>
      `\`${qualified ? `${id}!` : ""}${endpoint.rowAbs}${
        endpoint.row === null ? "" : target.rows.idAt(endpoint.row)
      }.${endpoint.colAbs}${endpoint.col === null ? "" : target.cols.idAt(endpoint.col)}\``;
    const start = stored(match.start, match.start.sheet !== null);
    return match.end ? `${start}:${stored(match.end, false)}` : start;
  });

/**
 * A stored formula as people read and the evaluator parses it, in A1. A
 * reference whose sheet, row or column is gone reads ``#REF!``; a range with
 * one end gone shrinks to what is left of it, as in Excel.
 */
export const showFormula = (stored: string, sheets: FormulaSheets): string => {
  if (!isFormula(stored)) return stored;
  // A lone reference needs its own line; a range spans what lies between its
  // ends now, in either order (a sort can swap them), narrowed where an end
  // is gone. An endpoint without the part (a whole column's row) spans all.
  const lines = (
    axis: Axis,
    start: string,
    end: string | undefined
  ): [number, number, boolean] | null => {
    if (!start) return [0, 0, false];
    if (end === undefined) {
      const pos = axis.positionOf(start);
      return pos === null ? null : [pos, pos, false];
    }
    return axis.span(start, end);
  };
  const show = (text: string): string => {
    let out = "";
    let i = 0;
    while (i < text.length) {
      const first = text[i] === "`" ? STORED_REF.exec(text.slice(i)) : null;
      if (!first) {
        out += text[i];
        i++;
        continue;
      }
      i += first[0].length;
      const second = text[i] === ":" ? STORED_REF.exec(text.slice(i + 1)) : null;
      if (second) i += 1 + second[0].length;
      const target = sheets.sheet(first[1] ?? sheets.own);
      const rows = target ? lines(target.rows, first[3], second?.[3]) : null;
      const cols = target ? lines(target.cols, first[5], second?.[5]) : null;
      if (!target || !rows || !cols) {
        out += "#REF!";
        continue;
      }
      const prefix = first[1] ? formatSheetPrefix(target.name) : "";
      const ends = second ? [first, second] : [first];
      const [rowFrom, rowTo, rowsSwapped] = rows;
      const [colFrom, colTo, colsSwapped] = cols;
      out += ends
        .map((m, n) => {
          // Each end's ``$`` stays with its line, wherever that now lies.
          const rowAbs = ends[rowsSwapped ? 1 - n : n][2];
          const colAbs = ends[colsSwapped ? 1 - n : n][4];
          const col = colIndexToLetter(n === 0 ? colFrom : colTo);
          const row = (n === 0 ? rowFrom : rowTo) + 1;
          return `${n === 0 ? prefix : ""}${m[5] ? `${colAbs}${col}` : ""}${m[3] ? `${rowAbs}${row}` : ""}`;
        })
        .join(":");
    }
    return out;
  };
  return rewriteCode(stored, show);
};

/** Where a moved cell went: its sheet, row id and column id. */
export interface MovedCell {
  sheet: SheetId;
  row: string;
  col: string;
}

/**
 * Point a stored formula's references at cells that moved, as a cut and
 * paste moves them: ``moved`` gives a cell's new place, or ``null`` for one
 * that stayed. A range follows only when both its corners do, as in Excel;
 * whole columns and rows stay where they are. ``own`` is the sheet the
 * formula lives on, which a reference that names none means.
 */
export const moveStoredReferences = (
  stored: string,
  own: SheetId,
  moved: (sheet: SheetId, row: string, col: string) => MovedCell | null
): string => {
  if (!isFormula(stored)) return stored;
  const ref = new RegExp(`${STORED_REF.source.slice(1)}(?::${STORED_REF.source.slice(1)})?`, "g");
  return rewriteCode(stored, (code) =>
    code.replace(ref, (whole, sheet, rAbs, row, cAbs, col, _s2, r2Abs, row2, c2Abs, col2) => {
      const from = sheet ?? own;
      if (!row || !col || (row2 !== undefined && (!row2 || !col2))) return whole;
      const a = moved(from, row, col);
      const b = row2 === undefined ? a : moved(from, row2, col2);
      if (!a || !b || a.sheet !== b.sheet) return whole;
      const qualifier = sheet || a.sheet !== own ? `${a.sheet}!` : "";
      const first = `\`${qualifier}${rAbs}${a.row}.${cAbs}${a.col}\``;
      return row2 === undefined ? first : `${first}:\`${r2Abs}${b.row}.${c2Abs}${b.col}\``;
    })
  );
};

// ---------------------------------------------------------------------------
// Reference extraction (read-only) for the formula editor's live highlights.
// ---------------------------------------------------------------------------

/**
 * Palette for the editor's reference highlights. The same index colors a
 * reference's outline box on the grid and its text in the formula input, and
 * is reused for repeated identical references (Excel behavior). Index with
 * ``colorIndex % FORMULA_REF_COLORS.length``.
 */
export const FORMULA_REF_COLORS = [
  "#1a73e8",
  "#188038",
  "#a142f4",
  "#e8710a",
  "#d93025",
  "#12a4af",
  "#c5221f",
  "#9334e6",
];

/** One reference (or ``A1:B3`` range) located inside a formula string. */
export interface FormulaRefToken {
  /** The matched text, e.g. ``A1``, ``$A$1:B3``, or ``Sheet2!A1``. */
  text: string;
  /** Character offset of the token in the full formula (including the leading "="). */
  start: number;
  /** Exclusive end offset. */
  end: number;
  /** Normalized bounding box (0-based, top-left .. bottom-right). */
  r1: number;
  c1: number;
  r2: number;
  c2: number;
  /** The sheet the reference names, or ``null`` when it's local to the
   *  formula's own sheet. The grid only outlines a token whose sheet is
   *  the one currently on screen. */
  sheet: string | null;
  /** Stable index into {@link FORMULA_REF_COLORS}, shared by identical refs. */
  colorIndex: number;
}

/**
 * Locate every reference / range in a formula and return its character span
 * and grid box, for the editor's live highlighting. Shares
 * {@link referencesIn} with the rewrites, so the walks agree by
 * construction. A whole-column or whole-row range covers every line across.
 * Non-formula input yields an empty array.
 *
 * ``colorIndex`` is assigned per unique reference text in order of first
 * appearance, so ``=A1+A1`` colors both ``A1`` tokens identically.
 */
export const extractReferences = (formula: string): FormulaRefToken[] => {
  if (!isFormula(formula)) return [];
  const colorByText = new Map<string, number>();
  return referencesIn(formula).map(({ match, at }) => {
    const text = formula.slice(at, at + match.length);
    const start = match.start;
    const end = match.end ?? start;
    const span = (a: number | null, b: number | null) =>
      a === null || b === null ? [0, Number.MAX_SAFE_INTEGER] : [Math.min(a, b), Math.max(a, b)];
    const [r1, r2] = span(start.row, end.row);
    const [c1, c2] = span(start.col, end.col);
    let colorIndex = colorByText.get(text);
    if (colorIndex === undefined) {
      colorIndex = colorByText.size;
      colorByText.set(text, colorIndex);
    }
    return {
      text,
      start: at,
      end: at + match.length,
      r1,
      c1,
      r2,
      c2,
      sheet: start.sheet,
      colorIndex,
    };
  });
};

/**
 * Where (if anywhere) a clicked cell's reference should land in the formula
 * draft, given the caret position — the editor's "point mode" decision.
 *
 * - ``insert``: the caret follows a token that expects an operand (``=``, an
 *   operator, ``(``, ``,`` or ``:``) — splice a fresh reference there.
 * - ``replace``: the caret sits just after a reference that itself follows an
 *   operand-accepting token — clicking moves that reference (Excel behavior).
 * - ``none``: the caret is mid-literal/value — the click should commit the
 *   edit normally instead.
 */
export type InsertTarget =
  | { kind: "none" }
  | { kind: "insert"; at: number }
  | { kind: "replace"; start: number; end: number };

// Final char of the (whitespace-trimmed) text before the caret that means a
// reference may follow.
const REF_ACCEPTING_END = /[=(,:+\-*/^&<>%]$/;
// A trailing reference (or range), sheet qualifier included, at the end of
// the pre-caret text.
const TRAILING_A1 = `(?:${SHEET_PREFIX_SRC})?\\$?[A-Za-z]+\\$?\\d+`;
const TRAILING_REF = new RegExp(`(${TRAILING_A1}(?::${TRAILING_A1})?)$`);

export const referenceInsertTarget = (draft: string, caret: number): InsertTarget => {
  if (!isFormula(draft)) return { kind: "none" };
  const before = draft.slice(0, caret);
  const trimmed = before.replace(/\s+$/, "");
  if (REF_ACCEPTING_END.test(trimmed)) return { kind: "insert", at: caret };
  const refMatch = TRAILING_REF.exec(trimmed);
  if (refMatch) {
    const start = trimmed.length - refMatch[1].length;
    const charBefore = start > 0 ? trimmed[start - 1] : "";
    // The leading "=" (start === 1) or any operand-accepting char before the
    // reference means the user is still pointing — clicking moves the ref.
    if (start === 1 || REF_ACCEPTING_END.test(charBefore)) {
      return { kind: "replace", start, end: trimmed.length };
    }
  }
  return { kind: "none" };
};
