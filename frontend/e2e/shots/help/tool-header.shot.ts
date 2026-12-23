import { expect, test } from "@playwright/test";

import { laterForUpdates } from "../../support";
import { shootHelp } from "../shoot";
import { bottomOf, pageDownTo } from "./frame";
import { openCampaign } from "./strahd";

test.beforeEach(async ({ page }) => laterForUpdates(page));

// Barovia Arc as the Dungeon Master sees it: the band in the campaign's colour,
// the breadcrumb and Settings, the name with its bookmark and bell, and the
// strip under it. Wide enough for the whole strip to fit without scrolling.
test("tool header", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await openCampaign(page);
  await page.getByRole("main").getByText("Barovia Arc", { exact: true }).first().click();
  const title = page.getByRole("heading", { name: "Barovia Arc", level: 1 });
  await expect(title).toBeVisible({ timeout: 30_000 });
  const header = page.locator("header").filter({ has: title });
  await expect(header.getByRole("link", { name: "Settings" })).toBeVisible();
  await expect(header.getByText("Metadata", { exact: true })).toBeVisible();

  const strip = (await bottomOf(header)) + 16;
  await shootHelp(page, "tools/tool-header", await pageDownTo(page, strip));
});
