/**
 * Reading what a person types or pastes into cells.
 *
 * {@link parseCellInput} reads one cell's text the way a spreadsheet does;
 * the CSV and clipboard readers run every cell they find through it. CSV
 * parsing wraps papaparse, which already handles quoted fields, embedded
 * commas, escaped quotes, and CRLF / LF line endings.
 */

import Papa from "papaparse";

import { dateTimeFormat } from "@/ui/lib/intl";

import { type CellValue, keyOf, parseKey } from "./coords";
import { type DateParts, dateToSerial, MAX_DECIMALS, type NumberFormat } from "./styles";

/** A cell's text read as a value, with the number format that shows the
 *  value the way it was written, when it needs one. */
export interface CellInput {
  value: CellValue;
  format?: NumberFormat;
}

/** Cells read out of a block of text, keyed by ``"r:c"`` from its top left. */
export interface ParsedCells {
  cells: Record<string, CellValue>;
  /** The formats of the cells whose text asked for one (a date, ``$5``). */
  formats: Record<string, NumberFormat>;
  rows: number;
  cols: number;
}

const PLAIN_NUMBER = /^-?\d*\.?\d+([eE][-+]?\d+)?$/;
const ISO_DATE = /^(\d{4})-(\d{1,2})-(\d{1,2})(?:[T ](\d{1,2}):(\d{2})(?::(\d{2}))?)?$/;
const SLASH_DATE = /^(\d{1,2})\/(\d{1,2})\/(\d{4})$/;
// A sign, a currency symbol or a sign after it, digits grouped in threes by
// commas or not, decimals, and a percent sign.
const WRITTEN_NUMBER = /^(-?)([$€£¥]?)(-?)(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?(%?)$/;
const CURRENCIES: Record<string, string> = { $: "USD", "€": "EUR", "£": "GBP", "¥": "JPY" };

/** The serial of a typed date, if it names a real day from 1900 on (where
 *  spreadsheets' dates begin) at a real time of day. */
const typedDate = (parts: DateParts): number | null => {
  const { year, month, day, hours, minutes, seconds } = parts;
  const at = new Date(Date.UTC(year, month - 1, day));
  if (year < 1900 || at.getUTCMonth() !== month - 1 || at.getUTCDate() !== day) return null;
  if (hours > 23 || minutes > 59 || seconds > 59) return null;
  return dateToSerial(parts);
};

/** Whether the reader's locale writes a date's month before its day. */
const monthFirst = (): boolean => {
  const order = dateTimeFormat(undefined, { year: "numeric", month: "numeric", day: "numeric" })
    .formatToParts(0)
    .map((part) => part.type);
  return order.indexOf("month") < order.indexOf("day");
};

/**
 * Read one cell's text the way a spreadsheet reads what is typed into it:
 *
 * - a leading apostrophe keeps the rest as text, stored with the mark;
 * - ``true`` / ``false`` in any case are booleans;
 * - a plain number is a number, except one with a leading zero (``0123``),
 *   which is usually an ID or a phone number and stays text;
 * - ``2026-05-01`` (with a time or not) and a slash date in the reader's
 *   day/month order are dates, ``$1,234.50`` / ``€12`` currency, ``12%`` a
 *   percentage and ``1,000`` a grouped number, each with the format that
 *   shows it as written;
 * - anything else is text as typed, a formula included.
 *
 * Whitespace around a value is dropped; text keeps it.
 */
export const parseCellInput = (raw: string): CellInput => {
  if (raw.startsWith("'")) return { value: raw };
  const trimmed = raw.trim();
  if (trimmed === "") return { value: "" };
  const lower = trimmed.toLowerCase();
  if (lower === "true") return { value: true };
  if (lower === "false") return { value: false };
  if (PLAIN_NUMBER.test(trimmed)) {
    if (trimmed.startsWith("0") && !trimmed.startsWith("0.") && trimmed !== "0") {
      return { value: trimmed };
    }
    const num = Number(trimmed);
    if (Number.isFinite(num)) return { value: num };
  }

  const iso = ISO_DATE.exec(trimmed);
  if (iso) {
    // A time left out is midnight.
    const [year, month, day, hours, minutes, seconds] = iso
      .slice(1)
      .map((part) => Number(part ?? 0));
    const serial = typedDate({ year, month, day, hours, minutes, seconds });
    if (serial !== null) return { value: serial, format: { type: "date", pattern: "iso" } };
  }
  const slash = SLASH_DATE.exec(trimmed);
  if (slash) {
    const us = monthFirst();
    const [first, second, year] = slash.slice(1).map(Number);
    const serial = typedDate({
      year,
      month: us ? first : second,
      day: us ? second : first,
      hours: 0,
      minutes: 0,
      seconds: 0,
    });
    if (serial !== null)
      return { value: serial, format: { type: "date", pattern: us ? "us" : "eu" } };
  }

  const written = WRITTEN_NUMBER.exec(trimmed);
  if (written) {
    const [, signBefore, symbol, signAfter, whole, fraction = "", percent] = written;
    const grouped = whole.includes(",");
    if (!(signBefore && signAfter) && !(symbol && percent) && (symbol || percent || grouped)) {
      const digits = `${signBefore || signAfter}${whole.replaceAll(",", "")}${fraction ? `.${fraction}` : ""}`;
      // Scaled by its exponent rather than divided, which keeps 1.1% from
      // reading as 0.011000000000000001.
      const value = Number(percent ? `${digits}e-2` : digits);
      const decimals = Math.min(fraction.length, MAX_DECIMALS);
      const format: NumberFormat = symbol
        ? { type: "currency", currency: CURRENCIES[symbol], decimals }
        : percent
          ? { type: "percent", decimals }
          : { type: "fixed", decimals, grouping: true };
      if (Number.isFinite(value)) return { value, format };
    }
  }
  return { value: raw };
};

/** Read one cell's text into ``parsed`` at (``row``, ``col``). */
const place = (parsed: ParsedCells, row: number, col: number, raw: string): void => {
  const { value, format } = parseCellInput(raw);
  parsed.cells[keyOf(row, col)] = value;
  if (format) parsed.formats[keyOf(row, col)] = format;
};

/** The rows of copied text: a copy usually ends with a line break, which
 *  closes its last row rather than starting an empty one. */
const withoutClosingBreak = <T>(rows: T[], empty: (row: T) => boolean): T[] =>
  rows.length > 0 && empty(rows[rows.length - 1]) ? rows.slice(0, -1) : rows;

/**
 * Parse CSV / TSV text into a sparse cell map, each cell read by
 * {@link parseCellInput}. Empty cells are not written to the map, but
 * ``rows`` and ``cols`` cover them: they are part of the block.
 */
export const csvToCells = (text: string, options: { delimiter?: string } = {}): ParsedCells => {
  const result = Papa.parse<string[]>(text, {
    delimiter: options.delimiter ?? "",
    skipEmptyLines: false,
    dynamicTyping: false,
  });

  const rows = withoutClosingBreak(
    result.data.filter(Array.isArray),
    (row) => row.length === 1 && row[0] === ""
  );
  const parsed: ParsedCells = { cells: {}, formats: {}, rows: rows.length, cols: 0 };
  rows.forEach((row, r) => {
    parsed.cols = Math.max(parsed.cols, row.length);
    row.forEach((raw, c) => {
      if (raw !== undefined && raw !== "") place(parsed, r, c, raw);
    });
  });
  return parsed;
};

/** Whether text with no tabs is a column a spreadsheet wrote, a cell of it
 *  quoted to keep a line break or a quote in it: a line starts with a quote,
 *  and the quotes wrap whole cells. Prose, whose quotes don't, is not. */
const quotedColumn = (text: string): boolean =>
  /(^|[\r\n])"/.test(text) && Papa.parse(text, { delimiter: "\t" }).errors.length === 0;

/**
 * Parse clipboard text into a sparse cell map.
 *
 * Tabs are the only column delimiter: that's what Numbers / Excel /
 * Sheets write when you copy a multi-cell range, and it keeps a pasted
 * sentence ("hi, there, friend") in the one cell the user aimed at
 * instead of spreading its commas over the neighbours. Text with no
 * tabs becomes a single column, one row per line — same as pasting
 * raw CSV text into Excel or Sheets, which both need an explicit
 * split-to-columns step afterwards.
 */
export const clipboardToCells = (text: string): ParsedCells => {
  if (text.includes("\t") || quotedColumn(text)) return csvToCells(text, { delimiter: "\t" });

  // No tabs: split rows ourselves rather than handing the text to
  // papaparse, so quote characters in prose stay literal.
  const lines = withoutClosingBreak(text.split(/\r\n|\n|\r/), (line) => line === "");
  const parsed: ParsedCells = {
    cells: {},
    formats: {},
    rows: lines.length,
    cols: lines.length === 0 ? 0 : 1,
  };
  lines.forEach((line, r) => {
    if (line !== "") place(parsed, r, 0, line);
  });
  return parsed;
};

/**
 * Apply a parsed cell map (or its formats) starting at an origin offset.
 * Used by the paste handler so a 3×3 clipboard block dropped at B2 lands
 * at B2:D4 rather than A1:C3.
 */
export const offsetCells = <T>(
  cells: Record<string, T>,
  originRow: number,
  originCol: number
): Record<string, T> => {
  const out: Record<string, T> = {};
  for (const [key, value] of Object.entries(cells)) {
    const parsed = parseKey(key);
    if (!parsed) continue;
    out[keyOf(parsed[0] + originRow, parsed[1] + originCol)] = value;
  }
  return out;
};
