import { expect, test } from "@playwright/test";

import { laterForUpdates } from "../support";
import { api } from "./help/request";
import { shoot } from "./shoot";
import { signInAs } from "./signedIn";

test.beforeEach(async ({ page }) => laterForUpdates(page));

const NAME = "Castle Ravenloft: reading the door";

const block = (type: string, words: string, rest = {}) => ({
  type,
  version: 1,
  children: [{ type: "text", version: 1, text: words, format: 0 }],
  ...rest,
});

const NOTES = {
  root: {
    type: "root",
    version: 1,
    children: [
      block("heading", NAME, { tag: "h1" }),
      block("paragraph", "Three signs are cut into the crypt door. Press them in this order:"),
      block("paragraph", "First the sun, then "),
    ],
  },
};

test("symbols", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 1000 });
  await signInAs(page, "user1@example.com");
  type Named = { items: { id: number; name: string }[] };
  const initiatives = await api<Named>(page, "GET", "/c/1/initiatives");
  const strahd = initiatives.items.find(({ name }) => name === "Campaign: Curse of Strahd");
  if (!strahd) throw new Error("No Curse of Strahd campaign");
  const file = await api<{ id: number }>(page, "POST", "/c/1/files", {
    name: `${NAME} ${Date.now()}`,
    initiative_id: strahd.id,
    content: NOTES,
  });
  await page.goto(`/c/1/i/${strahd.id}/files/${file.id}`);

  const body = page.locator(".ContentEditable__root");
  let opened = 0;
  await expect(async () => {
    if (opened++ > 0) await page.reload();
    await expect(body).toContainText("First the sun", { timeout: 15_000 });
  }).toPass({ timeout: 90_000 });

  const search = page.getByRole("textbox", { name: "Find a symbol by name or code" });

  // From the slash menu, whose dialog gives the caret back.
  await body.getByText("First the sun").click();
  await page.keyboard.press("End");
  await page.keyboard.type("/symbol");
  await page.keyboard.press("Enter");
  await search.fill("greek small omega");
  await search.press("Enter");
  await expect(body).toContainText("First the sun, then ω");

  // From the Insert tab.
  await page.getByRole("tab", { name: "Insert", exact: true }).click();
  await page.getByRole("button", { name: "Symbol", exact: true }).click();
  await search.fill("2192");
  await search.press("Enter");
  await expect(body).toContainText("First the sun, then ω→");
  // Opened again while it closes, it would keep its search.
  await expect(search).toHaveCount(0);

  await page.getByRole("button", { name: "Symbol", exact: true }).click();
  await page.getByRole("combobox", { name: "Subset" }).click();
  await page.getByRole("option", { name: "Geometric Shapes" }).click();
  await page.getByRole("option", { name: "White Diamond", exact: true }).hover();
  await expect(page.getByText("Character code: 25C7")).toBeVisible();
  await shoot(page, "symbols");
});
