import { beforeAll, describe, expect, it } from "vitest";

import { type CellValue, keyOf } from "./coords";
import { createEvaluator } from "./formula";
import { errorCode, newWorkbook } from "./formula-engine";
import { startEngineForTests } from "./formula-engine.testing";
import { FORMULA_FIXES } from "./formula-fixes";

beforeAll(startEngineForTests);

const examples = Object.entries(FORMULA_FIXES).flatMap(([name, { examples: each }]) =>
  each.map(([formula, answer]) => ({ name, formula, answer }))
);

const same = (value: unknown, answer: number | string) =>
  typeof value === "number" && typeof answer === "number"
    ? Math.abs(value - answer) < 1e-9 * Math.max(1, Math.abs(answer))
    : value === answer;

const withFixes = (cells: Record<string, CellValue>) => {
  const evaluator = createEvaluator(new Map(Object.entries(cells)));
  const { value, error } = evaluator.evaluate(0, 0);
  evaluator.close();
  return error ?? value;
};

describe("corrections to Formualizer", () => {
  it.each(examples)("$formula is $answer", ({ formula, answer }) => {
    expect(same(withFixes({ [keyOf(0, 0)]: formula }), answer)).toBe(true);
  });

  it.each(examples)("Formualizer still gets $formula wrong", ({ name, formula, answer }) => {
    const { book, free } = newWorkbook({ fixes: false });
    book.addSheet("S");
    book.setFormula("S", 1, 1, formula);
    book.evaluateAll();
    const { value } = book.inspectCell({ sheet: "S", row: 1, column: 1 }).cell;
    free();
    expect(
      same(errorCode(value) ?? value, answer),
      `Formualizer now gets this right: delete ${name} from FORMULA_FIXES`
    ).toBe(false);
  });

  it("pass errors on as errors, and answer for each cell of a range", () => {
    expect(withFixes({ "0:0": "=T.INV(1/0,2)" })).toBe("#DIV/0!");
    expect(withFixes({ "0:0": '=IFERROR(T.INV(2,2),"caught")' })).toBe("caught");
    expect(withFixes({ "0:0": "=SUM(T.INV(B1:B2,2))", "0:1": 0.5, "1:1": 0.5 })).toBe(0);
  });
});
