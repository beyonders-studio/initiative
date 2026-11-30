import { expect, type Page } from "@playwright/test";

/** The seed's community form, Table request (scripts/seed/plugins.py), opened
 *  from the Community forms plug-in in Primary Community. Its writers
 *  (admin1) open it on `tab`; a member's page is the fill-in alone. */
export async function openTableRequest(page: Page, tab?: string) {
  await page.goto("/");
  await page.getByRole("button", { name: "Switch to Primary Community" }).click();
  await page.getByRole("link", { name: "Community forms", exact: true }).first().click();
  await page.getByRole("link", { name: "Table request" }).first().click();
  await expect(page.getByRole("heading", { name: "Table request", level: 1 })).toBeVisible({
    timeout: 30_000,
  });
  if (tab === undefined) return page.getByRole("main");
  await page.getByRole("tab", { name: tab }).click();
  const panel = page.getByRole("tabpanel", { name: tab });
  await expect(panel).toBeVisible();
  return panel;
}
