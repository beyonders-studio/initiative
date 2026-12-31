import { expect, test } from "@playwright/test";

import { laterForUpdates } from "../support";
import { send } from "./help/request";
import { shoot } from "./shoot";
import { signInAs } from "./signedIn";

test.beforeEach(async ({ page }) => laterForUpdates(page));

const NAME = "Session 1 Recap: Into the Mists";

test("suggestions", async ({ page }) => {
  // Its writer, suggesting in their own session recap.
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

  // From the document as it stands: whatever an earlier run suggested goes.
  const mode = (name: string) => page.getByRole("button", { name: `Mode: ${name}` });
  const switcher = page.getByRole("button", { name: /^Mode: / });
  await switcher.click();
  await page.getByRole("menuitemradio", { name: /^Suggesting/ }).click();
  await expect(mode("Suggesting")).toBeVisible();
  await page.getByRole("tab", { name: "Review", exact: true }).click();
  const rejectAll = page.getByRole("button", { name: "Reject all" });
  if (await rejectAll.isEnabled()) await rejectAll.click();
  await expect(rejectAll).toBeDisabled();

  // A sentence added at the end of the first paragraph, and its first word
  // taken away.
  await text.locator("p").first().click();
  await page.keyboard.press("End");
  await page.keyboard.type(" It was bitterly cold.");
  await expect(text.locator(".suggestion-insert")).toContainText("It was bitterly cold.");
  await page.keyboard.press("Control+Home");
  await page.keyboard.press("Control+ArrowRight");
  await page.keyboard.press("Control+Backspace");
  await expect(text.locator(".suggestion-delete")).toContainText("The");

  const cards = page.locator("[data-suggestion-card]");
  await expect(cards).toHaveCount(2);
  await expect(cards.first()).toContainText("Delete “The”");

  // Neither picked, so both cards sit level with their words.
  await text.locator("p").nth(1).click();
  await expect(page.locator("[data-suggestion-card] textarea")).toHaveCount(0);
  const editor = text.locator(
    "xpath=ancestor::div[contains(concat(' ', @class, ' '), ' rounded-lg ')][1]"
  );
  await shoot(page, "suggestions", editor);

  // The same paragraphs, one centered and one made a list.
  await rejectAll.click();
  await expect(cards).toHaveCount(0);
  await page.getByRole("tab", { name: "Home", exact: true }).click();
  await text.locator("p").first().click();
  await page.getByRole("button", { name: "Center Align" }).first().click();
  await text.locator("p").nth(1).click();
  await page.getByRole("button", { name: "Bulleted list" }).first().click();
  await expect(cards).toHaveCount(2);
  await shoot(page, "suggest-formatting", editor);

  // Back to Editing, for the next run and the other shots.
  await page.getByRole("tab", { name: "Review", exact: true }).click();
  await rejectAll.click();
  await expect(cards).toHaveCount(0);
  await switcher.click();
  await page.getByRole("menuitemradio", { name: /^Editing/ }).click();
  await expect(mode("Editing")).toBeVisible();
});
