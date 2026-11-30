import { expect, test } from "@playwright/test";

import { laterForUpdates, pastAnnouncements } from "../support";
import { openTableRequest } from "./communityForm";
import { shoot } from "./shoot";

test.beforeEach(async ({ page }) => {
  await laterForUpdates(page);
  await pastAnnouncements(page);
});

// Every response to a form, one column per question.
test("forms responses", async ({ page }) => {
  const responses = await openTableRequest(page, "Responses");
  await expect(responses.getByRole("row", { name: /Thorn Ironforge/ })).toBeVisible();
  await shoot(page, "forms-responses", responses);
});
