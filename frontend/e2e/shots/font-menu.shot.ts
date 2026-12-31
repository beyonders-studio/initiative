import { expect, test } from "@playwright/test";

import { laterForUpdates } from "../support";
import { send } from "./help/request";
import { shoot } from "./shoot";
import { signInAs } from "./signedIn";

test.beforeEach(async ({ page }) => laterForUpdates(page));

const NAME = "Session 1 Recap: Into the Mists";

test("font-menu", async ({ page }) => {
  // Its writer, in their own session recap.
  await signInAs(page, "user1@example.com");
  const listed = await send(page, "GET", "/c/1/files?page_size=100");
  const { items } = JSON.parse(listed.text) as {
    items: { id: number; initiative_id: number; name: string }[];
  };
  const file = items.find((item) => item.name === NAME);
  if (!file) throw new Error(`No ${NAME}`);
  await page.goto(`/c/1/i/${file.initiative_id}/files/${file.id}`);

  // A dev server's first connection to a room sometimes never settles; the
  // page is opened again until the document arrives.
  const text = page.locator(".ContentEditable__root");
  let opened = 0;
  await expect(async () => {
    if (opened++ > 0) await page.reload();
    await expect(text).toContainText("Barovia", { timeout: 15_000 });
  }).toPass({ timeout: 90_000 });

  // The first paragraph, set in Georgia from the menu.
  const paragraph = text.locator("p").first();
  const font = page.getByRole("combobox", { name: "Font" });
  const setFont = async (name: string) => {
    await paragraph.click({ clickCount: 3 });
    await font.click();
    await page.getByRole("option", { name, exact: true }).click();
  };
  await setFont("Georgia");
  await expect(paragraph.locator("span").first()).toHaveCSS("font-family", /^Georgia/);

  await paragraph.click();
  await font.click();
  await expect(page.getByRole("option", { name: "Georgia", exact: true })).toBeVisible();
  await shoot(
    page,
    "font-menu",
    text.locator("xpath=ancestor::div[contains(concat(' ', @class, ' '), ' rounded-lg ')][1]")
  );

  // Back as it was, for the next run and the other shots.
  await page.keyboard.press("Escape");
  await paragraph.click({ clickCount: 3 });
  await page.getByRole("button", { name: "Clear Formatting" }).click();
  await expect(paragraph.locator("span").first()).not.toHaveCSS("font-family", /^Georgia/);
});
