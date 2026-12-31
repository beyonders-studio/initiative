import { expect, test } from "@playwright/test";

import { laterForUpdates } from "../../support";
import { shootHelp } from "../shoot";
import { openBakery } from "./bakery";
import { bottomOf, card, pageDownTo } from "./frame";

// Sam setting things up. Every box here is filled in and left unsaved.
test.use({ viewport: { width: 1280, height: 1500 } });

test.beforeEach(async ({ page }) => laterForUpdates(page));

test("create community", async ({ page }) => {
  await openBakery(page);
  await page.getByRole("button", { name: "Create Community" }).click();
  const dialog = page.getByRole("dialog", { name: "Create a new community" });
  await dialog.getByLabel("Community name").fill("Fairview Bakery");
  await dialog.getByLabel("Description").fill("Bread, cakes and the cafés we deliver to.");
  await page.locator(":focus").blur();
  await shootHelp(page, "getting-started/create-community", dialog);
});

test("new initiative", async ({ page }) => {
  const { community } = await openBakery(page);
  await page.goto(community);
  await page
    .getByRole("button", { name: /New initiative/i })
    .first()
    .click();
  const dialog = page.getByRole("dialog", { name: "New initiative" });
  await dialog.getByLabel("Name", { exact: true }).fill("Storefront");
  await dialog.getByRole("button", { name: "Next: Tools" }).click();
  await expect(dialog.getByText("What is it made of?")).toBeVisible();
  await shootHelp(page, "initiatives/new-initiative-tools", dialog);
});

test("new project", async ({ page }) => {
  const { wholesale } = await openBakery(page);
  await page.goto(`${wholesale}/projects`);
  await page.getByRole("button", { name: "Add Project" }).first().click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Name", { exact: true }).fill("Wedding cakes");
  await page.locator(":focus").blur();
  await shootHelp(page, "projects/new-project", dialog);
});

test("select tasks", async ({ page }) => {
  const { wholesale, ordersId } = await openBakery(page);
  await page.goto(`${wholesale}/projects/${ordersId}`);
  await page.getByRole("button", { name: "Select", exact: true }).click();
  const rows = page.getByRole("checkbox", { name: /^Select / }).filter({ visible: true });
  await rows.nth(1).click();
  await rows.nth(2).click();
  const last = page
    .getByRole("link", { name: "Order more delivery crates" })
    .filter({ visible: true })
    .first();
  await shootHelp(
    page,
    "projects/select-tasks",
    await pageDownTo(page, (await bottomOf(last)) + 28)
  );
});

test("task statuses", async ({ page }) => {
  const { wholesale, ordersId } = await openBakery(page);
  await page.goto(`${wholesale}/projects/${ordersId}/settings/task-statuses`);
  await page.getByPlaceholder("Status name").fill("Out for delivery");
  await page.locator(":focus").blur();
  await shootHelp(page, "projects/task-statuses", card(page, "Add status"));
});

test("add type", async ({ page }) => {
  const { wholesale, ordersId } = await openBakery(page);
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto(`${wholesale}/projects/${ordersId}/settings/task-types`);
  await page.getByRole("button", { name: "Add type" }).click();
  const dialog = page.getByRole("dialog", { name: "Add a type" });
  await dialog.getByRole("button", { name: /^Purchase/ }).click();
  await shootHelp(page, "projects/add-type", dialog);
});

test("new file", async ({ page }) => {
  const { wholesale } = await openBakery(page);
  await page.goto(`${wholesale}/files`);
  await page.getByRole("button", { name: "New file" }).first().click();
  const dialog = page.getByRole("dialog", { name: "New file" });
  await dialog.getByLabel("Title").fill("Spring price list");
  await dialog.getByRole("button", { name: "Advanced options" }).click();
  await expect(dialog.getByText("Attached", { exact: true })).toBeVisible();
  await page.locator(":focus").blur();
  await shootHelp(page, "files/new-file", dialog);
});

test("new event", async ({ page }) => {
  const { wholesale } = await openBakery(page);
  await page.goto(`${wholesale}/calendars`);
  await page.getByRole("button", { name: "Create Event" }).first().click();
  const dialog = page.getByRole("dialog");
  await dialog.getByPlaceholder("Event title").fill("Harbor Hall gala tasting");
  await page.locator(":focus").blur();
  await shootHelp(page, "tools/new-event", dialog);
});

test("invite", async ({ page }) => {
  const { community } = await openBakery(page);
  await page.goto(community);
  await page.getByRole("button", { name: "Invite members" }).first().click();
  await page.getByRole("button", { name: "Advanced invite" }).click();
  const dialog = page.getByRole("dialog", { name: "Advanced invite" });
  await dialog.getByRole("button", { name: "Next" }).click();
  await dialog.getByRole("combobox").click();
  await page.getByRole("option", { name: "Wholesale" }).click();
  await page.keyboard.press("Escape");
  await shootHelp(page, "communities/invite", dialog);
});

test("people", async ({ page }) => {
  const { community } = await openBakery(page);
  // The menu hangs below the card, so the floating buttons go lower still.
  await page.setViewportSize({ width: 1280, height: 1800 });
  await page.goto(`${community}/settings/users`);
  await page.getByRole("button", { name: "Actions for Priya" }).click();
  await expect(page.getByRole("menuitem", { name: "Set display name" })).toBeVisible();
  await shootHelp(page, "communities/people", card(page, "Community users"));
});

test("custom role", async ({ page }) => {
  const { community } = await openBakery(page);
  await page.goto(`${community}/settings/roles`);
  await page.getByRole("button", { name: "Add role" }).click();
  const dialog = page.getByRole("dialog", { name: "Add a role" });
  await dialog.getByLabel("Name", { exact: true }).fill("Front counter");
  for (const job of ["Invites", "Community contacts", "Community forms"]) {
    await dialog.getByRole("checkbox", { name: job, exact: true }).click();
  }
  await shootHelp(page, "communities/custom-role", dialog);
});

test("brand", async ({ page }) => {
  const { community } = await openBakery(page);
  await page.goto(`${community}/settings/community`);
  await shootHelp(page, "communities/brand", card(page, "Brand"));
});

test("import", async ({ page }) => {
  const { community } = await openBakery(page);
  await page.goto(`${community}/settings/data`);
  await page.getByRole("button", { name: "Import…" }).click();
  const dialog = page.getByRole("dialog", { name: "Import" });
  await expect(dialog.getByRole("button", { name: /Todoist/ })).toBeVisible();
  await shootHelp(page, "importing/choose-app", dialog);
});
