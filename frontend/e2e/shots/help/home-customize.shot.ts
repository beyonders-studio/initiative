import { expect, test } from "@playwright/test";

import { laterForUpdates } from "../../support";
import { shootHelp } from "../shoot";
import { signInAs } from "../signedIn";
import { pageDownTo } from "./frame";
import { api } from "./request";

test.beforeEach(async ({ page }) => laterForUpdates(page));

type Preferences = { items: Record<string, unknown> };

/** The person's home views and layouts, as stored. */
const homePreferences = async (page: Parameters<typeof api>[0]) => {
  const { items } = await api<Preferences>(page, "GET", "/user-view-preferences");
  return Object.fromEntries(Object.entries(items).filter(([key]) => key.startsWith("home:")));
};

// The Dungeon Master's Home while customizing, their Focus list full of the
// campaign's tasks. Customizing saves nothing until a widget moves, so the
// shot presses Done untouched and checks Home is stored as it was.
test("home customize", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 1000 });
  await signInAs(page, "user1@example.com");
  const before = await homePreferences(page);
  const customize = page.getByRole("button", { name: "Customize" });
  await expect(customize).toBeEnabled({ timeout: 30_000 });
  await customize.click();
  const done = page.getByRole("button", { name: "Done" });
  await expect(done).toBeVisible();
  await expect(page.getByRole("button", { name: "Remove My tasks" })).toBeVisible();

  // Down to the top of the third widget.
  const third = await page.locator("[data-canvas-handle]").nth(2).boundingBox();
  if (!third) throw new Error("Home has no third widget");
  await shootHelp(page, "your-space/home-customize", await pageDownTo(page, third.y + 60));

  await done.click();
  await expect(customize).toBeVisible();
  expect(await homePreferences(page)).toEqual(before);
});
