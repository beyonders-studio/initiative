import { expect, test } from "@playwright/test";

import { laterForUpdates } from "../../support";
import { shootHelp } from "../shoot";
import { openCampaign } from "./strahd";

test.beforeEach(async ({ page }) => laterForUpdates(page));

// Party Vitals holds one counter of each view mode: hit points as progress
// bars, a number and a segmented clock, in rows, as a person starts on them.
test("counter group", async ({ page }) => {
  await openCampaign(page, "Counters");
  await page.getByText("Party Vitals (Strahd)", { exact: true }).click();
  await expect(page.getByRole("button", { name: "Reset All" })).toBeVisible({ timeout: 30_000 });
  const rows = page.getByRole("button", { name: "Show as Rows" });
  if (await rows.count()) await rows.click();
  const last = page.getByText("Long Rest Clock", { exact: true });
  await expect(last).toBeVisible();
  // Tall enough for the last counter whole, with the floating buttons under it.
  const box = await last
    .locator("xpath=ancestor::*[contains(@class, 'rounded-lg')][1]")
    .boundingBox();
  if (!box) throw new Error("Long Rest Clock has no box");
  await page.setViewportSize({ width: 1280, height: Math.ceil(box.y + box.height) + 96 });
  await shootHelp(page, "counters/counter-group", page.getByRole("main"));
});
