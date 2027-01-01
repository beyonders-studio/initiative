/**
 * The spreadsheet clipboard: one representation for copy and cut alike.
 *
 * The OS clipboard can only carry text, and the text a spreadsheet writes is
 * computed values — that is what makes a copied block paste usefully into a
 * mail or a chat. But it is lossy: a formula arrives as the number it
 * happened to evaluate to, and formatting doesn't arrive at all. So a
 * {@link Clip} keeps the block as it really is — raw cells, formulas
 * included, with their formatting — alongside the exact text handed to the
 * OS. A paste compares the incoming text against that copy: if they match,
 * the clipboard still holds our block and the rich version is used; if they
 * differ, the user copied something else somewhere else and the text is
 * parsed as ordinary data.
 *
 * Copy and cut differ in exactly one way, and it's the way Excel differs:
 *
 * - **copy** translates relative references by how far the block moved, so
 *   a column of ``=A1*2`` pasted three rows down reads ``=A4*2``. ``$``
 *   pins, as everywhere else.
 * - **cut** is a move: references are kept verbatim, because the formula
 *   should go on meaning what it meant. Crossing sheets, "verbatim" needs
 *   help — an unqualified reference means "this sheet", which is a
 *   different sheet after the move — so those are qualified to the sheet
 *   the block came from.
 *
 * Pure module: the caller reads cells through the accessors it supplies and
 * applies the returned writes inside its own transaction.
 */

import { MAX_COLS } from "@/lib/spreadsheet/bounds";
import {
  type CellRange,
  type CellValue,
  keyOf,
  parseKey,
  rangeContains,
  rangeSize,
} from "@/lib/spreadsheet/coords";
import type { CellResult } from "@/lib/spreadsheet/formula";
import {
  isFormula,
  qualifyLocalReferences,
  translateFormula,
} from "@/lib/spreadsheet/formula-refs";
import type { SheetId } from "@/lib/spreadsheet/sheets";
import type { CellFmt } from "@/lib/spreadsheet/styles";

export type ClipMode = "copy" | "cut";

export interface Clip {
  mode: ClipMode;
  /** The sheet the block came from, so a cut still knows what to clear and
   *  which sheet its unqualified references belong to after a tab switch. */
  sheetId: SheetId;
  /** That sheet's name at the time of the copy — what a qualified
   *  reference has to spell. */
  sheetName: string;
  /** Where it came from, in the source sheet's coordinates. */
  origin: CellRange;
  /** Raw cell values keyed by offset from the block's top-left, so
   *  ``"0:0"`` is the top-left cell whatever ``origin`` is. */
  cells: Record<string, CellValue>;
  /** Per-cell formatting under the same offset keys. */
  styles: Record<string, CellFmt>;
  /** Merged blocks inside the block, in offset coordinates. */
  merges: CellRange[];
  /** Exactly what was written to the OS clipboard. A paste uses it to tell
   *  whether the clipboard still holds this block. */
  text: string;
  /** Whether {@link text} actually reached the OS clipboard. A copy sets it
   *  synchronously from its own event; a cut has to ask, and can be told
   *  no. See {@link clipMatchesClipboard}. */
  textOnClipboard?: boolean;
}

/** How a clip reads the sheet it is being taken from. */
export interface ClipReader {
  /** The stored value — a formula stays ``"=..."``. */
  raw: (row: number, col: number) => CellValue;
  /** The formatting that cell carries in its own right. */
  style: (row: number, col: number) => CellFmt | undefined;
  /** What the cell shows — a formula's computed value or error token. This
   *  is what leaves for the OS clipboard. */
  display: (row: number, col: number) => CellValue;
}

const offsetKey = (row: number, col: number, origin: CellRange): string =>
  keyOf(row - origin.r1, col - origin.c1);

/** Serialize a rectangle to TSV of displayed values — the convention every
 *  other spreadsheet writes and reads. A value holding a tab, a line break
 *  or a quote is quoted, its quotes doubled, so it stays one cell. */
