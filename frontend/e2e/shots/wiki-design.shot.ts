import { expect, test } from "@playwright/test";

import { laterForUpdates } from "../support";
import { api } from "./help/request";
import { shoot } from "./shoot";
import { signInAs } from "./signedIn";

test.beforeEach(async ({ page }) => laterForUpdates(page));

test("wiki-design", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  await signInAs(page, "user1@example.com");
  type Wiki = { id: number; name: string; initiative_id: number };
  const wikis = await api<{ items: Wiki[] }>(page, "GET", "/c/1/wikis?page_size=50");
  const wiki = wikis.items.find(({ name }) => name === "How this table runs");
  if (!wiki) throw new Error("No How this table runs wiki");
  type Page = { id: number; title: string };
  const pages = await api<{ items: Page[] }>(page, "GET", `/c/1/wikis/${wiki.id}/pages`);
  const start = pages.items.find(({ title }) => title === "Start here");
  if (!start) throw new Error("No Start here page");
  await page.goto(`/c/1/i/${wiki.initiative_id}/wikis/${wiki.id}/pages/${start.id}`);

  const body = page.locator(".ContentEditable__root");
  await expect(body).toContainText("session zero", { timeout: 60_000 });
  const mode = page.getByRole("button", { name: /^Mode: / });
  await expect(mode).toBeVisible();
  if ((await mode.getAttribute("aria-label")) !== "Mode: Editing") {
    await mode.click();
    await page.getByRole("menuitemradio", { name: /^Editing/ }).click();
  }
  await page.getByRole("tab", { name: "Design", exact: true }).click();

  // In a theme of the wiki's own, and back for the next run.
  const theme = page.getByRole("button", { name: "Typewriter", exact: true });
  await theme.click();
  await expect(theme).toHaveAttribute("aria-pressed", "true");
  await shoot(page, "wiki-design");
  await api(page, "PATCH", `/c/1/wikis/${wiki.id}`, { theme: null });
});
