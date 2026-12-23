import { expect, test } from "@playwright/test";

import { shootHelp } from "../shoot";
import { signOut } from "../signedIn";
import { card } from "./frame";

test.use({ viewport: { width: 900, height: 1000 } });

test.beforeEach(async ({ page }) => signOut(page));

test("sign in", async ({ page }) => {
  await expect(page.getByRole("button", { name: "Sign in with a passkey" })).toBeVisible();
  await shootHelp(page, "getting-started/sign-in", card(page, "Welcome to Initiative"));
});

test("what brings you here", async ({ page }) => {
  await page.goto("/register");
  await expect(page.getByText("What brings you here?")).toBeVisible();
  await page.getByText("For a group").first().click();
  await shootHelp(page, "getting-started/what-brings-you", card(page, "What brings you here?"));
});
