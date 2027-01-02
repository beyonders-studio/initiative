/**
 * Pure formatting model for spreadsheet files (schema v2). A cell's look,
 * ``CellStyle``, is the kit's (``ui/cell-format``), shared with document tables.
 *
 * A malformed entry is dropped, never thrown on: a presentational glitch must
 * not keep the cells from being saved. The server runs these same functions on
 * every save (``content.ts``).
 *
 * No React / DOM / date-fns imports: everything here is a pure function
 * so it can be unit-tested in isolation and reused by the xlsx mapper.
 *
 * Number formatting is **display-only**. The raw scalar in the cell map
 * is never transformed by these helpers — CSV export, the Y.Map, and
 * the inline editor all operate on the untouched value.
 */

import { type CellStyle, sanitizeStyle } from "@/ui/cell-format";
import { numberFormat } from "@/ui/lib/intl";
import { overTable } from "@/ui/table-style";

import { MAX_COLS, MAX_ROWS } from "./bounds";
import { type CellValue, isRecord, keyOf, parseKey } from "./coords";

/** How negative numbers render. ``minus`` is the default (omitted). */
export type NegativeStyle = "minus" | "red" | "parens" | "redParens";

export type NumberFormat =
  | { type: "plain" }
  | {
      type: "currency";
      currency: string;
      decimals: number;
      /** Thousands separator. Default for currency is grouped. */
      grouping?: boolean;
      negatives?: NegativeStyle;
    }
  | { type: "percent"; decimals: number }
  | { type: "date"; pattern: "iso" | "us" | "eu" }
  | {
      type: "fixed";
      decimals: number;
      /** Thousands separator. Default for plain numbers is ungrouped. */
      grouping?: boolean;
      negatives?: NegativeStyle;
    };

export interface ColumnFmt {
  width?: number;
  format?: NumberFormat;
  style?: CellStyle;
  /** Drawn at zero width. The cells still exist, still hold values and are
   *  still read by formulas — the column is simply not shown, and the
   *  cursor steps over it. */
  hidden?: boolean;
}

export interface RowFmt {
  height?: number;
  style?: CellStyle;
  /** Drawn at zero height — see {@link ColumnFmt.hidden}. */
  hidden?: boolean;
}

export interface CellFmt {
  style?: CellStyle;
  format?: NumberFormat;
}

export interface SpreadsheetFormatting {
  columns: Record<string, ColumnFmt>;
  rows: Record<string, RowFmt>;
  cellStyles: Record<string, CellFmt>;
  frozen: { rows: number; cols: number };
}

export const MIN_COL_WIDTH = 24;
export const MAX_COL_WIDTH = 2_000;
export const MIN_ROW_HEIGHT = 16;
export const MAX_ROW_HEIGHT = 1_000;
export const MAX_DECIMALS = 10;
export const MAX_FROZEN = 8;
/** At most this many different looks are remembered as a sheet is checked. */
const MAX_CHECKED = 1_000;

const CURRENCY_RE = /^[A-Za-z]{3}$/;
const INDEX_KEY_RE = /^\d+$/;
const NEGATIVE_STYLES: ReadonlySet<string> = new Set(["red", "parens", "redParens"]);
const DATE_PATTERNS: ReadonlySet<string> = new Set(["iso", "us", "eu"]);
const FORMAT_TYPES: ReadonlySet<string> = new Set([
  "currency",
  "percent",
  "date",
  "fixed",
  "plain",
]);

const clampInt = (value: unknown, lo: number, hi: number): number | undefined => {
  if (typeof value !== "number" || !Number.isInteger(value)) return undefined;
  return Math.max(lo, Math.min(value, hi));
};

const clampDecimals = (value: unknown, fallback: number): number => {
  if (typeof value !== "number" || !Number.isInteger(value)) return fallback;
  return Math.max(0, Math.min(value, MAX_DECIMALS));
};

