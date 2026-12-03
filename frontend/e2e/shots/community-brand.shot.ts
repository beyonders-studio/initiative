import { expect, test } from "@playwright/test";

import { laterForUpdates } from "../support";
import { shoot } from "./shoot";

/** The seed's first community, branded as its settings page saves a brand. */
const BRAND = {
  colors: {
    primary: "#1f5f3f",
    secondary: "#8c2f39",
    accent: "#c9a227",
    text: "#1f2421",
    background: "#f4efe6",
  },
  fonts: { heading: { name: "Georgia" } },
};

test.beforeEach(async ({ page }) => laterForUpdates(page));

test("community-brand", async ({ page }) => {
  await page.goto("/c/1/settings/community");
  // Saved from the page, as the settings page saves it.
  const saved = await page.evaluate(async (brand) => {
    const response = await fetch("/api/v1/c/1/brand/", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(brand),
    });
    return response.ok;
  }, BRAND);
  expect(saved).toBe(true);
  await page.reload();

  const section = page
    .getByText("Brand", { exact: true })
    .locator("xpath=ancestor::div[contains(concat(' ', @class, ' '), ' bg-card ')][1]");
  await expect(section.getByText("Primary Community")).toHaveCSS("font-family", /^Georgia/);
  await section.scrollIntoViewIfNeeded();
  await shoot(page, "community-brand", section);
});
