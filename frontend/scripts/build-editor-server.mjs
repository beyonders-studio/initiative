// Build the document editor for the server.
//
//   pnpm build:editor-server
//
// Writes dist-editor/editor.js: src/lib/yjs/serverEditor.ts and the editor it
// imports, as one script for the backend's embedded engine
// (backend/app/services/editor_worker.py). The libraries only the browser's
// views use are left out (./app-bundle.mjs), and the browser globals the
// editor's modules read as they load are supplied by
// scripts/editor-server/prelude.js. The formula engine goes beside it as
// dist-editor/formulas.wasm, which the worker loads for a spreadsheet.
import { readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";

import { build } from "esbuild";

import { APP_BUNDLE, ROOT } from "./app-bundle.mjs";

await build({
  ...APP_BUNDLE,
  entryPoints: [join(ROOT, "src/lib/yjs/serverEditor.ts")],
  outfile: join(ROOT, "dist-editor/editor.js"),
  format: "iife",
  platform: "browser",
  // A package's worker build reads no `document`.
  conditions: ["worker"],
  minify: true,
  legalComments: "none",
  banner: { js: readFileSync(join(ROOT, "scripts/editor-server/prelude.js"), "utf8") },
});

/** The most memory a spreadsheet's formulas may take on the server, in 64 KiB
 *  pages: 512 MB. The engine's module names no limit, and V8's own does not
 *  count it. */
const MAX_PAGES = 8192;

const leb128 = (value) => {
  const bytes = [];
  for (; value > 0x7f; value >>>= 7) bytes.push((value & 0x7f) | 0x80);
  return [...bytes, value];
};

const readLeb128 = (bytes, at) => {
  let value = 0;
  for (let shift = 0; ; shift += 7) {
    const byte = bytes[at++];
    value |= (byte & 0x7f) << shift;
    if (byte < 0x80) return [value, at];
  }
};

/** The module with its one memory held to `MAX_PAGES`. */
const limitMemory = (wasm) => {
  const MEMORY = 5;
  let at = 8;
  while (at < wasm.length) {
    const [size, body] = readLeb128(wasm, at + 1);
    if (wasm[at] !== MEMORY) {
      at = body + size;
      continue;
    }
    const [count, flag] = [wasm[body], wasm[body + 1]];
    if (count !== 1 || flag !== 0) break;
    const [initial] = readLeb128(wasm, body + 2);
    const memory = [1, 1, ...leb128(initial), ...leb128(MAX_PAGES)];
    return Buffer.concat([
      wasm.subarray(0, at),
      Buffer.from([MEMORY, ...leb128(memory.length), ...memory]),
      wasm.subarray(body + size),
    ]);
  }
  throw new Error("the formula engine's memory is not as expected: see limitMemory");
};

const engine = readFileSync(join(ROOT, "node_modules/formualizer/pkg/formualizer_wasm_bg.wasm"));
writeFileSync(join(ROOT, "dist-editor/formulas.wasm"), limitMemory(engine));
