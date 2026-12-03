import { describe, expect, it } from "vitest";

import { Axis, defaultKey, type LineEntry, reorderEntries } from "./axis";
import {
  extractReferences,
  type FormulaSheets,
  isFormula,
  qualifyLocalReferences,
  referenceInsertTarget,
  showFormula,
  storeFormula,
  translateFormula,
} from "./formula-refs";

/** A workbook of two sheets, ``Data`` (``s1``) and ``Q1 Actuals`` (``s2``),
 *  whose lines carry the entries given. */
const sheets = (
  rows: Record<string, LineEntry> = {},
  names: Record<string, string> = { s1: "Data", s2: "Q1 Actuals" }
): FormulaSheets => ({
  own: "s1",
  idOf: (name) => Object.keys(names).find((id) => names[id].toLowerCase() === name.toLowerCase()),
  sheet: (id) =>
    id in names
      ? { name: names[id], rows: new Axis(Object.entries(rows)), cols: new Axis() }
      : undefined,
});

describe("isFormula", () => {
  it("is true only for strings beginning with =", () => {
    expect(isFormula("=A1+1")).toBe(true);
    expect(isFormula("=")).toBe(true);
    expect(isFormula("A1+1")).toBe(false);
    expect(isFormula("123")).toBe(false);
    expect(isFormula(42)).toBe(false);
    expect(isFormula(true)).toBe(false);
    expect(isFormula(null)).toBe(false);
    expect(isFormula(undefined)).toBe(false);
  });
});

describe("translateFormula", () => {
  it.each([
    ["=A1+B1", 2, 0, "=A3+B3"],
    ["=A1+B1", 0, 2, "=C1+D1"],
    ["=A1", 2, 3, "=D3"],
    // $-absolute components stay pinned.
    ["=$A$1+B1", 2, 0, "=$A$1+B3"],
    ["=A$1", 2, 3, "=D$1"],
    ["=$A1", 2, 3, "=$A3"],
    // Pulled off the grid, a reference or a whole range is #REF!.
    ["=A1", -1, 0, "=#REF!"],
    ["=A1", 0, -1, "=#REF!"],
    ["=SUM(A1:A3)", 5, 0, "=SUM(A6:A8)"],
    ["=SUM(A1:A3)", -1, 0, "=SUM(#REF!)"],
    ['="A1 total"&A1', 1, 0, '="A1 total"&A2'],
    ["=LOG10(A1)", 1, 0, "=LOG10(A2)"],
    ["plain A1", 1, 0, "plain A1"],
  ])("moves %j by %i rows and %i cols", (formula, rows, cols, expected) => {
    expect(translateFormula(formula, rows, cols)).toBe(expected);
  });
});

describe("extractReferences", () => {
  it("finds nothing outside a formula, in a string literal, or in a function name", () => {
    expect(extractReferences("hello")).toEqual([]);
    expect(extractReferences("123")).toEqual([]);
    expect(extractReferences('="A5 total"')).toEqual([]);
    expect(extractReferences("=LOG10(2)")).toEqual([]);
    expect(extractReferences("=SUM(1,2)")).toEqual([]);
  });

  it("locates a single cell reference with its box and span", () => {
    // "=A1" — A1 is row 0, col 0; the token spans offsets 1..3 in "=A1".
    expect(extractReferences("=A1")).toEqual([
      { text: "A1", start: 1, end: 3, r1: 0, c1: 0, r2: 0, c2: 0, sheet: null, colorIndex: 0 },
    ]);
  });

  it("normalizes a range to a single token / box", () => {
    const [ref] = extractReferences("=SUM(B2:C4)");
    expect(ref).toMatchObject({ text: "B2:C4", r1: 1, c1: 1, r2: 3, c2: 2 });
    expect(ref.start).toBe(5);
    expect(ref.end).toBe(10);
  });

  it("colours distinct references in appearance order, repeats alike, each at its offset", () => {
    expect(extractReferences("=A1+B2").map((r) => r.colorIndex)).toEqual([0, 1]);
    expect(extractReferences("=A1+A1").map((r) => r.colorIndex)).toEqual([0, 0]);
    const refs = extractReferences("=A1+B2");
    expect(refs.map((r) => [r.start, r.end])).toEqual([
      [1, 3],
      [4, 6],
    ]);
  });

  it("captures absolute ($) references with the $ markers in the text", () => {
    const [ref] = extractReferences("=$A$1");
    expect(ref).toMatchObject({ text: "$A$1", r1: 0, c1: 0, r2: 0, c2: 0 });
  });
});

