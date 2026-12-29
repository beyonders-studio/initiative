/**
 * Formualizer, the engine that works out formulas, started from its
 * WebAssembly module.
 *
 * Whoever runs formulas starts it once: the grid's worker
 * (`formula.worker.ts`), the server's build of the editor (`serverEditor.ts`)
 * and the tests. Its glue is imported on its own, without the package's entry,
 * which only a bundler that loads WebAssembly can read.
 */

import * as glue from "formualizer/pkg/formualizer_wasm_bg.js";

import { type EngineValue, engineError, FORMULA_FIXES } from "./formula-fixes";

let started = false;

/** Start the engine. A second start does nothing. */
export const startFormulaEngine = (module: WebAssembly.Module): void => {
  if (started) return;
  const imports: Record<string, Record<string, unknown>> = {};
  for (const { module: from, name } of WebAssembly.Module.imports(module)) {
    imports[from] ??= {};
    imports[from][name] = (glue as Record<string, unknown>)[name];
  }
  const { exports } = new WebAssembly.Instance(module, imports as WebAssembly.Imports);
  glue.__wbg_set_wasm(exports);
  (exports.__wbindgen_start as () => void)();
  started = true;
};

/** What one evaluation may do before the formulas left show `#ERROR!`. */
export type EngineLimits = { maxWorkUnits: number; maxEvalTimeMs: number };
const LIMITS: EngineLimits = { maxWorkUnits: 10_000_000, maxEvalTimeMs: 6_000 };

type Tagged = { kind?: unknown; code?: unknown };

/** The error a value read from the engine is, or `null`. */
export const errorCode = (value: EngineValue): string | null => {
  const { kind, code } = (value ?? {}) as Tagged;
  return kind === "error" ? String(code) : null;
};

const ERROR_TOKEN = /^#[A-Z0-9/!?_]+$/;

/** Formualizer's own function, for a correction to call. It works in a
 *  workbook of its own, since the one being worked out is busy. */
const builtin = (scratch: glue.Workbook, name: string) =>
  function call(...args: EngineValue[]): EngineValue {
    args.forEach((arg, index) => {
      scratch.setValue("S", 2, index + 1, arg);
    });
    const cells = args.map((_, index) => `${String.fromCharCode(65 + index)}2`);
    scratch.setFormula("S", 1, 1, `=${name}(${cells.join(",")})`);
    scratch.evaluateCell("S", 1, 1);
    const { value } = scratch.inspectCell({ sheet: "S", row: 1, column: 1 }).cell;
    const error = errorCode(value);
    return error ? engineError(error) : value;
  };

const isGrid = (value: EngineValue): value is EngineValue[][] =>
  Array.isArray(value) && value.every(Array.isArray);

/** A one-answer function given ranges answers for each of their cells. */
const overGrids = (
  call: (...args: EngineValue[]) => EngineValue,
  args: EngineValue[]
): EngineValue => {
  const failed = args.find((arg) => typeof arg === "string" && ERROR_TOKEN.test(arg));
  if (failed !== undefined) return engineError(failed as string);
  const grid = args.find(isGrid);
  if (!grid) return call(...args);
  return grid.map((line, row) =>
    line.map((_, col) =>
      overGrids(
        call,
        args.map((arg) => (isGrid(arg) ? (arg[row]?.[col] ?? null) : arg))
      )
    )
  );
};

/** An empty workbook, with the corrections in place unless told otherwise.
 *  Whoever makes one frees it. */
export const newWorkbook = ({
  fixes = true,
  limits = LIMITS,
} = {}): {
  book: glue.Workbook;
  free: () => void;
} => {
  const book = new glue.Workbook(limits);
  if (!fixes) return { book, free: () => book.free() };
  let scratch: glue.Workbook | null = null;
  for (const [name, { args, fix }] of Object.entries(FORMULA_FIXES)) {
    book.registerFunction(
      name,
      (...given: EngineValue[]) => {
        if (!scratch) {
          scratch = new glue.Workbook();
          scratch.addSheet("S");
        }
        const own = builtin(scratch, name);
        return overGrids((...one) => fix(own, ...one), given);
      },
      { minArgs: args[0], maxArgs: args[1], deterministic: true, allowOverrideBuiltin: true }
    );
  }
  return {
    book,
    free: () => {
      book.free();
      scratch?.free();
    },
  };
};

let builtins: ReadonlySet<string> | null = null;

/** Whether the engine has a function by this name. */
export const hasFunction = (name: string): boolean => {
  builtins ??= new Set(
    (glue.listBuiltinFunctions() as { name: string; aliases: string[] }[]).flatMap((each) => [
      each.name,
      ...each.aliases,
    ])
  );
  // Excel's file format prefixes its newer functions.
  return builtins.has(name.toUpperCase().replace(/^_XLFN\.(_XLWS\.)?/, ""));
};
