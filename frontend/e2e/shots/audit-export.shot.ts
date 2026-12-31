import { expect, test } from "@playwright/test";

import { laterForUpdates } from "../support";
import { shoot } from "./shoot";
import { signInAs } from "./signedIn";

test.beforeEach(async ({ page }) => laterForUpdates(page));

// Needs a dev server started with AUDIT_EXPORT_ENABLED=true.
test("audit-export", async ({ page }) => {
  // An operator turns it on for the community, and its superadmin sees it.
  await signInAs(page, "operator@example.com");
  const allowed = await page.evaluate(async () => {
    const response = await fetch("/api/v1/settings/communities/1", {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ audit_export_enabled: true }),
    });
    return response.ok;
  });
  expect(allowed).toBe(true);
  await signInAs(page, "superadmin@example.com");
  await page.goto("/c/1/settings/data");

  const section = page
    .getByText("Export the audit log", { exact: true })
    .locator("xpath=ancestor::div[contains(concat(' ', @class, ' '), ' bg-card ')][1]");
  await expect(section.getByRole("button", { name: "Export", exact: true })).toBeVisible();
  // Centered, clear of the floating Create button.
  await section.evaluate((card) => card.scrollIntoView({ block: "center" }));
  await shoot(page, "audit-export", section);
});
