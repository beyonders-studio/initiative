import { readFile } from "node:fs/promises";

import { expect, type Page, test } from "@playwright/test";

import { laterForUpdates } from "../support";
import { api } from "./help/request";
import { shoot } from "./shoot";
import { signInAs } from "./signedIn";

test.beforeEach(async ({ page }) => laterForUpdates(page));

/** Upload a file beside this one and convert it, and wait for its last words. */
async function converted(page: Page, file: string, called: string, last: string) {
  await page.setViewportSize({ width: 1280, height: 1000 });
  await signInAs(page, "user1@example.com");
  type Named = { items: { id: number; name: string }[] };
  const initiatives = await api<Named>(page, "GET", "/c/1/initiatives");
  const strahd = initiatives.items.find(({ name }) => name === "Campaign: Curse of Strahd");
  if (!strahd) throw new Error("No Curse of Strahd campaign");

  const id = await page.evaluate(
    async ({ base64, name, file, initiative }) => {
      const form = new FormData();
      form.set("name", name);
      form.set("initiative_id", String(initiative));
      const bytes = Uint8Array.from(atob(base64), (char) => char.charCodeAt(0));
      form.set("file", new File([bytes], file));
      const response = await fetch("/api/v1/c/1/files/upload", { method: "POST", body: form });
      if (!response.ok) throw new Error(await response.text());
      return ((await response.json()) as { id: number }).id;
    },
    {
      base64: (await readFile(new URL(`./${file}`, import.meta.url))).toString("base64"),
      name: `${called} ${Date.now()}`,
      file,
      initiative: strahd.id,
    }
  );
  await page.goto(`/c/1/i/${strahd.id}/files/${id}`);
  await page.getByRole("button", { name: "Edit", exact: true }).click();
  await page.getByRole("button", { name: "Convert", exact: true }).click();

  const body = page.locator(".ContentEditable__root");
  await expect(body).toContainText(last, { timeout: 60_000 });
  // Without the message that says it was converted.
  await page.reload();
  await expect(body).toContainText(last, { timeout: 60_000 });
  const editor = body.locator(
    "xpath=ancestor::div[contains(concat(' ', @class, ' '), ' rounded-lg ')][1]"
  );
  return { body, editor };
}

test("imported look", async ({ page }) => {
  const { body, editor } = await converted(
    page,
    "guide-to-barovia.docx",
    "A guest's guide to Barovia",
    "Stay for breakfast"
  );
  await expect(body.locator("ul").first()).toHaveAttribute("data-picture-bullet", "");
  await shoot(page, "imported-look", editor);
});

test("imported boxes", async ({ page }) => {
  const { body, editor } = await converted(
    page,
    "note-to-guests.docx",
    "A note to guests",
    "Safe travels"
  );
  await expect(body).toContainText("Bring garlic");
  await shoot(page, "imported-boxes", editor);
});
