import { expect, test } from "@playwright/test";

import { laterForUpdates } from "../support";
import { send } from "./help/request";
import { shoot } from "./shoot";
import { signInAs } from "./signedIn";

test.beforeEach(async ({ page }) => laterForUpdates(page));

const NAME = "Session 1 Recap: Into the Mists";

test("paragraph-spacing", async ({ page }) => {
  // Its writer, in their own session recap.
  await signInAs(page, "user1@example.com");
  const listed = await send(page, "GET", "/c/1/files?page_size=100");
  const { items } = JSON.parse(listed.text) as {
    items: { id: number; initiative_id: number; name: string }[];
  };
  const file = items.find((item) => item.name === NAME);
  if (!file) throw new Error(`No ${NAME}`);
  await page.goto(`/c/1/i/${file.initiative_id}/files/${file.id}`);

  // A dev server's first connection to a room sometimes never settles; the
  // page is opened again until the document arrives.
  const text = page.locator(".ContentEditable__root");
  let opened = 0;
  await expect(async () => {
    if (opened++ > 0) await page.reload();
    await expect(text).toContainText("Barovia", { timeout: 15_000 });
  }).toPass({ timeout: 90_000 });

  // The first paragraph at 1.5 lines, with a line's space after it, from
  // the Layout menu (at this width the toolbar's button sits under More).
  const paragraph = text.locator("p").first();
  const menu = async (title: string, ...path: string[]) => {
    // A menu that is still closing takes the press on its title as a close.
    await expect(page.getByRole("menu")).toHaveCount(0);
    await expect(async () => {
      await page.getByRole("menuitem", { name: title, exact: true }).click();
      await expect(page.getByRole("menu")).toBeVisible({ timeout: 1_000 });
    }).toPass({ timeout: 10_000 });
    for (const name of path) {
      await page
        .getByRole("menuitemradio", { name, exact: true })
        .or(page.getByRole("menuitem", { name, exact: true }))
        .click();
    }
  };
  const spacing = "Line & paragraph spacing";
  // As it was before this shot or one that stopped partway.
  const clear = async () => {
    await paragraph.click({ clickCount: 3 });
    await menu("Format", "Clear Formatting");
    await expect(paragraph).not.toHaveAttribute("style", /line-height|padding/);
  };
  await clear();
  await paragraph.click({ clickCount: 3 });
  await menu("Layout", spacing, "1.5");
  await menu("Layout", spacing, "Add space after paragraph");
  await expect(paragraph).toHaveAttribute("style", /line-height/);
  await expect(paragraph).toHaveAttribute("style", /padding-bottom/);

  await paragraph.click();
  await menu("Layout", spacing);
  // Resting on an item of its own keeps the submenu open as shoot() moves
  // the pointer aside.
  await page.getByRole("menuitemradio", { name: "1.5" }).hover();
  await expect(page.getByRole("menuitem", { name: "Remove space after paragraph" })).toBeVisible();
  await shoot(
    page,
    "paragraph-spacing",
    text.locator("xpath=ancestor::div[contains(concat(' ', @class, ' '), ' rounded-lg ')][1]")
  );

  await page.getByRole("menuitem", { name: "Custom spacing…" }).click();
  const dialog = page.getByRole("dialog", { name: "Custom spacing" });
  await expect(dialog.getByLabel("Line spacing")).toHaveValue("1.5");
  await shoot(page, "paragraph-spacing-custom", dialog);

  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await clear();
});
