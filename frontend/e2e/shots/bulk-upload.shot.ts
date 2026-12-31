import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";

import { expect, type Page, test } from "@playwright/test";

import { laterForUpdates } from "../support";
import { api } from "./help/request";
import { openCampaign } from "./help/strahd";
import { shoot } from "./shoot";

test.beforeEach(async ({ page }) => laterForUpdates(page));

/** A folder of handouts as it sits on the Dungeon Master's computer. */
function handouts() {
  const root = path.join(mkdtempSync(path.join(tmpdir(), "shots-")), "Vallaki handouts");
  for (const file of [
    "Festival of the Blazing Sun.pdf",
    "Blue Water Inn.png",
    "Letter from Ireena.pdf",
    "Maps/Vallaki.png",
    "Maps/Lake Zarovich.png",
  ]) {
    const at = path.join(root, file);
    mkdirSync(path.dirname(at), { recursive: true });
    writeFileSync(at, "x");
  }
  return root;
}

/** The campaign's Vallaki folder, made once: the handouts go in it. */
async function vallaki(page: Page, initiativeId: number) {
  const listed = await api<{ items: { id: number; name: string }[] }>(
    page,
    "GET",
    `/c/1/folders?initiative_id=${initiativeId}&tool=file`
  );
  const there = listed.items.find(({ name }) => name === "Vallaki");
  if (there) return there.id;
  const made = await api<{ id: number }>(page, "POST", "/c/1/folders", {
    initiative_id: initiativeId,
    tool: "file",
    name: "Vallaki",
  });
  return made.id;
}

test("bulk upload", async ({ page }) => {
  await openCampaign(page, "Files");
  const at = new URL(page.url());
  const folder = await vallaki(page, Number(/\/i\/(\d+)/.exec(at.pathname)?.[1]));
  at.searchParams.set("folder", String(folder));
  await page.goto(at.toString());
  await page.getByRole("main").getByRole("button", { name: "New file" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("tab", { name: "Upload file" }).click();
  const chooser = page.waitForEvent("filechooser");
  await dialog.getByRole("button", { name: "Choose a folder" }).click();
  await (await chooser).setFiles(handouts());
  await expect(dialog.getByText("5 files", { exact: true })).toBeVisible();

  await dialog.getByRole("button", { name: "Advanced options" }).click();
  await dialog.getByRole("combobox", { name: "Thing" }).click();
  await page.keyboard.type("Barovia Arc");
  await page
    .getByRole("option", { name: /^Barovia Arc/ })
    .first()
    .click();
  await expect(dialog.getByRole("link", { name: "Barovia Arc" })).toBeVisible();
  await dialog.getByRole("heading", { name: "New file" }).click();
  await expect(page.getByRole("listbox", { name: "Suggestions" })).toBeHidden();
  await shoot(page, "bulk-upload", dialog);
});
