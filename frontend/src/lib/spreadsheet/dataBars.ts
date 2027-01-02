/**
 * Data bars: a bar in each cell of a block, as long as its number is large.
 *
 * Pure.
 */
import { sanitizeStyle } from "@/ui/cell-format";
import { colorCss } from "@/ui/lib/colors";

import { placedBlock } from "./bounds";
import { type CellRange, type CellValue, isRecord, parseKey, rangeContains } from "./coords";
import { isId } from "./sheets";

/** Bars over ``rows`` x ``cols`` cells from ``cell``. The shortest stands for
 *  ``min`` and the longest for ``max``, or for zero or the block's lowest and
 *  its highest number. */
export interface DataBars {
  cell: string;
  rows: number;
  cols: number;
  color: string;
  /** Fading out toward its end, rather than one color. */
  gradient?: true;
  min?: number;
  max?: number;
}

/** At most this many per sheet. */
export const MAX_DATA_BARS = 1_000;

/** What a bar below zero is drawn in, as in Excel. */
const NEGATIVE = "#ff0000";

export const dataBarsRange = ({ cell, rows, cols }: DataBars): CellRange => {
  const [r1, c1] = parseKey(cell) as [number, number];
  return { r1, c1, r2: r1 + rows - 1, c2: c1 + cols - 1 };
};

/** A sheet's data bars, in the order they were made. */
export const sanitizeDataBars = (raw: unknown): Record<string, DataBars> => {
  const out: [string, DataBars][] = [];
  for (const [id, entry] of Object.entries(isRecord(raw) ? raw : {})) {
    if (out.length >= MAX_DATA_BARS) break;
    const block = isId(id) && isRecord(entry) ? placedBlock(entry) : null;
    if (!block) continue;
    const { color: given, gradient, min, max } = entry as Partial<DataBars>;
    const color = sanitizeStyle({ color: given })?.color;
    if (!color) continue;
    out.push([
      id,
      {
        ...block,
        color,
        ...(gradient === true ? { gradient } : {}),
        ...(Number.isFinite(min) ? { min } : {}),
        ...(Number.isFinite(max) ? { max } : {}),
      },
    ]);
  }
  return Object.fromEntries(out);
};

/** A cell's bar: where it starts and ends, as shares of the cell's width. */
export interface DrawnBar {
  from: number;
  to: number;
  color: string;
  gradient: boolean;
}

/** The bars a sheet's cells draw, by position. ``numbers`` gives each cell that
 *  holds something, by key. */
export const drawnBars = (
  bars: Record<string, DataBars>,
  numbers: Iterable<readonly [string, CellValue | undefined]>
): ((row: number, col: number, value: CellValue | undefined) => DrawnBar | null) => {
  const blocks = Object.values(bars).map((entry) => ({
    entry,
    range: dataBarsRange(entry),
    low: Number.POSITIVE_INFINITY,
    high: Number.NEGATIVE_INFINITY,
  }));
  if (blocks.length === 0) return () => null;
  for (const [key, value] of numbers) {
    if (typeof value !== "number") continue;
    const [row, col] = parseKey(key) as [number, number];
    for (const block of blocks) {
      if (!rangeContains(block.range, row, col)) continue;
      block.low = Math.min(block.low, value);
      block.high = Math.max(block.high, value);
    }
  }
  return (row, col, value) => {
    const block = blocks.filter(({ range }) => rangeContains(range, row, col)).at(-1);
    if (!block || typeof value !== "number") return null;
    const { entry } = block;
    const low = entry.min ?? Math.min(0, block.low);
    const high = Math.max(entry.max ?? Math.max(0, block.high), low);
    const share = (at: number) =>
      high === low ? 0 : (Math.min(Math.max(at, low), high) - low) / (high - low);
    // Bars start at zero, where the block reaches both sides of it.
    const [zero, end] = [share(0), share(value)];
    if (zero === end) return null;
    const below = value < 0;
    return {
      from: Math.min(zero, end),
      to: Math.max(zero, end),
      color: below ? NEGATIVE : entry.color,
      gradient: entry.gradient === true,
    };
  };
};

/** A bar as a cell's background. ``--data-bar`` is how strong its color is: a
 *  dark page lets less of it through, so the text on it still reads. */
export const barCss = ({ from, to, color, gradient }: DrawnBar): string => {
  const at = (share: number) => `${Math.round(share * 1000) / 10}%`;
  const ink = (strength: string) =>
    `color-mix(in srgb, ${colorCss(color)} ${strength}, transparent)`;
  const full = ink("var(--data-bar, 100%)");
  const end = gradient ? ink("15%") : full;
  return `linear-gradient(to right, transparent ${at(from)}, ${full} ${at(from)}, ${end} ${at(to)}, transparent ${at(to)})`;
};
