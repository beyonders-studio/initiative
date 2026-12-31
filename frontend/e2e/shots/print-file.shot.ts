import { expect, type Page, test } from "@playwright/test";

import { laterForUpdates } from "../support";
import { api } from "./help/request";
import { shoot } from "./shoot";
import { signInAs } from "./signedIn";

// Print, where each kind of file has it: beside Download on an uploaded one,
// under File in a document and above a whiteboard. All three are in Campaign:
// Lost Mine of Phandelver, as the owner who runs it (scripts/dev-owner.sh).

test.beforeEach(async ({ page }) => laterForUpdates(page));

type Items<T> = { items: T[] };
type FileRow = { id: number; name: string; file_type: string; initiative_id: number };

/** Open the campaign's first file that `matches`. */
async function openFile(page: Page, what: string, matches: (file: FileRow) => boolean) {
  await signInAs(page, process.env.FIRST_OWNER_EMAIL ?? "admin@example.com");
  const initiatives = await api<Items<{ id: number; name: string }>>(
    page,
    "GET",
    "/c/1/initiatives"
  );
  const campaign = initiatives.items.find(
    ({ name }) => name === "Campaign: Lost Mine of Phandelver"
  );
  if (!campaign) throw new Error("No Lost Mine of Phandelver campaign");
  const { items } = await api<Items<FileRow>>(page, "GET", "/c/1/files?page_size=100");
  const file = items.find((row) => row.initiative_id === campaign.id && matches(row));
  if (!file) throw new Error(`Lost Mine of Phandelver has no ${what}: add one first`);
  await page.goto(`/c/1/i/${campaign.id}/files/${file.id}`);
}

test("print an uploaded file", async ({ page }) => {
  await page.setViewportSize({ width: 1100, height: 760 });
  await openFile(page, "map", ({ name }) => name === "Gundren's map");
  const print = page.getByRole("button", { name: "Print", exact: true });
  await expect(print).toBeVisible({ timeout: 30_000 });
  await shoot(page, "print-file");
});

test("print a document", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  await openFile(page, "document", ({ file_type }) => file_type === "lexical");
  const body = page.locator(".ContentEditable__root");
  // A dev server's first connection to a room sometimes never settles; the
  // page is opened again until the document arrives.
  let opened = 0;
  await expect(async () => {
    if (opened++ > 0) await page.reload();
    await expect(body).toContainText("Key NPCs", { timeout: 15_000 });
  }).toPass({ timeout: 45_000 });
  await page.getByRole("menuitem", { name: "File", exact: true }).click();
  await expect(page.getByRole("menuitem", { name: "Print", exact: true })).toBeVisible();
  await shoot(
    page,
    "print-document",
    body.locator("xpath=ancestor::div[contains(concat(' ', @class, ' '), ' rounded-lg ')][1]")
  );
});

test("print a whiteboard", async ({ page }) => {
  await openFile(page, "whiteboard", ({ file_type }) => file_type === "excalidraw");
  const print = page.getByRole("button", { name: "Print", exact: true });
  await expect(print).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText("Drawing canvas")).toBeAttached();
  await shoot(page, "print-whiteboard");
});