describe("referenceInsertTarget", () => {
  it("inserts after the leading = ", () => {
    expect(referenceInsertTarget("=", 1)).toEqual({ kind: "insert", at: 1 });
  });

  it("inserts after an operator, ( or ,", () => {
    expect(referenceInsertTarget("=A1+", 4)).toEqual({ kind: "insert", at: 4 });
    expect(referenceInsertTarget("=SUM(", 5)).toEqual({ kind: "insert", at: 5 });
    expect(referenceInsertTarget("=SUM(A1,", 8)).toEqual({ kind: "insert", at: 8 });
  });

  it("inserts after trailing whitespace following an operator", () => {
    expect(referenceInsertTarget("=A1+ ", 5)).toEqual({ kind: "insert", at: 5 });
  });

  it("replaces a reference that follows the = or an operator", () => {
    expect(referenceInsertTarget("=A1", 3)).toEqual({ kind: "replace", start: 1, end: 3 });
    expect(referenceInsertTarget("=SUM(A1", 7)).toEqual({ kind: "replace", start: 5, end: 7 });
    expect(referenceInsertTarget("=B2+C3", 6)).toEqual({ kind: "replace", start: 4, end: 6 });
  });

  it("returns none mid-literal or for a non-formula", () => {
    expect(referenceInsertTarget("=hello", 6)).toEqual({ kind: "none" });
    expect(referenceInsertTarget("plain", 5)).toEqual({ kind: "none" });
  });
});

describe("sheet-qualified references", () => {
  it("does not mistake a sheet name for a cell reference", () => {
    // "Sheet2" alone matches the A1 pattern (letters then digits); the
    // trailing "!" is what tells the two apart.
    expect(extractReferences("=Sheet2!A1").map((t) => t.text)).toEqual(["Sheet2!A1"]);
  });

  it("records the sheet a token names", () => {
    const [local, qualified, quoted] = extractReferences("=A1+Data!B2+'Q1 Actuals'!C3");
    expect(local.sheet).toBeNull();
    expect(qualified.sheet).toBe("Data");
    expect(quoted.sheet).toBe("Q1 Actuals");
    expect(quoted.text).toBe("'Q1 Actuals'!C3");
    // The box is the referenced cell, wherever it lives.
    expect({ r1: qualified.r1, c1: qualified.c1 }).toEqual({ r1: 1, c1: 1 });
  });

  it("treats a qualified range as one token", () => {
    const [token] = extractReferences("=SUM(Data!A1:B3)");
    expect(token.text).toBe("Data!A1:B3");
    expect(token.sheet).toBe("Data");
    expect({ r1: token.r1, c1: token.c1, r2: token.r2, c2: token.c2 }).toEqual({
      r1: 0,
      c1: 0,
      r2: 2,
      c2: 1,
    });
  });

  it("translates a qualified reference's coordinates but keeps its sheet", () => {
    // Copying "=Data!A1" one row down gives "=Data!A2" (Excel).
    expect(translateFormula("=Data!A1", 1, 0)).toBe("=Data!A2");
    expect(translateFormula("='Q1 Actuals'!$A1", 2, 3)).toBe("='Q1 Actuals'!$A3");
  });

  it("recognizes a qualified reference in point mode", () => {
    expect(referenceInsertTarget("=Data!A1", 8)).toEqual({ kind: "replace", start: 1, end: 8 });
    expect(referenceInsertTarget("='Q1 Actuals'!A1", 16)).toEqual({
      kind: "replace",
      start: 1,
      end: 16,
    });
  });
});

