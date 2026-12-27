/** Formualizer's glue on its own: what its typed entry exports, and the call
 *  that hands it the started module. The package types only the entry. */
declare module "formualizer/pkg/formualizer_wasm_bg.js" {
  export * from "formualizer/pkg/formualizer_wasm.js";
  export function __wbg_set_wasm(exports: WebAssembly.Exports): void;
}
