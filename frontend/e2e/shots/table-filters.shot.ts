import { expect, test } from "@playwright/test";

import { laterForUpdates } from "../support";
import { api } from "./help/request";
import { shoot, shootHelp } from "./shoot";
import { signInAs } from "./signedIn";

test.beforeEach(async ({ page }) => laterForUpdates(page));

const LOOT = [
  ["Item", "Found in", "Gold"],
  ["Silver dagger", "Vallaki", 50],
  ["Holy symbol", "Krezk", 120],
  ["Tome of Strahd", "Tser Pool", 900],
  ["Sunblade", "Vallaki", 1200],
  ["Potion of healing", "Vallaki", 450],
  ["Amulet", "Krezk", 300],
  ["Total", "", "=SUBTOTAL(109,Loot[Gold])"],
];

test("table filters", async ({ page }) => {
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
    columns: { "0": { width: 170 }, "1": { width: 150 }, "2": { width: 150 } },
    tables: {
      loot: {
        cell: "0:0",
        rows: LOOT.length,
        cols: 3,
        name: "Loot",
        style: "header-primary",
        headerRow: true,
        totalRow: true,
        rowStripes: true,
        filterButtons: true,
      },
    },
    filterPanels: { town: { cell: "0:4", rows: 6, cols: 2, table: "loot", column: 1 } },
    dataBars: { gold: { cell: "1:2", rows: 6, cols: 1, color: "theme:accent" } },
  };
  const file = await api<{ id: number }>(page, "POST", "/c/1/files", {
    name: `Loot by town ${Date.now()}`,
    initiative_id: strahd.id,
    file_type: "sheet",
    content: { schema_version: 3, kind: "spreadsheet", sheets: [sheet] },
  });
  await page.goto(`/c/1/i/${strahd.id}/files/${file.id}`);

  const grid = page.getByRole("grid");
  await grid.getByText("Sunblade").click({ timeout: 30_000 });
  await page.getByRole("tab", { name: "Table design" }).click();
  const towns = page.getByRole("region", { name: "Found in" });
  await towns.getByRole("button", { name: "Vallaki" }).click();
  await expect(grid.getByText("1700")).toBeVisible();
  const editor = grid.locator(
    "xpath=ancestor::div[contains(concat(' ', @class, ' '), ' rounded-lg ')][1]"
  );
  await shoot(page, "table-filters", editor);
  await shootHelp(page, "files/table-filters", editor);
});
