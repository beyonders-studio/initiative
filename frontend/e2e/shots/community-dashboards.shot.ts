import { test } from "@playwright/test";

import { laterForUpdates, pastAnnouncements } from "../support";
import { openCommunityDashboard } from "./communityDashboard";
import { shoot } from "./shoot";

test.beforeEach(async ({ page }) => {
  await laterForUpdates(page);
  await pastAnnouncements(page);
});

// The community's own dashboard, as a member sees it: every tile counts across
// the initiatives they are in.
test("community dashboards", async ({ page }) => {
  await openCommunityDashboard(page);
  await shoot(page, "community-dashboards");
});
