import { expect, test } from "@playwright/test";

import { laterForUpdates } from "../support";
import { shoot } from "./shoot";

test.beforeEach(async ({ page }) => laterForUpdates(page));

test("community-units", async ({ page }) => {
  await page.goto("/c/1/settings/community");
  const units = page.getByRole("combobox", { name: "Units" });
  await expect(units).toHaveText("Auto");
  const section = units.locator(
    "xpath=ancestor::div[contains(concat(' ', @class, ' '), ' bg-card ')][1]"
  );
  await section.evaluate((card) => card.scrollIntoView({ block: "center" }));
  await shoot(page, "community-units", section);
});
