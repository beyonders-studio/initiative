/**
 * Find and replace over a sheet's cells.
 *
 * Searching looks at what is *stored*, not what is shown: a cell holding
 * ``=A1&" total"`` matches "total", and a cell computing ``42`` from
 * ``=40+2`` does not match "42". That is Excel's default ("look in:
 * formulas") and it is the only version where replace makes sense — you
 * replace the text you searched for, and a computed value has no text to
 * replace.
 *
 * Matching is plain substring work rather than a pattern language: a query
 * is what the user typed, so a stray ``.`` or ``(`` must match itself.
 *
 * Pure module — the caller supplies the cells and applies the writes.
 */

import { type CellValue, keyOf, parseKey } from "@/lib/spreadsheet/coords";

export interface FindOptions {
  matchCase: boolean;
  /** The query has to be the cell's whole contents, not a part of it. */
  wholeCell: boolean;
}

export interface CellMatch {
  row: number;
  col: number;
}

const asText = (value: CellValue): string => (value == null ? "" : String(value));

/**
 * ``text`` as it is compared — lower-cased a character at a time unless
 * case matters — with, for each unit of it, where in ``text`` its
 * character starts and ends. A letter's lower case can be longer than the
 * letter (Turkish ``İ`` lower-cases to two units), so a match found in the
 * compared text is cut out of the original by these, not by its own
 * indices.
 */
const fold = (
  text: string,
  matchCase: boolean
): { folded: string; starts: number[]; ends: number[] } => {
  let folded = "";
  const starts: number[] = [];
  const ends: number[] = [];
  let at = 0;
  for (const ch of text) {
    // A final sigma is a sigma: lowercased alone, a capital one can't know
    // it ends a word.
    const compared = matchCase ? ch : ch.toLowerCase().replace("ς", "σ");
    folded += compared;
    for (let i = 0; i < compared.length; i++) {
      starts.push(at);
      ends.push(at + ch.length);
    }
    at += ch.length;
  }
  return { folded, starts, ends };
};

/** Where ``query`` occurs in ``text``, as ``[start, end)`` spans of
 *  ``text``, left to right and not overlapping. */
const occurrences = (text: string, query: string, matchCase: boolean): [number, number][] => {
  const { folded, starts, ends } = fold(text, matchCase);
  const needle = fold(query, matchCase).folded;
  const spans: [number, number][] = [];
  for (let hit = folded.indexOf(needle); needle && hit >= 0; ) {
    const next = hit + needle.length;
    if (spans.length === 0 || starts[hit] >= spans[spans.length - 1][1])
      spans.push([starts[hit], ends[next - 1]]);
    hit = folded.indexOf(needle, next);
  }
  return spans;
};

const matches = (text: string, query: string, options: FindOptions): boolean => {
  if (query === "") return false;
  if (!options.wholeCell) return occurrences(text, query, options.matchCase).length > 0;
  return fold(text, options.matchCase).folded === fold(query, options.matchCase).folded;
};

/**
 * Every matching cell, in reading order (top to bottom, left to right)
 * so "next match" walks the sheet the way the eye does.
 */
export const findInCells = (
  cells: ReadonlyMap<string, CellValue>,
  query: string,
  options: FindOptions
): CellMatch[] => {
  const found: CellMatch[] = [];
  if (query === "") return found;
  for (const [key, value] of cells) {
    const at = parseKey(key);
    if (!at) continue;
    if (matches(asText(value), query, options)) found.push({ row: at[0], col: at[1] });
  }
  found.sort((a, b) => a.row - b.row || a.col - b.col);
  return found;
};

/**
 * What a replace would write into ``value``, or ``null`` when it doesn't
 * match and the cell should be left exactly as it is. Every occurrence
 * inside the cell is replaced, which is what Excel's Replace does.
 *
 * The result is returned as text; the caller decides whether to re-coerce
 * it to a number or a boolean, because that is a spreadsheet-wide
 * convention rather than a search concern.
 */
export const replaceInValue = (
  value: CellValue,
  query: string,
  replacement: string,
  options: FindOptions
): string | null => {
  const text = asText(value);
  if (!matches(text, query, options)) return null;
  if (options.wholeCell) return replacement;

  let out = "";
  let at = 0;
  for (const [start, end] of occurrences(text, query, options.matchCase)) {
    out += text.slice(at, start) + replacement;
    at = end;
  }
  return out + text.slice(at);
};

/** Every write a "replace all" would make, keyed by ``"r:c"``: what
 *  ``coerce`` reads the replaced text as, or ``null`` to clear the cell. */
export const replaceAllInCells = <T>(
  cells: ReadonlyMap<string, CellValue>,
  query: string,
  replacement: string,
  options: FindOptions,
  coerce: (text: string) => T
): Record<string, T | null> => {
  const writes: Record<string, T | null> = {};
  if (query === "") return writes;
  for (const [key, value] of cells) {
    const at = parseKey(key);
    if (!at) continue;
    const next = replaceInValue(value, query, replacement, options);
    if (next === null) continue;
    writes[keyOf(at[0], at[1])] = next === "" ? null : coerce(next);
  }
  return writes;
};
