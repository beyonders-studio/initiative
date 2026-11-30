import { expect, test } from "@playwright/test";

import { laterForUpdates, pastAnnouncements } from "../support";
import { openTableRequest } from "./communityForm";
import { shoot } from "./shoot";
import { signInAs } from "./signedIn";

test.beforeEach(async ({ page }) => {
  await laterForUpdates(page);
  await pastAnnouncements(page);
});

// A member filling the community's request form in, partway through, as they
// see the page.
test("forms fill in", async ({ page }) => {
  await signInAs(page, "user1@example.com");
  const form = await openTableRequest(page);
  await form.getByRole("group", { name: "Which night?" }).getByRole("button").click();
  await page.getByRole("option", { name: "Open game night" }).click();
  await form.getByRole("textbox", { name: "What are you running?" }).fill("Tomb of Annihilation");
  await form.getByRole("spinbutton", { name: "How many players?" }).fill("4");
  await expect(form.getByRole("button", { name: "Submit" })).toBeEnabled();
  await shoot(page, "forms-fill-in");
});
