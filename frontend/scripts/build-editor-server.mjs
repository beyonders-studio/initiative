// Build the document editor for the server.
//
//   pnpm build:editor-server
//
// Writes dist-editor/editor.js: src/lib/yjs/serverEditor.ts and the editor it
// imports, as one script for the backend's embedded engine
// (backend/app/services/editor_worker.py). The libraries only the browser's
// views use are left out (./app-bundle.mjs), and the browser globals the
// editor's modules read as they load are supplied by
// scripts/editor-server/prelude.js.
import { readFileSync } from "node:fs";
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
