import { readFileSync } from "node:fs";

import { startFormulaEngine } from "./formula-engine";

/** Start the engine from the installed package: a test has nothing to fetch
 *  it from. */
export const startEngineForTests = (): void => {
  const file = "node_modules/formualizer/pkg/formualizer_wasm_bg.wasm";
  startFormulaEngine(new WebAssembly.Module(readFileSync(file)));
};
