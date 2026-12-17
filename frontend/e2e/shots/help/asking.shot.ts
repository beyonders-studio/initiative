import { expect, type Page, test } from "@playwright/test";

import { laterForUpdates } from "../../support";
import { shootHelp } from "../shoot";
import { signInAs } from "../signedIn";
import { SAM } from "./bakery";
import { card } from "./frame";

// Help, feedback and reports, each written and left unsent.
test.beforeEach(async ({ page }) => laterForUpdates(page));

async function fromAccountMenu(page: Page, item: string) {
  await signInAs(page, SAM);
  await page
    .getByText(/^dungeon-master#\d+$/)
    .first()
    .click();
  await page.getByRole("menuitem", { name: item }).click();
}

test("help panel", async ({ page }) => {
  await fromAccountMenu(page, "Help");
  const dialog = page.getByRole("dialog", { name: "Help" });
  await dialog.getByPlaceholder(/Search/).fill("invite people");
  await expect(dialog.getByText("Invite people with a link").first()).toBeVisible({
    timeout: 20_000,
  });
  await shootHelp(page, "help/help-panel", dialog);
});

test("feedback", async ({ page }) => {
  await fromAccountMenu(page, "Send feedback");
  const dialog = page.getByRole("dialog");
  await dialog.getByText("Suggest an idea").click();
  await dialog.getByRole("textbox").first().fill("A way to print the day's orders, one per page.");
  await page.locator(":focus").blur();
  await shootHelp(page, "help/send-feedback", dialog);
});

test("report", async ({ page }) => {
  await signInAs(page, "user2@example.com");
  await page.goto("/c/1/i/2/posts");
  await page
    .getByRole("button", { name: /^Report/ })
    .first()
    .click();
  const dialog = page.getByRole("dialog", { name: "Report this" });
  await dialog.getByRole("combobox").click();
  await page.getByRole("option", { name: "Harassment" }).click();
  await expect(dialog.getByRole("button", { name: /^Remove / })).toBeVisible();
  await shootHelp(page, "moderation/report", dialog);
});

test("reports queue", async ({ page }) => {
  // Tall enough that the floating buttons sit below the card.
  await page.setViewportSize({ width: 1280, height: 1400 });
  await signInAs(page, "admin1@example.com");
  await page.goto("/c/1/i/2/moderation");
  await shootHelp(page, "moderation/queue", card(page, "The same link, posted on every task."));
});

test("installed plug-ins", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 1100 });
  await signInAs(page, "superadmin@example.com");
  await page.goto("/c/1/settings/integrations");
  const main = page.getByRole("main");
  await expect(main.getByText("Community calendar", { exact: true })).toBeVisible();
  await shootHelp(page, "marketplace/installed-plugins", card(main, "Community calendar"));
});