export const rangeToTsv = (range: CellRange, display: ClipReader["display"]): string => {
  const lines: string[] = [];
  for (let r = range.r1; r <= range.r2; r++) {
    const cols: string[] = [];
    for (let c = range.c1; c <= range.c2; c++) {
      const value = display(r, c);
      const text = value == null ? "" : String(value);
      cols.push(/[\t\n\r"]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text);
    }
    lines.push(cols.join("\t"));
  }
  return lines.join("\n");
};

/** How a block reads as HTML: what each cell shows, its look as CSS
 *  declarations, the span of a merged block it starts (``null`` for a cell a
 *  block covers), and the size of each line. */
export interface HtmlReader {
  display: ClipReader["display"];
  css: (row: number, col: number) => string;
  /** The look without what the cell's table draws on it, for a paste into
   *  another of our sheets; ``null`` where the two are the same. */
  ownCss: (row: number, col: number) => string | null;
  span: (row: number, col: number) => { rows: number; cols: number } | null;
  width: (col: number) => number;
  height: (row: number) => number;
}

/** Holds a cell's own look where its table draws more on it. */
const OWN_STYLE = "data-own-style";

const escapeHtml = (text: string): string =>
  text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

/** A cell's text as HTML shows it: a line break as ``<br>``, and a space
 *  HTML would fold into the one before it, or drop from a line's end, as a
 *  non-breaking one. */
const htmlText = (text: string): string =>
  escapeHtml(text)
    .replace(/^ | $| (?= )/gm, "&nbsp;")
    .replace(/\r\n|\r|\n/g, "<br>");

/** A block as an HTML table, the way spreadsheets and documents put a range
 *  on the clipboard for each other: each cell's look inline, merged blocks as
 *  spans, and the columns' widths and rows' heights. */
export const rangeToHtml = (range: CellRange, read: HtmlReader): string => {
  const cols: string[] = [];
  for (let c = range.c1; c <= range.c2; c++) cols.push(`<col style="width:${read.width(c)}px">`);
  const rows: string[] = [];
  for (let r = range.r1; r <= range.r2; r++) {
    const tds: string[] = [];
    for (let c = range.c1; c <= range.c2; c++) {
      const span = read.span(r, c);
      if (!span) continue;
      const value = read.display(r, c);
      const spans =
        (span.rows > 1 ? ` rowspan="${span.rows}"` : "") +
        (span.cols > 1 ? ` colspan="${span.cols}"` : "");
      const css = read.css(r, c);
      const own = read.ownCss(r, c);
      const ownAttr = own === null ? "" : ` ${OWN_STYLE}="${escapeHtml(own)}"`;
      tds.push(
        `<td${spans}${ownAttr}${css ? ` style="${escapeHtml(css)}"` : ""}>${htmlText(value == null ? "" : String(value))}</td>`
      );
    }
    rows.push(`<tr style="height:${read.height(r)}px">${tds.join("")}</tr>`);
  }
  return `<table><colgroup>${cols.join("")}</colgroup><tbody>${rows.join("")}</tbody></table>`;
};

/** One cell of a table read from clipboard HTML: where it sits in the grid
 *  the table makes, what it says, its look as CSS declarations, and how many
 *  rows and columns it spans. */
export interface HtmlCell {
  row: number;
  col: number;
  text: string;
  css: string;
  rows: number;
  cols: number;
}

/** Inline CSS for what a tag means on its own. */
const TAG_CSS: Record<string, string> = {
  B: "font-weight:700",
  STRONG: "font-weight:700",
  I: "font-style:italic",
  EM: "font-style:italic",
  U: "text-decoration:underline",
  S: "text-decoration:line-through",
  STRIKE: "text-decoration:line-through",
  DEL: "text-decoration:line-through",
};

const BLOCKS = new Set(["P", "DIV", "LI", "H1", "H2", "H3", "H4", "H5", "H6"]);

/** A cell's text as it reads: a ``<br>`` or a new paragraph starts a new
 *  line, and runs of whitespace in the markup are one space. A
 *  non-breaking space is kept, for the caller to read as a space. */
const cellText = (node: Node): string => {
  let out = "";
  for (const child of Array.from(node.childNodes)) {
    if (child.nodeType === Node.TEXT_NODE) {
      out += (child.textContent ?? "").replace(/[ \t\n\r\f]+/g, " ");
    } else if (child.nodeName === "BR") {
      out += "\n";
    } else if (child.nodeType === Node.ELEMENT_NODE) {
      const inner = cellText(child);
      out += BLOCKS.has(child.nodeName) && out && !out.endsWith("\n") ? `\n${inner}` : inner;
    }
  }
  return out;
};

/** The look of whatever wraps all of a cell's text, outermost first: a
 *  document puts a cell's bold or colour on the text inside it rather than
 *  on the cell. */
const wrapperCss = (td: Element): string[] => {
  const out: string[] = [];
  let at: Element = td;
  for (;;) {
    const elements = Array.from(at.children);
    const loose = Array.from(at.childNodes).some(
      (n) => n.nodeType === Node.TEXT_NODE && (n.textContent ?? "").trim() !== ""
    );
    if (elements.length !== 1 || loose) return out;
    at = elements[0];
    out.push(TAG_CSS[at.nodeName] ?? "", at.getAttribute("style") ?? "");
  }
};

/**
 * The first table in clipboard HTML, as a grid: Excel, Google Sheets,
 * LibreOffice and documents all put a range on the clipboard this way.
 * Excel styles its cells by class from a ``<style>`` block, the others
 * inline, and a document on the text inside, so a cell's CSS is its
 * classes', then its own, then its text's. A span reaches no further than
 * the table's rows or the sheet's columns. ``null`` when there is no table.
 */
export const readHtmlTable = (
  html: string
): { cells: HtmlCell[]; rows: number; cols: number } | null => {
  const page = new DOMParser().parseFromString(html, "text/html");
  const table = page.querySelector("table");
  if (!table) return null;
  const classes = new Map<string, string>();
  for (const style of page.querySelectorAll("style")) {
    for (const [, name, body] of (style.textContent ?? "").matchAll(/\.([\w-]+)\s*\{([^}]*)\}/g)) {
      classes.set(name, body.trim());
    }
  }
  const cells: HtmlCell[] = [];
  // For each column, the first row below the spans from earlier rows that
  // cover it.
  const coveredTo: number[] = [];
  let rows = 0;
  let cols = 0;
  const trs = Array.from(table.rows);
  trs.forEach((tr, row) => {
    let col = 0;
    for (const td of Array.from(tr.cells)) {
      while ((coveredTo[col] ?? 0) > row) col++;
      const rowSpan = Math.max(1, Math.min(td.rowSpan || 1, trs.length - row));
      const colSpan = Math.max(1, Math.min(td.colSpan || 1, MAX_COLS - col));
      for (let c = col; c < col + colSpan; c++) {
        coveredTo[c] = Math.max(coveredTo[c] ?? 0, row + rowSpan);
      }
      const fromClasses = Array.from(td.classList)
        .map((name) => classes.get(name) ?? "")
        .filter(Boolean);
      cells.push({
        row,
        col,
        text: cellText(td)
          .replace(/ *\n */g, "\n")
          .replace(/^[ \n]+|[ \n]+$/g, "")
          .replaceAll("\u00a0", " "),
        css:
          td.getAttribute(OWN_STYLE) ??
          [...fromClasses, td.getAttribute("style") ?? "", ...wrapperCss(td)]
            .filter(Boolean)
            .join(";"),
        rows: rowSpan,
        cols: colSpan,
      });
      col += colSpan;
      cols = Math.max(cols, col);
      rows = Math.max(rows, row + rowSpan);
    }
  });
  return { cells, rows, cols };
};

/**
 * What a formula's results fill a cell of ``range`` with, as a value to
 * paste. Nothing when that formula is in ``range`` too: it fills the cells
 * again where it lands, and a value there would be in its way.
 */
export const filledCells = (results: ReadonlyMap<string, CellResult>, range: CellRange) => {
  const refilled: CellRange[] = [];
  for (const [key, { fills }] of results) {
    const at = fills && parseKey(key);
    if (!at || !rangeContains(range, at[0], at[1])) continue;
    refilled.push({ r1: at[0], c1: at[1], r2: at[0] + fills[0] - 1, c2: at[1] + fills[1] - 1 });
  }
  return (row: number, col: number): CellValue => {
    const result = results.get(keyOf(row, col));
    if (!result || refilled.some((box) => rangeContains(box, row, col))) return null;
    const value = result.error ?? result.value;
    return typeof value === "string" && /^[=']/.test(value) ? `'${value}` : value;
  };
};

export const clipFromSelection = (
  mode: ClipMode,
  source: { sheetId: SheetId; sheetName: string; range: CellRange; merges?: readonly CellRange[] },
  read: ClipReader
): Clip => {
  const { range } = source;
  const inside = (m: CellRange) =>
    m.r1 >= range.r1 && m.r2 <= range.r2 && m.c1 >= range.c1 && m.c2 <= range.c2;
  const cells: Record<string, CellValue> = {};
  const styles: Record<string, CellFmt> = {};
  for (let r = range.r1; r <= range.r2; r++) {
    for (let c = range.c1; c <= range.c2; c++) {
      const key = offsetKey(r, c, range);
      const value = read.raw(r, c);
      if (value != null) cells[key] = value;
      const style = read.style(r, c);
      if (style && Object.keys(style).length > 0) styles[key] = style;
    }
  }
  return {
    mode,
    sheetId: source.sheetId,
    sheetName: source.sheetName,
    origin: range,
    cells,
    styles,
    merges: (source.merges ?? []).filter(inside).map((m) => ({
      r1: m.r1 - range.r1,
      c1: m.c1 - range.c1,
      r2: m.r2 - range.r1,
      c2: m.c2 - range.c1,
    })),
    text: rangeToTsv(range, read.display),
  };
};

/** What pasting a clip does to the workbook. */
export interface Placement {
  /** Cell writes on the target sheet, keyed by absolute ``"r:c"``. */
  cells: Record<string, CellValue>;
  /** Formatting writes on the target sheet, same keys. */
  styles: Record<string, CellFmt>;
  /** Keys to clear on {@link Clip.sheetId} — a cut's source. Empty for a
   *  copy. */
  clear: string[];
  /** The rectangle the block now occupies on the target sheet. */
  target: CellRange;
  /** The block's merged blocks, where they land. */
  merges: CellRange[];
}

/**
 * Work out what pasting ``clip`` at ``at`` writes.
 *
 * ``at`` is the top-left of the destination. A cut also reports the source
 * keys to clear, and the caller is expected to apply both halves in one
 * transaction so the move is a single undo step.
 */
export const placeClip = (
  clip: Clip,
  at: { sheetId: SheetId; row: number; col: number }
): Placement => {
  const { rows, cols } = rangeSize(clip.origin);
  const rowDelta = at.row - clip.origin.r1;
  const colDelta = at.col - clip.origin.c1;
  const crossesSheets = at.sheetId !== clip.sheetId;

  // Every cell of the rectangle, not only the ones that held something:
  // a blank in the copied block is part of what was copied, and has to
  // clear whatever it lands on rather than leave it showing through.
  const cells: Record<string, CellValue> = {};
  for (let dr = 0; dr < rows; dr++) {
    for (let dc = 0; dc < cols; dc++) {
      const source = clip.cells[keyOf(dr, dc)] ?? null;
      cells[keyOf(at.row + dr, at.col + dc)] =
        source === null
          ? null
          : moveValue(
              source,
              clip.mode,
              { rowDelta, colDelta },
              crossesSheets ? clip.sheetName : null
            );
    }
  }

  const styles: Record<string, CellFmt> = {};
  for (const [key, style] of Object.entries(clip.styles)) {
    const parsed = parseKey(key);
    if (!parsed) continue;
    styles[keyOf(at.row + parsed[0], at.col + parsed[1])] = style;
  }

  const clear: string[] = [];
  if (clip.mode === "cut") {
    for (let r = clip.origin.r1; r <= clip.origin.r2; r++) {
      for (let c = clip.origin.c1; c <= clip.origin.c2; c++) clear.push(keyOf(r, c));
    }
  }

  return {
    cells,
    styles,
    clear,
    target: { r1: at.row, c1: at.col, r2: at.row + rows - 1, c2: at.col + cols - 1 },
    merges: clip.merges.map((m) => ({
      r1: m.r1 + at.row,
      c1: m.c1 + at.col,
      r2: m.r2 + at.row,
      c2: m.c2 + at.col,
    })),
  };
};

const moveValue = (
  value: CellValue,
  mode: ClipMode,
  delta: { rowDelta: number; colDelta: number },
  qualifyWith: string | null
): CellValue => {
  if (!isFormula(value)) return value;
  // A copy re-points its relative references at the same *relative* cells.
  if (mode === "copy") return translateFormula(value, delta.rowDelta, delta.colDelta);
  // A move keeps them pointing at the same actual cells — which, landing on
  // another sheet, means saying which sheet that was.
  return qualifyWith === null ? value : qualifyLocalReferences(value, qualifyWith);
};

/**
 * Whether the OS clipboard still holds what this clip wrote to it.
 *
 * Matching text is conclusive for either mode. A cut additionally wins when
 * its text never reached the OS clipboard at all — writing it is an async
 * call that a browser may refuse, and a refused write must not turn a move
 * into a no-op. Once the text *is* out there, though, a cut is answered
 * like anything else: text copied somewhere else in the meantime is what
 * the user means to paste, and the stale marquee is the caller's to drop.
 */
export const clipMatchesClipboard = (clip: Clip | null, text: string): clip is Clip => {
  if (!clip) return false;
  if (clip.text === text) return true;
  return clip.mode === "cut" && !clip.textOnClipboard;
};
