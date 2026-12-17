import { expect, test } from "@playwright/test";

import { laterForUpdates } from "../../support";
import { shootHelp } from "../shoot";
import { signInAs } from "../signedIn";
import { SAM } from "./bakery";
import { card } from "./frame";

test.use({ viewport: { width: 1280, height: 1000 } });

test.beforeEach(async ({ page }) => {
  await laterForUpdates(page);
  await signInAs(page, SAM);
  await page.goto("/profile/security");
});

// Set up as far as the code, which is never typed, so nothing turns on.
test("two-factor", async ({ page }) => {
  await page.getByRole("button", { name: "Set up two-factor authentication" }).click();
  const proof = page.getByRole("dialog", { name: "Prove it's you" });
  await proof.getByRole("button", { name: "Enter your password" }).click();
  await proof.getByLabel("Password").fill("changeme");
  await proof.getByRole("button", { name: "Continue" }).click();
  const dialog = page.getByRole("dialog", { name: "Set up two-factor authentication" });
  await expect(dialog.getByText("Can't scan it?")).toBeVisible();
  await shootHelp(page, "account/two-factor", dialog);
});

test("api key", async ({ page }) => {
  await page.getByRole("button", { name: "New API key" }).click();
  const dialog = page.getByRole("dialog", { name: "Generate an API key" });
  await dialog.getByLabel("Key name").fill("weekly-report-script");
  await dialog.getByRole("checkbox", { name: "Read-only" }).click();
  await shootHelp(page, "account/api-key", dialog);
});

test("passkeys", async ({ page }) => {
  await shootHelp(page, "account/passkeys", card(page, "Passkeys"));
});
