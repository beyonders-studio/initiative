import { expect, test } from "@playwright/test";

import { laterForUpdates } from "../support";
import { giveWork, leaveComments, primaryCommunity } from "./communityActivity";
import { shoot } from "./shoot";
import { signInAs } from "./signedIn";

test.beforeEach(async ({ page }) => laterForUpdates(page));

// The front page's activity as a member sees it: two cards waiting on them, a
// finished task, and what people said.
test("activity feed", async ({ page }) => {
  const community = await primaryCommunity(page);
  await leaveComments(community);
  await signInAs(page, "user1@example.com");
  const me = await (await page.request.get("/api/v1/me")).json();
  await giveWork(community, me.id);
  await page.getByRole("button", { name: "Switch to Primary Community" }).click();
  await expect(page.getByRole("button", { name: "Mark done" }).first()).toBeVisible({
    timeout: 30_000,
  });
  await page.setViewportSize({ width: 1280, height: 1900 });
  await shoot(page, "activity-feed", page.getByRole("region", { name: "Today" }));
});
