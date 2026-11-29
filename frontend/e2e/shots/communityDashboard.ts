import { expect, type Page } from "@playwright/test";

import { signInAs } from "./signedIn";

/** The seed's community dashboard (scripts/seed/plugins.py), opened as user1,
 *  a member, from the Community dashboards plug-in in Primary Community. Its
 *  tiles count across the initiatives user1 is in. */
export async function openCommunityDashboard(page: Page) {
  await signInAs(page, "user1@example.com");
  await page.getByRole("button", { name: "Switch to Primary Community" }).click();
  // The sidebar shows two plug-ins and folds the rest under "1 more".
  const plugins = page
    .getByRole("list")
    .filter({ has: page.getByRole("link", { name: "Community calendar", exact: true }) });
  await plugins.getByRole("button", { name: /more$/ }).click();
  await page.getByRole("link", { name: "Community dashboards", exact: true }).first().click();
  await page.getByRole("link", { name: "Across the community" }).first().click();
  await expect(page.getByRole("heading", { name: "Across the community" })).toBeVisible({
    timeout: 30_000,
  });
  await expect(page.getByText("Work by status")).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText("Coming up in the community")).toBeVisible();
  await expect(page.getByText("Projects", { exact: true }).first()).toBeVisible();
  // The chart grows its bars into place by script, which the capture's
  // animation switch does not stop: wait until they hold still.
  const bar = page.locator(".recharts-bar-rectangle").first();
  let last = -1;
  await expect
    .poll(
      async () => {
        const height = (await bar.boundingBox())?.height ?? -1;
        const settled = height > 0 && height === last;
        last = height;
        return settled;
      },
      { intervals: [250] }
    )
    .toBe(true);
}