/** Sanitize a {@link NumberFormat} preset. Unknown ``type`` → dropped. */
export const sanitizeFormat = (value: unknown): NumberFormat | undefined => {
  if (!isRecord(value)) return undefined;
  const type = value.type;
  if (typeof type !== "string" || !FORMAT_TYPES.has(type)) return undefined;
  if (type === "plain") return { type: "plain" };
  if (type === "date") {
    const pattern =
      typeof value.pattern === "string" && DATE_PATTERNS.has(value.pattern)
        ? (value.pattern as "iso" | "us" | "eu")
        : "iso";
    return { type: "date", pattern };
  }
  const negatives =
    typeof value.negatives === "string" && NEGATIVE_STYLES.has(value.negatives)
      ? (value.negatives as NegativeStyle)
      : undefined;
  if (type === "currency") {
    const raw = typeof value.currency === "string" ? value.currency.trim() : "";
    const currency = CURRENCY_RE.test(raw) ? raw.toUpperCase() : "USD";
    const out: NumberFormat = {
      type: "currency",
      currency,
      decimals: clampDecimals(value.decimals, 2),
    };
    if (typeof value.grouping === "boolean") out.grouping = value.grouping;
    if (negatives) out.negatives = negatives;
    return out;
  }
  if (type === "percent") {
    return { type: "percent", decimals: clampDecimals(value.decimals, 1) };
  }
  // fixed
  const out: NumberFormat = { type: "fixed", decimals: clampDecimals(value.decimals, 2) };
  if (typeof value.grouping === "boolean") out.grouping = value.grouping;
  if (negatives) out.negatives = negatives;
  return out;
};

export const sanitizeColumnFmt = (value: unknown): ColumnFmt | undefined => {
  if (!isRecord(value)) return undefined;
  const out: ColumnFmt = {};
  const width = clampInt(value.width, MIN_COL_WIDTH, MAX_COL_WIDTH);
  if (width !== undefined) out.width = width;
  const format = sanitizeFormat(value.format);
  if (format) out.format = format;
  const style = sanitizeStyle(value.style);
  if (style) out.style = style;
  if (value.hidden === true) out.hidden = true;
  return Object.keys(out).length > 0 ? out : undefined;
};

export const sanitizeRowFmt = (value: unknown): RowFmt | undefined => {
  if (!isRecord(value)) return undefined;
  const out: RowFmt = {};
  const height = clampInt(value.height, MIN_ROW_HEIGHT, MAX_ROW_HEIGHT);
  if (height !== undefined) out.height = height;
  const style = sanitizeStyle(value.style);
  if (style) out.style = style;
  if (value.hidden === true) out.hidden = true;
  return Object.keys(out).length > 0 ? out : undefined;
};

export const sanitizeCellFmt = (value: unknown): CellFmt | undefined => {
  if (!isRecord(value)) return undefined;
  const out: CellFmt = {};
  const style = sanitizeStyle(value.style);
  if (style) out.style = style;
  const format = sanitizeFormat(value.format);
  if (format) out.format = format;
  return Object.keys(out).length > 0 ? out : undefined;
};

/**
 * Coerce an arbitrary ``content``-blob slice into the canonical
 * {@link SpreadsheetFormatting}. Bad keys/entries are dropped, and so is
 * what is for a row or column outside the grid, and no more is frozen than
 * ``dimensions`` has. Never throws.
 */
export const sanitizeFormatting = (
  raw: unknown,
  dimensions = { rows: MAX_ROWS, cols: MAX_COLS }
): SpreadsheetFormatting => {
  const src = isRecord(raw) ? raw : {};
  const byIndex = <T>(given: unknown, max: number, sanitize: (v: unknown) => T | undefined) => {
    const out: Record<string, T> = {};
    for (const [key, entry] of Object.entries(isRecord(given) ? given : {})) {
      const norm = INDEX_KEY_RE.test(key) && Number(key) < max ? sanitize(entry) : undefined;
      if (norm) out[String(Number(key))] = norm;
    }
    return out;
  };
  const columns = byIndex(src.columns, MAX_COLS, sanitizeColumnFmt);
  const rows = byIndex(src.rows, MAX_ROWS, sanitizeRowFmt);
  const cellStyles: Record<string, CellFmt> = {};
  // Cells share few looks, so each is checked once: a large sheet has hundreds
  // of thousands of cells.
  const checked = new Map<string, CellFmt | undefined>();
  const check = (entry: unknown): CellFmt | undefined => {
    const look = JSON.stringify(entry);
    if (checked.has(look)) return checked.get(look);
    const norm = sanitizeCellFmt(entry);
    if (checked.size < MAX_CHECKED) checked.set(look, norm);
    return norm;
  };
  for (const [key, entry] of Object.entries(isRecord(src.cellStyles) ? src.cellStyles : {})) {
    const at = parseKey(key);
    const norm = at && at[0] < MAX_ROWS && at[1] < MAX_COLS ? check(entry) : undefined;
    if (at && norm) cellStyles[keyOf(at[0], at[1])] = norm;
  }
  const frozenSrc = isRecord(src.frozen) ? src.frozen : {};
  const frozen = {
    rows: clampInt(frozenSrc.rows, 0, Math.min(MAX_FROZEN, dimensions.rows)) ?? 0,
    cols: clampInt(frozenSrc.cols, 0, Math.min(MAX_FROZEN, dimensions.cols)) ?? 0,
  };
  return { columns, rows, cellStyles, frozen };
};

