import { expect, test } from "@playwright/test";

import { laterForUpdates } from "../support";
import { api } from "./help/request";
import { shoot } from "./shoot";
import { signInAs } from "./signedIn";

test.beforeEach(async ({ page }) => laterForUpdates(page));

const NAME = "The Tarokka Reading";

const text = (words: string) => ({ type: "text", version: 1, text: words, format: 0 });
const block = (type: string, children: object[], rest = {}) => ({
  type,
  version: 1,
  children,
  ...rest,
});

/** A card, in front of the text, `x` px into the column. */
const card = (name: string, fill: string, x: number) => ({
  type: "shape",
  version: 1,
  shape: "roundRect",
  width: 130,
  height: 180,
  fill,
  $: { altText: name, wrap: { mode: "front", x, y: 60 } },
  textBody: {
    editorState: {
      root: { type: "root", version: 1, children: [block("paragraph", [text(name)])] },
    },
  },
});

const READING = {
  root: {
    type: "root",
    version: 1,
    $: {
      pgSz: { w: 12240, h: 15840 },
      pgMar: { top: 1440, right: 1440, bottom: 1440, left: 1440 },
    },
    children: [
      block("heading", [text(NAME)], { tag: "h1" }),
      block("paragraph", [
        card("The Raven", "blue", 40),
        card("The Tempter", "red", 250),
        card("The Broken One", "green", 460),
        text("Madam Eva lays three cards across the table."),
      ]),
    ],
  },
};

test("page-guides", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await signInAs(page, "user1@example.com");
  type Named = { items: { id: number; name: string }[] };
  const initiatives = await api<Named>(page, "GET", "/c/1/initiatives");
  const strahd = initiatives.items.find(({ name }) => name === "Campaign: Curse of Strahd");
  if (!strahd) throw new Error("No Curse of Strahd campaign");
  // Left by a run that stopped partway.
  const files = await api<Named>(
    page,
    "GET",
    `/c/1/files?initiative_id=${strahd.id}&page_size=100`
  );
  for (const { id, name } of files.items) {
    if (name.startsWith(NAME)) await api(page, "DELETE", `/c/1/files/${id}`);
  }
  const file = await api<{ id: number }>(page, "POST", "/c/1/files", {
    name: NAME,
    initiative_id: strahd.id,
    content: READING,
  });
  await page.goto(`/c/1/i/${strahd.id}/files/${file.id}`);
  const card = page.getByRole("group", { name: "The Raven" });
  await expect(card).toBeVisible({ timeout: 60_000 });

  await page.getByRole("button", { name: "Fullscreen", exact: true }).click();
  await page.getByRole("menuitem", { name: "View", exact: true }).click();
  await page.getByRole("menuitemcheckbox", { name: "Ruler" }).click();
  await page.keyboard.press("Escape");

  // A line across the page under the ruler above it, at the cards' top, and
  // one down it from the ruler beside it, at the first card's edge.
  const sheet = await page.locator("[data-page-sheet]").first().boundingBox();
  const at = await card.boundingBox();
  if (!sheet || !at) throw new Error("No page");
  const pull = async (from: [number, number], to: [number, number]) => {
    await page.mouse.move(...from);
    await page.mouse.down();
    await page.mouse.move(...to, { steps: 8 });
    await page.mouse.up();
  };
  await pull([sheet.x + 200, sheet.y - 34], [sheet.x + 200, at.y]);
  await pull([sheet.x - 10, sheet.y + 200], [at.x, sheet.y + 200]);
  await expect(page.locator("[data-guide]")).toHaveCount(2);
  await shoot(page, "page-guides");
  await api(page, "DELETE", `/c/1/files/${file.id}`);
});
