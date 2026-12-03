import { describe, expect, it, vi } from "vitest";

import { clipboardToCells, csvToCells, offsetCells, parseCellInput } from "./csv";

describe("csvToCells", () => {
  it("reads a grid, re-coercing values, with commas and newlines inside quotes", () => {
    expect(csvToCells('Date,Amount\n2026-05-01,"$42.50"\n,true')).toEqual({
      cells: { "0:0": "Date", "0:1": "Amount", "1:0": 46143, "1:1": 42.5, "2:1": true },
      formats: {
        "1:0": { type: "date", pattern: "iso" },
        "1:1": { type: "currency", currency: "USD", decimals: 2 },
      },
      rows: 3,
      cols: 2,
    });
    expect(csvToCells('"hello, world",ok').cells).toEqual({ "0:0": "hello, world", "0:1": "ok" });
    expect(csvToCells('"line one\nline two"').cells).toEqual({ "0:0": "line one\nline two" });
  });
});

describe("parseCellInput", () => {
  it.each([
    ["42", 42],
    ["-3.5", -3.5],
    ["1e3", 1000],
    [".7", 0.7],
    ["-.25", -0.25],
    // Leading zeros are kept (likely IDs or phone numbers), trimmed.
    ["0123", "0123"],
    ["00", "00"],
    [" 0123", "0123"],
    ["0123 ", "0123"],
    ["\t00\n", "00"],
    ["true", true],
    ["FALSE", false],
    ["TruE", true],
    ["hello", "hello"],
    [" hello ", " hello "],
    ["=A1+1", "=A1+1"],
    // An apostrophe keeps the rest as text, and is kept with it.
    ["'=A1+1", "'=A1+1"],
    ["'42", "'42"],
    ["'true", "'true"],
    // Not a real day, or a number written some other way: text.
    ["2026-02-30", "2026-02-30"],
    ["1850-06-01", "1850-06-01"],
    ["2026-05-01 25:00", "2026-05-01 25:00"],
    ["12,34", "12,34"],
    ["$-$5", "$-$5"],
    ["$5%", "$5%"],
  ])("reads %j as %j, with no format", (text, value) => {
    expect(parseCellInput(text)).toEqual({ value });
  });

  it.each([
    ["2026-05-01", 46143, { type: "date", pattern: "iso" }],
    ["2026-5-1", 46143, { type: "date", pattern: "iso" }],
    ["2026-05-01 18:00", 46143.75, { type: "date", pattern: "iso" }],
    ["2026-05-01T06:00:00", 46143.25, { type: "date", pattern: "iso" }],
    // The tests run in English (US): month first.
    ["05/01/2026", 46143, { type: "date", pattern: "us" }],
    ["$1,234.50", 1234.5, { type: "currency", currency: "USD", decimals: 2 }],
    ["-$5", -5, { type: "currency", currency: "USD", decimals: 0 }],
    ["€12", 12, { type: "currency", currency: "EUR", decimals: 0 }],
    ["£-0.5", -0.5, { type: "currency", currency: "GBP", decimals: 1 }],
    ["12%", 0.12, { type: "percent", decimals: 0 }],
    ["1.1%", 0.011, { type: "percent", decimals: 1 }],
    ["1,000", 1000, { type: "fixed", decimals: 0, grouping: true }],
    [" -1,234,567.125 ", -1234567.125, { type: "fixed", decimals: 3, grouping: true }],
  ])("reads %j as %j with its format", (text, value, format) => {
    expect(parseCellInput(text)).toEqual({ value, format });
  });

  it("reads a slash date in the reader's own day and month order", () => {
    vi.spyOn(Intl.DateTimeFormat.prototype, "formatToParts").mockReturnValue([
      { type: "day", value: "1" },
      { type: "literal", value: "/" },
      { type: "month", value: "1" },
      { type: "literal", value: "/" },
      { type: "year", value: "1970" },
    ]);
    expect(parseCellInput("05/01/2026")).toEqual({
      value: 46027,
      format: { type: "date", pattern: "eu" },
    });
    expect(parseCellInput("13/13/2026")).toEqual({ value: "13/13/2026" });
  });
});

describe("clipboardToCells", () => {
  it("splits a tab-delimited block into a grid", () => {
    expect(clipboardToCells("a\tb\nc\td")).toEqual({
      cells: { "0:0": "a", "0:1": "b", "1:0": "c", "1:1": "d" },
      formats: {},
      rows: 2,
      cols: 2,
    });
    expect(clipboardToCells("")).toEqual({ cells: {}, formats: {}, rows: 0, cols: 0 });
  });

  it("measures the block with its blank edges, but not the closing line break", () => {
    expect(clipboardToCells("a\t\n\t\n")).toMatchObject({ rows: 2, cols: 2 });
    expect(clipboardToCells("a\n\n")).toMatchObject({ rows: 2, cols: 1 });
    expect(clipboardToCells("a\tb\n")).toMatchObject({ rows: 1, cols: 2 });
  });

  it("reads a column whose cells were quoted to keep a line break or a quote", () => {
    expect(clipboardToCells('"first\nsecond"\n"say ""hi"""').cells).toEqual({
      "0:0": "first\nsecond",
      "1:0": 'say "hi"',
    });
    // Prose keeps its quotes, and its lines.
    expect(clipboardToCells('"Hello," she said\nok').cells).toEqual({
      "0:0": '"Hello," she said',
      "1:0": "ok",
    });
  });

  it("puts comma text in a single column, one row per line, with its formats", () => {
    expect(clipboardToCells("a,b\nc,d\n12%")).toEqual({
      cells: { "0:0": "a,b", "1:0": "c,d", "2:0": 0.12 },
      formats: { "2:0": { type: "percent", decimals: 0 } },
      rows: 3,
      cols: 1,
    });
  });

  it.each([
    ["a sentence with commas stays one cell", "hi, there, friend", { "0:0": "hi, there, friend" }],
    ["tabs still split mixed text", "hi, there\tok", { "0:0": "hi, there", "0:1": "ok" }],
    ["quotes stay literal in prose", '"quoted" thing', { "0:0": '"quoted" thing' }],
    ["blank lines are empty rows", "a\n\nb", { "0:0": "a", "2:0": "b" }],
    ["CRLF line endings", "a\r\nb", { "0:0": "a", "1:0": "b" }],
    ["scalars coerce as typing does", "42\ntrue", { "0:0": 42, "1:0": true }],
  ])("%s", (_why, text, expected) => {
    expect(clipboardToCells(text).cells).toEqual(expected);
  });
});

describe("offsetCells", () => {
  it("shifts a cell map by the given origin, dropping malformed keys", () => {
    expect(offsetCells({ "0:0": "a", "0:1": "b", "1:0": "c", garbage: "x" }, 5, 7)).toEqual({
      "5:7": "a",
      "5:8": "b",
      "6:7": "c",
    });
  });
});