/** Shallow-merge a style patch; ``undefined`` values remove their key. */
export const mergeStyle = (
  base: CellStyle | undefined,
  patch: Partial<CellStyle> | undefined
): Record<string, unknown> | undefined => {
  if (patch === undefined) return base as Record<string, unknown> | undefined;
  const merged: Record<string, unknown> = { ...(base ?? {}) };
  for (const [k, v] of Object.entries(patch)) {
    if (v === undefined) delete merged[k];
    else merged[k] = v;
  }
  return merged;
};

/** A style tried on the selected cells before it is applied: the patch, and
 *  the layer it would go in, as the selection is cells, rows or columns. */
export interface StylePreview {
  mode: "range" | "rows" | "columns";
  patch: Partial<CellStyle>;
}

/**
 * Resolve the effective style for a cell. Precedence (lowest → highest,
 * later wins per-property): row → column → cell. Spread-merge means a
 * cell-level ``bold:false`` overrides a column-level ``bold:true`` while
 * leaving an unrelated column ``fill`` intact. A ``preview`` is drawn in the
 * layer applying it would change. ``table`` is what the cell's table draws,
 * under them all.
 */
export const resolveCellStyle = (
  row: number,
  col: number,
  fmt: SpreadsheetFormatting,
  preview?: StylePreview,
  table?: CellStyle
): CellStyle => {
  const layer = (style: CellStyle | undefined, mode: StylePreview["mode"]) =>
    (preview?.mode === mode ? (mergeStyle(style, preview.patch) as CellStyle) : style) ?? {};
  return overTable(table, {
    ...layer(fmt.rows[String(row)]?.style, "rows"),
    ...layer(fmt.columns[String(col)]?.style, "columns"),
    ...layer(fmt.cellStyles[`${row}:${col}`]?.style, "range"),
  });
};

/** Resolve the effective number format: per-cell override wins over the
 *  column default; rows don't carry a format. */
export const resolveCellFormat = (
  row: number,
  col: number,
  fmt: SpreadsheetFormatting
): NumberFormat | undefined =>
  fmt.cellStyles[`${row}:${col}`]?.format ?? fmt.columns[String(col)]?.format;

/** A cell's look and number format as it shows them, its row's and column's
 *  included: what goes with it where it is copied or filled to. Its table's
 *  look isn't, being the table's to draw where the cell lands. */
export const resolveCellFmt = (
  row: number,
  col: number,
  fmt: SpreadsheetFormatting
): CellFmt | undefined =>
  sanitizeCellFmt({
    style: resolveCellStyle(row, col, fmt),
    format: resolveCellFormat(row, col, fmt),
  });

const pad = (n: number, width = 2): string => String(n).padStart(width, "0");

/** A calendar date and a time of day, as a person reads them. */
export interface DateParts {
  year: number;
  /** 1–12. */
  month: number;
  day: number;
  hours: number;
  minutes: number;
  seconds: number;
}

const SECONDS_PER_DAY = 86_400;
/** Day 0 of the 1900 date system spreadsheets count in, 1899-12-30. */
const SERIAL_EPOCH = Date.UTC(1899, 11, 30);

/** The number a date is stored as: days since 1899-12-30, the fraction the
 *  time of day. */
export const dateToSerial = ({ year, month, day, hours, minutes, seconds }: DateParts): number => {
  const serial =
    (Date.UTC(year, month - 1, day, hours, minutes, seconds) - SERIAL_EPOCH) /
    (SECONDS_PER_DAY * 1000);
  // Excel counts a 29 February 1900 that never was, so its days before March
  // 1900 are one lower than the count from the epoch.
  return serial < 61 ? serial - 1 : serial;
};

/** The date and time of day, to the second, a stored number names; `null`
 *  for one past the dates a `Date` holds. */
export const serialToDate = (serial: number): DateParts | null => {
  // See dateToSerial: Excel's days before 29 February 1900 are one lower.
  const days = serial > 0 && serial < 60 ? serial + 1 : serial;
  const date = new Date(SERIAL_EPOCH + Math.round(days * SECONDS_PER_DAY) * 1000);
  if (Number.isNaN(date.getTime())) return null;
  return {
    year: date.getUTCFullYear(),
    month: date.getUTCMonth() + 1,
    day: date.getUTCDate(),
    hours: date.getUTCHours(),
    minutes: date.getUTCMinutes(),
    seconds: date.getUTCSeconds(),
  };
};

