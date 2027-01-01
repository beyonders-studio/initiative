import { expect, test } from "@playwright/test";

import { laterForUpdates } from "../support";
import { api } from "./help/request";
import { shoot } from "./shoot";
import { signInAs } from "./signedIn";

test.beforeEach(async ({ page }) => laterForUpdates(page));

const NAME = "Watches on the road to Vallaki";

const cell = (words: string, backgroundColor: string | null) => ({
  type: "tablecell",
  version: 1,
  headerState: 0,
  colSpan: 1,
  rowSpan: 1,
  backgroundColor,
  children: [
    {
      type: "paragraph",
      version: 1,
      children: [{ type: "text", version: 1, text: words, format: 0 }],
    },
  ],
});
const row = (fill: string | null, ...words: string[]) => ({
  type: "tablerow",
  version: 1,
  children: words.map((each) => cell(each, fill)),
});

/** A table filled by hand, no color picked for its text. */
const WATCHES = {
  root: {
    type: "root",
    version: 1,
    children: [
      {
        type: "table",
        version: 1,
        children: [
          row("theme:dark2", "Watch", "Who", "What they saw"),
          row("#ffffff", "First", "Ireena", "Lights in the trees, keeping pace"),
          row("theme:primary-lighter-80", "Second", "Ismark", "Nothing. He may have slept."),
          row("#ffffff", "Third", "Ezmerelda", "A carriage with nobody driving"),
        ],
      },
    ],
  },
};

test("filled-cells", async ({ page }) => {
  // Tall, so the page's buttons are clear of the table.
  await page.setViewportSize({ width: 1280, height: 1400 });
  await signInAs(page, "user1@example.com");
  type Named = { items: { id: number; name: string }[] };
  const initiatives = await api<Named>(page, "GET", "/c/1/initiatives");
  const strahd = initiatives.items.find(({ name }) => name === "Campaign: Curse of Strahd");
  if (!strahd) throw new Error("No Curse of Strahd campaign");
  const { items } = await api<Named>(page, "GET", "/c/1/files?page_size=100");
  const file =
    items.find(({ name }) => name === NAME) ??
    (await api<{ id: number }>(page, "POST", "/c/1/files", {
      name: NAME,
      initiative_id: strahd.id,
      content: WATCHES,
    }));
  await page.goto(`/c/1/i/${strahd.id}/files/${file.id}`);

  // A dev server's first connection to a room sometimes never settles; the
  // page is opened again until the document arrives.
  const body = page.locator(".ContentEditable__root");
  let opened = 0;
  await expect(async () => {
    if (opened++ > 0) await page.reload();
    await expect(body).toContainText("Ezmerelda", { timeout: 15_000 });
  }).toPass({ timeout: 90_000 });
  await shoot(page, "filled-cells", body.locator("table"));
});
