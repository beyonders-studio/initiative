import { expect, type Page, test } from "@playwright/test";

import { laterForUpdates } from "../../support";
import { shootHelp } from "../shoot";
import { openCampaign } from "./strahd";

test.beforeEach(async ({ page }) => laterForUpdates(page));

async function openGazetteer(page: Page) {
  await openCampaign(page, "Wikis");
  await page.getByRole("link", { name: "Barovia gazetteer" }).first().click();
  await expect(page.getByText("Where to start")).toBeVisible({ timeout: 30_000 });
}

/** The page's own switch, at the top: it remembers how it was last left. */
async function setMode(page: Page, mode: "Viewing" | "Editing") {
  const other = mode === "Viewing" ? "Editing" : "Viewing";
  const wanted = page.getByRole("button", { name: `Mode: ${mode}` }).first();
  const flip = page.getByRole("button", { name: `Mode: ${other}` }).first();
  await expect(wanted.or(flip).first()).toBeVisible();
  if (await flip.isVisible()) await flip.click();
  await expect(wanted).toBeVisible();
}

test("wiki", async ({ page }) => {
  await openGazetteer(page);
  await setMode(page, "Viewing");
  await shootHelp(page, "wikis/wiki");
});

// Opened on a line of its own, which comes out again.
test("slash menu", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 1000 });
  await openGazetteer(page);
  await setMode(page, "Editing");
  const text = page.locator(".ContentEditable__root").first();
  await expect(text).toContainText("Where to start", { timeout: 30_000 });
  await text.getByText("Everything below is somewhere").click();
  await page.keyboard.press("End");
  await page.keyboard.press("Enter");
  await page.keyboard.type("/");
  await expect(page.getByRole("option", { name: "Heading 1" })).toBeVisible();
  await shootHelp(page, "editor/slash-menu");
  await page.keyboard.press("Escape");
  await page.keyboard.press("Backspace");
  await page.keyboard.press("Backspace");
  // Long enough for the page to save it.
  await page.waitForTimeout(3000);
});

test("spreadsheet", async ({ page }) => {
  await openCampaign(page, "Files");
  await page
    .getByRole("link", { name: /Party Provisioning Ledger/ })
    .first()
    .click();
  await expect(page.getByRole("heading", { name: "Party Provisioning Ledger" })).toBeVisible();
  await page.waitForTimeout(3000);
  await shootHelp(page, "files/spreadsheet");
});

test("add a widget", async ({ page }) => {
  await openCampaign(page, "Dashboards");
  await page.getByRole("link", { name: "Campaign Overview" }).first().click();
  await page.getByRole("button", { name: "Add widget" }).first().click();
  const dialog = page.getByRole("dialog", { name: "Add a widget" });
  await dialog.getByRole("button", { name: /^Chart/ }).click();
  await shootHelp(page, "dashboards/add-widget", dialog);
});
