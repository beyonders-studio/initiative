// Render the front door's pages ahead, for readers that run no JavaScript.
//
//   pnpm build:prerender
//
// Writes dist-prerender/pages.json: each page of src/pages/site/prerender.tsx
// with its title, description and markup, for the backend to serve
// (backend/app/main.py). It bundles that file as build-editor-server.mjs
// does the editor (./app-bundle.mjs) and runs it here in Node, so it needs
// nothing from `vite build`.
import { mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { basename, join } from "node:path";

import { build } from "esbuild";

import { APP_BUNDLE, ROOT } from "./app-bundle.mjs";

const LOCALES = join(ROOT, "public/locales/en");

const work = mkdtempSync(join(tmpdir(), "prerender-"));
try {
  const bundle = join(work, "prerender.cjs");
  await build({
    ...APP_BUNDLE,
    entryPoints: [join(ROOT, "src/pages/site/prerender.tsx")],
    outfile: bundle,
    format: "cjs",
    platform: "node",
    jsx: "automatic",
  });

  const resources = Object.fromEntries(
    readdirSync(LOCALES)
      .filter((name) => name.endsWith(".json"))
      .map((name) => [
        basename(name, ".json"),
        JSON.parse(readFileSync(join(LOCALES, name), "utf8")),
      ])
  );
  const { render } = createRequire(import.meta.url)(bundle);
  const pages = await render(resources);

  mkdirSync(join(ROOT, "dist-prerender"), { recursive: true });
  writeFileSync(join(ROOT, "dist-prerender/pages.json"), JSON.stringify(pages));
} finally {
  rmSync(work, { recursive: true, force: true });
}
