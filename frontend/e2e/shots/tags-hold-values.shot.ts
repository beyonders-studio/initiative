import { expect, type Page, test } from "@playwright/test";

import { laterForUpdates } from "../support";
import { openCampaign } from "./help/strahd";
import { shoot } from "./shoot";

test.beforeEach(async ({ page }) => laterForUpdates(page));

/** The campaign's boss fight, as its Dungeon Master opens it from Barovia Arc. */
async function openBossFight(page: Page) {
  await openCampaign(page);
  await page.getByRole("main").getByText("Barovia Arc", { exact: true }).first().click();
  await page.getByRole("link", { name: "Defeat Strahd von Zarovich" }).first().click();
  const tags = page.getByRole("group", { name: "Tags" });
  await expect(tags.getByText("Difficulty: Deadly")).toBeVisible({ timeout: 30_000 });
  return tags;
}

// The task's tags: the community's chips, the campaign's choice tags as
// "Difficulty: Deadly", and below them its tags that hold a date, a person and
// a number.
test("tags hold values", async ({ page }) => {
  const tags = await openBossFight(page);
  const fields = page
    .locator("div")
    .filter({ has: tags })
    .filter({ has: page.getByRole("group", { name: "XP Reward" }) })
    .last();
  await fields.scrollIntoViewIfNeeded();
  await shoot(page, "tags-hold-values", fields);
});

// The picker, looked through for the campaign's Difficulty: each of its
// choices a row, the one the task holds ticked.
test("tag picker choices", async ({ page }) => {
  const tags = await openBossFight(page);
  await tags.scrollIntoViewIfNeeded();
  // From the tag icon at the field's left, clear of the chips' remove buttons.
  await tags.getByRole("combobox").click({ position: { x: 14, y: 14 } });
  await page.getByPlaceholder("Search or create tags...").fill("Difficulty");
  await expect(page.getByRole("option", { name: "Difficulty: Trivial" })).toBeVisible();
  await shoot(page, "tag-picker-choices");
});

// The campaign's own tags in its settings, each with what it holds.
test("initiative tags", async ({ page }) => {
  await openCampaign(page);
  await page.goto("/c/1/i/2/settings/properties");
  const main = page.getByRole("main");
  await expect(main.getByRole("tab", { name: "Tags", selected: true })).toBeVisible({
    timeout: 30_000,
  });
  await expect(main.getByText("XP Reward").first()).toBeVisible({ timeout: 30_000 });
  await shoot(page, "initiative-tags");
});
