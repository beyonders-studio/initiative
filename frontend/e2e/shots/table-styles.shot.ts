import { expect, test } from "@playwright/test";

import { laterForUpdates } from "../support";
import { api } from "./help/request";
import { shoot } from "./shoot";
import { signInAs } from "./signedIn";

test.beforeEach(async ({ page }) => laterForUpdates(page));

const LOOT = [
  ["Item", "Found in", "Gold"],
  ["Silver dagger", "Vallaki", 50],
  ["Holy symbol", "Krezk", 120],
  ["Tome of Strahd", "Tser Pool", 900],
  ["Sunblade", "Amber Temple", 1200],
  ["Total", "", 2270],
];

test("table styles", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 860 });
  await signInAs(page, "user1@example.com");
  type Named = { items: { id: number; name: string }[] };
  const initiatives = await api<Named>(page, "GET", "/c/1/initiatives");
  const strahd = initiatives.items.find(({ name }) => name === "Campaign: Curse of Strahd");
  if (!strahd) throw new Error("No Curse of Strahd campaign");
  const sheet = {
    id: "s1",
    name: "Loot",
    dimensions: { rows: 30, cols: 10 },
    cells: Object.fromEntries(
      LOOT.flatMap((row, r) => row.map((value, c) => [`${r}:${c}`, value]))
    ),
    columns: { "0": { width: 150 }, "1": { width: 150 } },
  };
  const file = await api<{ id: number }>(page, "POST", "/c/1/files", {
    name: `Loot so far ${Date.now()}`,
    initiative_id: strahd.id,
    file_type: "sheet",
    content: { schema_version: 3, kind: "spreadsheet", sheets: [sheet] },
  });
  await page.goto(`/c/1/i/${strahd.id}/files/${file.id}`);

  const grid = page.getByRole("grid");
  await grid.getByText("Sunblade").click({ timeout: 30_000 });
  await page.getByRole("tab", { name: "Insert" }).click();
  await page.getByRole("button", { name: "Table", exact: true }).click();
  await page.getByRole("button", { name: "Header, Accent 1" }).click();
  await page.getByRole("tab", { name: "Table design" }).click();
  await page.getByRole("button", { name: "Total row" }).click();
  await expect(grid.getByText("2270")).toBeVisible();
  const editor = grid.locator(
    "xpath=ancestor::div[contains(concat(' ', @class, ' '), ' rounded-lg ')][1]"
  );
  await shoot(page, "table-styles", editor);
});