/** A date written as text, as older files stored dates. */
const dateInText = (text: string): DateParts | null => {
  const s = text.trim();
  const iso = /^(\d{4})-(\d{2})-(\d{2})/.exec(s);
  const midnight = { hours: 0, minutes: 0, seconds: 0 };
  if (iso) return { year: Number(iso[1]), month: Number(iso[2]), day: Number(iso[3]), ...midnight };
  const parsed = new Date(s);
  if (Number.isNaN(parsed.getTime())) return null;
  return {
    year: parsed.getFullYear(),
    month: parsed.getMonth() + 1,
    day: parsed.getDate(),
    ...midnight,
  };
};

/** How a value stored in a cell shows: text typed with a leading apostrophe
 *  as what follows it, whatever the format, and anything else as
 *  {@link formatCellValue} shows it. A formula's result is shown by that,
 *  apostrophe and all. */
export const formatStoredValue = (raw: CellValue, fmt: NumberFormat | undefined): string =>
  typeof raw === "string" && raw.startsWith("'") ? raw.slice(1) : formatCellValue(raw, fmt);

/**
 * Format a raw cell value for **display** per a resolved number format.
 * Non-numeric values fall through to their string form unchanged
 * (formatting a text cell as currency must not corrupt it). Percent
 * follows the spreadsheet convention of multiplying the stored value by
 * 100 (a stored ``0.25`` shows ``25%``), matching xlsx ``numFmt`` and
 * round-tripping cleanly. A date is a number (see {@link dateToSerial}),
 * shown with its time of day when it has one; text an older file stored as
 * a date still shows as one.
 */
export const formatCellValue = (raw: CellValue, fmt: NumberFormat | undefined): string => {
  if (raw == null) return "";
  // Held to the bounds a saved format is, so one that reached the live
  // document unchecked still draws.
  const format = sanitizeFormat(fmt);
  if (!format || format.type === "plain") return String(raw);

  if (format.type === "date") {
    if (typeof raw === "boolean") return String(raw);
    const parts = typeof raw === "number" ? serialToDate(raw) : dateInText(raw);
    if (!parts) return String(raw);
    const { year, month, day, hours, minutes, seconds } = parts;
    const date =
      format.pattern === "us"
        ? `${pad(month)}/${pad(day)}/${year}`
        : format.pattern === "eu"
          ? `${pad(day)}/${pad(month)}/${year}`
          : `${year}-${pad(month)}-${pad(day)}`;
    if (hours === 0 && minutes === 0 && seconds === 0) return date;
    return `${date} ${pad(hours)}:${pad(minutes)}${seconds ? `:${pad(seconds)}` : ""}`;
  }

  const num = typeof raw === "number" ? raw : Number(raw);
  if (typeof raw === "boolean" || !Number.isFinite(num)) return String(raw);

  if (format.type === "percent") {
    return `${(num * 100).toFixed(format.decimals)}%`;
  }

  // currency / fixed share grouping + negative-style handling. The
  // magnitude is formatted unsigned; we add the sign / parentheses so
  // the convention is consistent regardless of locale.
  const grouped =
    format.type === "currency" ? (format.grouping ?? true) : (format.grouping ?? false);
  const body = numberFormat(undefined, {
    ...(format.type === "currency" ? { style: "currency", currency: format.currency } : {}),
    minimumFractionDigits: format.decimals,
    maximumFractionDigits: format.decimals,
    useGrouping: grouped,
    signDisplay: "never",
  }).format(Math.abs(num));
  if (num >= 0) return body;
  const parens = format.negatives === "parens" || format.negatives === "redParens";
  return parens ? `(${body})` : `-${body}`;
};

/** Whether the renderer should paint this value red — true only for a
 *  negative number under a ``red``/``redParens`` currency/fixed format.
 *  (The red can't live in the formatted string, so the cell view
 *  applies it; the string itself comes from {@link formatCellValue}.) */
export const negativeRendersRed = (raw: CellValue, fmt: NumberFormat | undefined): boolean => {
  if (!fmt || (fmt.type !== "currency" && fmt.type !== "fixed")) return false;
  if (fmt.negatives !== "red" && fmt.negatives !== "redParens") return false;
  if (typeof raw === "boolean") return false;
  const num = typeof raw === "number" ? raw : Number(raw);
  return Number.isFinite(num) && num < 0;
};
