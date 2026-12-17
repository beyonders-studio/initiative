import { expect, type Page, test } from "@playwright/test";

import { laterForUpdates } from "../../support";
import { shootHelp } from "../shoot";
import { signInAs } from "../signedIn";
import { type Bakery, ORDER, openBakery, PRIYA } from "./bakery";
import { bottomOf, card, pageDownTo } from "./frame";

// Tall enough for every page here, the floating buttons below the crops.
test.use({ viewport: { width: 1280, height: 1500 } });

test.beforeEach(async ({ page }) => laterForUpdates(page));

async function openOrder(page: Page, bakery: Bakery) {
  await page.goto(`${bakery.wholesale}/projects/${bakery.ordersId}/tasks/${bakery.orderId}`);
  await expect(page.getByRole("heading", { name: ORDER, level: 1 })).toBeVisible();
  await expect(page.getByText("How many of these are sourdough?")).toBeVisible();
}

test("orders project", async ({ page }) => {
  const bakery = await openBakery(page);
  await page.goto(`${bakery.wholesale}/projects/${bakery.ordersId}`);
  // The last of them; the list keeps a hidden copy for narrow screens.
  const last = page
    .getByRole("link", { name: "Order more delivery crates" })
    .filter({ visible: true })
    .first();
  await expect(last).toBeVisible();
  await shootHelp(page, "concepts/orders", await pageDownTo(page, (await bottomOf(last)) + 28));
});

test("task", async ({ page }) => {
  await openOrder(page, await openBakery(page));
  // The last thing in the column of fields.
  const fields = page.getByRole("button", { name: "Add property or metadata" });
  await shootHelp(page, "projects/task", await pageDownTo(page, (await bottomOf(fields)) + 32));
});

test("comments", async ({ page }) => {
  await openOrder(page, await openBakery(page));
  await shootHelp(page, "comments/thread", card(page, "How many of these are sourdough?"));
});

// The link is set up and left unmade.
test("add link", async ({ page }) => {
  await openOrder(page, await openBakery(page));
  await page.getByRole("button", { name: "Add link" }).first().click();
  const dialog = page.getByRole("dialog", { name: "Add a link" });
  await dialog.getByRole("combobox").click();
  await page.keyboard.type("Order more");
  await page.getByRole("option", { name: /Order more delivery crates/ }).click();
  await dialog.getByRole("combobox").last().click();
  await page.getByRole("option", { name: "is blocked by" }).click();
  await shootHelp(page, "projects/add-link", dialog);
});

// The level is picked from and left as it was.
test("let the team edit", async ({ page }) => {
  const bakery = await openBakery(page);
  await page.goto(`${bakery.wholesale}/projects/${bakery.ordersId}/settings/access`);
  await page.getByRole("main").getByRole("combobox").filter({ hasText: "Viewer" }).click();
  const menu = page.getByRole("listbox");
  await expect(menu.getByRole("option", { name: "Editor" })).toBeVisible();
  await shootHelp(
    page,
    "projects/let-the-team-edit",
    await pageDownTo(page, (await bottomOf(menu)) + 16)
  );
});

// What Priya has in front of her, who can open the project and not change it.
test("ask to edit", async ({ page }) => {
  const bakery = await openBakery(page);
  await signInAs(page, PRIYA);
  await page.goto(`${bakery.wholesale}/projects/${bakery.ordersId}`);
  await expect(page.getByRole("button", { name: "Ask to edit" })).toBeVisible();
  const header = page.locator("header").filter({ has: page.getByRole("heading", { level: 1 }) });
  await shootHelp(
    page,
    "getting-started/ask-to-edit",
    await pageDownTo(page, (await bottomOf(header)) + 16)
  );
});

test("notifications", async ({ page }) => {
  await openBakery(page);
  await signInAs(page, PRIYA);
  await page
    .getByRole("button", { name: /^Notifications/ })
    .first()
    .click();
  const list = page.getByRole("dialog").filter({ hasText: "See all" });
  await expect(list.getByText(/Bake 24 extra loaves/).first()).toBeVisible();
  await shootHelp(page, "notifications/bell", list);
});