describe("stored formulas", () => {
  it("keep their references by id and show them in A1", () => {
    const formula = "=SUM(A1:B3)+$C$4+'Q1 Actuals'!D2+Data!A:A+\"B2 stays\"";
    const stored = storeFormula(formula, sheets());
    expect(stored).not.toContain("B3");
    expect(stored).toContain('"B2 stays"');
    expect(showFormula(stored, sheets())).toBe(formula);
  });

  it("follow the lines they point at, wherever those move", () => {
    const stored = storeFormula("=A2*B2+SUM(A1:A5)", sheets());
    const [key] = new Axis().keysAt(0, 1);
    // A row inserted at the top pushes everything down a row.
    expect(showFormula(stored, sheets({ nNew: { key } }))).toBe("=A3*B3+SUM(A2:A6)");
    // Deleting the row a lone reference points at leaves #REF!, while a
    // range with an end gone shrinks to what is left.
    const gone = { "1": { key: defaultKey(1), deleted: true as const } };
    expect(showFormula(stored, sheets(gone))).toBe("=#REF!*#REF!+SUM(A1:A4)");
    const end = { "4": { key: defaultKey(4), deleted: true as const } };
    expect(showFormula(stored, sheets(end))).toBe("=A2*B2+SUM(A1:A4)");
  });

  it("keep a range whole when a sort swaps its ends", () => {
    const stored = storeFormula("=SUM(A1:A3)+A2+SUM(A$1:A3)", sheets());
    // Sorted descending: row 3 on top, row 1 at the bottom. Row 1 keeps its
    // ``$``, now on the range's lower end.
    const entries = [...reorderEntries(new Axis(), [2, 1, 0])].filter(
      (entry): entry is [string, LineEntry] => entry[1] !== null
    );
    expect(showFormula(stored, sheets(Object.fromEntries(entries)))).toBe(
      "=SUM(A1:A3)+A2+SUM(A1:A$3)"
    );
  });

  it("read a sheet whose quoted name holds a double quote", () => {
    const names = { s1: "Data", s2: 'Q1 "Actuals"' };
    const formula = `='Q1 "Actuals"'!B2&" and "&A1`;
    const stored = storeFormula(formula, sheets({}, names));
    expect(stored).not.toContain("B2");
    expect(showFormula(stored, sheets({}, names))).toBe(formula);
  });

  it("read a renamed sheet's new name, and #REF! once a sheet is gone", () => {
    const stored = storeFormula("='Q1 Actuals'!A1+A1", sheets());
    expect(showFormula(stored, sheets({}, { s1: "Data", s2: "Actuals" }))).toBe("=Actuals!A1+A1");
    expect(showFormula(stored, sheets({}, { s1: "Data" }))).toBe("=#REF!+A1");
    // A name no sheet has is kept as written.
    expect(storeFormula("=Nope!A1", sheets())).toBe("=Nope!A1");
  });
});

describe("whole columns and rows", () => {
  it("are references like any other", () => {
    expect(extractReferences("=SUM(B:C)")[0]).toMatchObject({ text: "B:C", c1: 1, c2: 2, r1: 0 });
    expect(extractReferences("=SUM(2:3)")[0]).toMatchObject({ text: "2:3", r1: 1, r2: 2, c1: 0 });
    expect(translateFormula("=SUM(B:$C)+SUM(2:2)", 1, 1)).toBe("=SUM(C:$C)+SUM(3:3)");
    expect(qualifyLocalReferences("=SUM(B:C)", "Data")).toBe("=SUM(Data!B:C)");
    // Still not mistaken for names or numbers.
    expect(extractReferences("=LOG10(2)+ROUND(1.5,0)")).toEqual([]);
  });
});
