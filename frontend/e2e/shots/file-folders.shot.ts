import { expect, type Page, test } from "@playwright/test";

import { laterForUpdates } from "../support";
import { api } from "./help/request";
import { openCampaign } from "./help/strahd";
import { shoot } from "./shoot";

test.beforeEach(async ({ page }) => laterForUpdates(page));

interface Row {
  id: number;
  name: string;
  parent_id?: number | null;
}

/** The campaign's folders, each with the one it is in and how many of its
 *  files, taken in the order they are listed, go in it. */
const FOLDERS: [name: string, inside: string | null, files: number][] = [
  ["Handouts", null, 2],
  ["Maps", null, 1],
  ["Castle Ravenloft", "Maps", 2],
  ["Session notes", null, 3],
];

/** Make the folders and fill them, once. */
async function fillFolders(page: Page, initiativeId: number) {
  const scope = `initiative_id=${initiativeId}`;
  const list = async (path: string) =>
    (await api<{ items: Row[] }>(page, "GET", `/c/1/${path}`)).items;
  const made = new Map((await list(`folders?${scope}`)).map(({ name, id }) => [name, id]));
  if (made.size > 0) return;
  const files = await list(`files?${scope}&page_size=20`);
  for (const [name, inside, count] of FOLDERS) {
    const { id } = await api<Row>(page, "POST", "/c/1/folders", {
      initiative_id: initiativeId,
      tool: "file",
      name,
      parent_id: inside ? made.get(inside) : null,
    });
    made.set(name, id);
    const item_ids = files.splice(0, count).map((file) => file.id);
    if (item_ids.length > 0) {
      await api(page, "PUT", "/c/1/folders/items", { tool: "file", item_ids, folder_id: id });
    }
  }
}

test("file folders", async ({ page }) => {
  await openCampaign(page, "Files");
  await fillFolders(page, Number(/\/i\/(\d+)/.exec(page.url())?.[1]));
  await page.reload();
  const main = page.getByRole("main");
  const maps = main.getByRole("button", { name: /^Maps/ });
  await maps.click();
  await main.getByRole("button", { name: "Show what's in Maps" }).click();
  await expect(main.getByRole("button", { name: /^Castle Ravenloft/ })).toBeVisible();
  await expect(maps).toHaveAttribute("aria-current", "true");
  await shoot(page, "file-folders");
});
