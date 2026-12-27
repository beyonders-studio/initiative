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

/** Cuts the arguments at these places to whole numbers. */
const whole =
  (...places: number[]): FormulaFix["fix"] =>
  (builtin, ...args) =>
    builtin(
      ...args.map((arg, at) =>
        places.includes(at) && typeof arg === "number" ? Math.trunc(arg) : arg
      )
    );

const EXCEL = "https://support.microsoft.com/en-us/office";

export const FORMULA_FIXES: Record<string, FormulaFix> = {
  // Degrees of freedom are cut to whole numbers.
  "T.INV": {
    args: [2, 2],
    fix: whole(1),
    examples: [["=T.INV(0.75,2.5)", 0.8164965809]],
    source: `${EXCEL}/t-inv-function-2908272b-4e61-4942-9df9-a25fec9b0e2e`,
  },
  "T.INV.2T": {
    args: [2, 2],
    fix: whole(1),
    examples: [["=T.INV.2T(0.546449,60.9)", 0.606533076]],
    source: `${EXCEL}/t-inv-2t-function-ce72ea19-ec6c-4be7-bed2-b9baf2264f17`,
  },
  "F.DIST": {
    args: [4, 4],
    fix: whole(1, 2),
    examples: [["=F.DIST(15,6.5,4,TRUE)", 0.9897419524]],
    source: `${EXCEL}/f-dist-function-a887efdc-7c8e-46cb-a74a-f884cd29b25d`,
  },
  "F.DIST.RT": {
    args: [3, 3],
    fix: whole(1, 2),
    examples: [["=F.DIST.RT(15.20686486,6.5,4)", 0.01]],
    source: `${EXCEL}/f-dist-rt-function-d74cbb00-6017-4ac9-b7d7-6049badc0520`,
  },
  "F.INV": {
    args: [3, 3],
    fix: whole(1, 2),
    examples: [["=F.INV(0.01,6.9,4.9)", 0.109309914]],
    source: `${EXCEL}/f-inv-function-0dda0cf9-4ea0-42fd-8c3c-417a1ff30dbe`,
  },
  "F.INV.RT": {
    args: [3, 3],
    fix: whole(1, 2),
    examples: [["=F.INV.RT(0.01,6.9,4.8)", 15.20686486]],
    source: `${EXCEL}/f-inv-rt-function-d371aa8f-b0b1-40ef-9cc2-496f0693ac00`,
  },
};
