import { expect, test } from "@playwright/test";

import { laterForUpdates } from "../support";
import { api } from "./help/request";
import { shoot } from "./shoot";
import { signInAs } from "./signedIn";

test.beforeEach(async ({ page }) => laterForUpdates(page));

const NAME = "The Second Tarokka Reading";

const text = (words: string) => ({ type: "text", version: 1, text: words, format: 0 });
const block = (type: string, children: object[], rest = {}) => ({
  type,
  version: 1,
  children,
  ...rest,
});

/** A card, in front of the text, `x` px into the column and `y` under its line. */
const card = (name: string, fill: string, x: number, y: number) => ({
  type: "shape",
  version: 1,
  shape: "roundRect",
  width: 130,
  height: 180,
  fill,
  $: { altText: name, wrap: { mode: "front", x, y } },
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
        card("The Raven", "blue", 20, 60),
        card("The Tempter", "red", 190, 110),
        card("The Broken One", "green", 470, 85),
        text("Madam Eva lays three cards across the table."),
      ]),
    ],
  },
};

test("align-and-distribute", async ({ page }) => {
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
  const names = ["The Raven", "The Tempter", "The Broken One"];
  const cards = names.map((name) => page.getByRole("group", { name }));
  await expect(cards[0]).toBeVisible({ timeout: 60_000 });
  await page.getByRole("button", { name: "Fullscreen", exact: true }).click();
  await cards[0].click({ position: { x: 60, y: 8 } });
  await cards[1].click({ position: { x: 60, y: 8 }, modifiers: ["Shift"] });
  await cards[2].click({ position: { x: 60, y: 8 }, modifiers: ["Shift"] });
  await page.getByRole("tab", { name: "Shape" }).click();

  const align = page.getByRole("button", { name: "Align", exact: true });
  const pick = async (name: string) => {
    await align.click();
    await page.getByRole("menuitem", { name }).click();
  };
  await pick("Line up top edges");
  await pick("Distribute across");
  await align.click();
  await expect(page.getByRole("menuitem", { name: "Distribute down" })).toBeVisible();
  await shoot(page, "align-and-distribute");
  await api(page, "DELETE", `/c/1/files/${file.id}`);
});
