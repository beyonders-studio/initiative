/**
 * Corrections to Formualizer.
 *
 * Only a function it has and plainly gets wrong, by Excel's documentation,
 * belongs here; one it lacks does not. `formula-fixes.test.ts` checks each
 * example twice: with the correction the answer is right, and without it the
 * answer is still wrong. When an update fixes a function the second check
 * fails: delete the entry.
 */

/** A value as Formualizer hands one over: an error is `{type: "Error"}`. */
export type EngineValue = unknown;

export const engineError = (code: string) => ({ type: "Error", value: code });

export interface FormulaFix {
  /** How many arguments it takes: at least, at most. */
  args: [number, number];
  /** The right answer. `builtin` is Formualizer's own function. */
  fix: (builtin: (...args: EngineValue[]) => EngineValue, ...args: EngineValue[]) => EngineValue;
  /** Formulas Formualizer gets wrong, with Excel's answers. */
  examples: [formula: string, answer: number | string][];
  /** Where Excel's answer is written down. */
  source: string;
}

const whole = (value: EngineValue): EngineValue =>
  typeof value === "number" ? Math.trunc(value) : value;

const EXCEL = "https://support.microsoft.com/en-us/office";

export const FORMULA_FIXES: Record<string, FormulaFix> = {
  // Degrees of freedom are cut to whole numbers.
  "T.INV": {
    args: [2, 2],
    fix: (builtin, probability, freedom) => builtin(probability, whole(freedom)),
    examples: [["=T.INV(0.75,2.5)", 0.8164965809]],
    source: `${EXCEL}/t-inv-function-2908272b-4e61-4942-9df9-a25fec9b0e2e`,
  },
  "F.DIST": {
    args: [4, 4],
    fix: (builtin, x, freedom1, freedom2, cumulative) =>
      builtin(x, whole(freedom1), whole(freedom2), cumulative),
    examples: [["=F.DIST(15,6.5,4,TRUE)", 0.9897419524]],
    source: `${EXCEL}/f-dist-function-a887efdc-7c8e-46cb-a74a-f884cd29b25d`,
  },
};
