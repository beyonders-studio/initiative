import { expect, test } from "@playwright/test";

import { laterForUpdates } from "../../support";
import { leaveComments, primaryCommunity } from "../communityActivity";
import { shootHelp } from "../shoot";
import { signInAs } from "../signedIn";

test.beforeEach(async ({ page }) => laterForUpdates(page));

// A member who is in the community's initiatives, so the front page has
// their players' comments and what's coming up on it.
test("community front page", async ({ page }) => {
  await leaveComments(await primaryCommunity(page));
  await signInAs(page, "user1@example.com");
  await page.getByRole("button", { name: "Switch to Primary Community" }).click();
  await expect(page.getByRole("heading", { name: "Primary Community", level: 1 })).toBeVisible({
    timeout: 30_000,
  });
  await expect(page.getByText("Thorn Ironforge commented").first()).toBeVisible();
  // Wide enough for the initiative cards' names, and tall enough to reach from
  // the banner to the first row of Coming up, with the floating buttons just
  // under it.
  await page.setViewportSize({ width: 1440, height: 800 });
  const firstComingUp = page
    .getByRole("listitem")
    .filter({ hasText: /^.*(Task due|Task starts|Event|Project starts|Project ends|Poll closes)/ })
    .first();
  await expect(firstComingUp).toBeAttached({ timeout: 30_000 });
  const box = await firstComingUp.boundingBox();
  if (!box) throw new Error("Coming up has nothing in it");
  await page.setViewportSize({ width: 1440, height: Math.ceil(box.y + box.height) + 96 });
  await shootHelp(page, "communities/community-front-page", page.getByRole("main"));
});
