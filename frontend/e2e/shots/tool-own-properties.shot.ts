import { expect, test } from "@playwright/test";

import { laterForUpdates } from "../support";
import { openBarovia } from "./barovia";
import { shoot } from "./shoot";

test.beforeEach(async ({ page }) => laterForUpdates(page));

// Barovia Arc's own Session night, under its name: a fact about the campaign
// itself, not a column on its tasks.
test("tool own properties", async ({ page }) => {
  await openBarovia(page);
  const main = page.getByRole("main");
  const field = main.getByRole("group", { name: "Session night" });
  // Both themes run this: the second finds it already made.
  if (!(await field.isVisible())) {
    await main.getByRole("button", { name: "Add property" }).first().click();
    const made = page.getByRole("option", { name: "Session night" });
    if (await made.isVisible()) {
      await made.click();
    } else {
      await page.getByText("New property").click();
      await page.getByLabel("Name", { exact: true }).fill("Session night");
      await page.getByRole("button", { name: "Create", exact: true }).click();
    }
    const input = field.getByRole("textbox");
    await input.fill("Fridays at seven");
    await input.blur();
  }
  await expect(field.getByRole("textbox")).toHaveValue("Fridays at seven");
  const header = main
    .locator("div")
    .filter({ has: page.getByRole("heading", { name: "Barovia Arc", level: 1 }) })
    .filter({ has: page.getByRole("group", { name: "Session night" }) })
    .last();
  await shoot(page, "tool-own-properties", header);
});
