import { expect, test } from "@playwright/test";

import { laterForUpdates, pastAnnouncements } from "../support";
import { openTableRequest } from "./communityForm";
import { shoot } from "./shoot";

test.beforeEach(async ({ page }) => {
  await laterForUpdates(page);
  await pastAnnouncements(page);
});

// A form's builder: each question a field of any type, required or not.
test("forms builder", async ({ page }) => {
  // Tall enough that the whole builder is on screen, as the page scrolls
  // inside itself.
  await page.setViewportSize({ width: 1280, height: 2000 });
  const builder = await openTableRequest(page, "Edit");
  await expect(builder.getByRole("textbox", { name: "Option label" }).first()).toHaveValue(
    "Open game night"
  );
  await shoot(page, "forms-builder", builder);
});