test("contact", async ({ page }) => {
  const bakery = await openBakery(page);
  await page.goto(`${bakery.wholesale}/contacts/${bakery.contactId}`);
  await expect(page.getByText("Corner Café delivery").first()).toBeVisible();
  const taller = card(page, "Where things stand");
  await shootHelp(page, "contacts/contact", await pageDownTo(page, (await bottomOf(taller)) + 24));
});

// Filled in and left unmade.
test("new contact", async ({ page }) => {
  const bakery = await openBakery(page);
  await page.goto(`${bakery.wholesale}/contacts`);
  await page.getByRole("button", { name: "New contact" }).first().click();
  const dialog = page.getByRole("dialog", { name: "New contact" });
  await dialog.getByLabel("Name", { exact: true }).fill("Riverside Deli");
  await dialog.getByRole("radio", { name: "Organization" }).click();
  await dialog.getByRole("button", { name: "Add phone" }).click();
  await dialog.getByPlaceholder("Label").first().fill("Back door");
  await dialog.getByPlaceholder("+1 555 0100").fill("(555) 010-2286");
  await dialog.getByRole("button", { name: "Add email" }).click();
  await dialog.getByPlaceholder("name@example.com").fill("kitchen@riversidedeli.example");
  await page.locator(":focus").blur();
  await shootHelp(page, "contacts/new-contact", dialog);
});

test("event", async ({ page }) => {
  const bakery = await openBakery(page);
  await page.goto(bakery.eventUrl);
  const main = page.getByRole("main");
  const bottom = (await bottomOf(main.getByText("Anyone who can see it may RSVP"))) + 56;
  await main.getByRole("combobox").filter({ hasText: "Pending" }).click();
  await expect(page.getByRole("option", { name: "Tentative" })).toBeVisible();
  await shootHelp(page, "tools/event-rsvp", await pageDownTo(page, bottom));
});

test("form questions", async ({ page }) => {
  const bakery = await openBakery(page);
  await page.goto(`${bakery.wholesale}/forms/${bakery.formId}`);
  await page.getByRole("tab", { name: "Edit" }).click();
  const panel = page.getByRole("tabpanel", { name: "Edit" });
  await expect(panel.getByRole("textbox", { name: "Option label" }).first()).toHaveValue(
    "Serves 8"
  );
  // The first two questions: enough to show one, and one with options.
  const second = panel.getByRole("button", { name: "Add option" }).first();
  await shootHelp(page, "forms/questions", await pageDownTo(page, (await bottomOf(second)) + 12));
});

// Partway through, and never submitted.
test("form fill in", async ({ page }) => {
  const bakery = await openBakery(page);
  await signInAs(page, PRIYA);
  await page.goto(`${bakery.wholesale}/forms/${bakery.formId}`);
  const form = card(page, "Who is it for?");
  await form.getByRole("textbox", { name: "Who is it for?" }).fill("Corner Café");
  await form.getByRole("group", { name: "What size?" }).getByRole("button").click();
  await page.getByRole("option", { name: "Serves 16" }).click();
  await shootHelp(page, "forms/fill-in", form);
});

test("form responses", async ({ page }) => {
  const bakery = await openBakery(page);
  // Wide enough for every question to have its column.
  await page.setViewportSize({ width: 1600, height: 900 });
  await page.goto(`${bakery.wholesale}/forms/${bakery.formId}`);
  await page.getByRole("tab", { name: "Responses" }).click();
  const panel = page.getByRole("tabpanel", { name: "Responses" });
  await expect(panel.getByText("Sorry about Kevin")).toBeVisible();
  await shootHelp(page, "forms/responses", panel);
});

// Opened on the list's own layout, and closed unsaved.
test("layout editor", async ({ page }) => {
  const bakery = await openBakery(page);
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto(`${bakery.wholesale}/projects/${bakery.ordersId}/layouts`);
  await expect(page.getByRole("link", { name: ORDER })).toBeVisible();
  await shootHelp(page, "layouts/editor");
});

test("initiative", async ({ page }) => {
  const bakery = await openBakery(page);
  await page.setViewportSize({ width: 1280, height: 720 });
  await page.goto(`${bakery.wholesale}/projects`);
  await expect(page.getByRole("main").getByText("Orders", { exact: true }).first()).toBeVisible();
  await shootHelp(page, "concepts/initiative");
});
