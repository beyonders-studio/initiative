// What it takes to bundle the app's own code with esbuild rather than Vite:
// the `@` alias, Vite's build-time globals and `?raw` imports, assets read as
// nothing, and the libraries only the browser's views use left out.
// build-editor-server.mjs and build-prerender.mjs each add where their bundle
// runs.
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

export const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..");
const STUB = join(ROOT, "scripts/editor-server/stub");
const VIEWS_ONLY = [
  "@excalidraw/excalidraw",
  "@excalidraw/mermaid-to-excalidraw",
  "mermaid",
  "katex",
];
// The views that load the widget runtime lazily, which neither bundle draws.
const LAZY_VIEWS = new RegExp(
  `^@/components/(${[
    "editor/nodes/widget-block",
    "editor/plugins/widget-insert",
    "tools/files/spreadsheet/SpreadsheetWidgets",
  ].join("|")})$`
);
const VERSION = readFileSync(join(ROOT, "../VERSION"), "utf8").trim();
const CLOUD_ORIGIN = readFileSync(join(ROOT, "../CLOUD_ORIGIN"), "utf8").trim();

export const APP_BUNDLE = {
  bundle: true,
  alias: {
    "@": join(ROOT, "src"),
    ...Object.fromEntries(VIEWS_ONLY.map((name) => [name, STUB])),
  },
  plugins: [
    {
      // A module's source as text, as Vite hands over a `?raw` import.
      name: "raw",
      setup: (bundle) => {
        bundle.onResolve({ filter: /\?raw$/ }, ({ path, resolveDir }) => ({
          path: join(resolveDir, path.slice(0, -"?raw".length)),
          namespace: "raw",
        }));
        bundle.onLoad({ filter: /./, namespace: "raw" }, ({ path }) => ({
          contents: readFileSync(path, "utf8"),
          loader: "text",
        }));
      },
    },
    {
      name: "lazy-views",
      setup: (bundle) =>
        bundle.onResolve({ filter: LAZY_VIEWS }, () => ({ path: join(STUB, "index.cjs") })),
    },
  ],
  loader: {
    ".css": "empty",
    ".svg": "empty",
    ".png": "empty",
    ".woff2": "empty",
    ".wav": "empty",
    ".mp3": "empty",
  },
  define: {
    "process.env.NODE_ENV": '"production"',
    "import.meta.env": JSON.stringify({ MODE: "production", PROD: true, DEV: false }),
    __APP_VERSION__: JSON.stringify(VERSION),
    __CLOUD_ORIGIN__: JSON.stringify(CLOUD_ORIGIN),
    __IS_CAPACITOR__: "false",
    __EMOJIBASE_URL__: '""',
    __PDFJS_WORKER_URL__: '""',
    __PDFJS_WASM_URL__: '""',
    __FORMULA_ENGINE_URL__: '""',
  },
  logLevel: "error",
};
