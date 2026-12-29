import { describe, expect, it } from "vitest";

import { buildFolder } from "@/__tests__/factories";

import { folderPath, foldersInOrder, folderTotals, folderTree } from "./folders";

describe("the folders of Files", () => {
  const plans = buildFolder({ name: "Plans" });
  const year = buildFolder({ name: "2026", parent_id: plans.id });
  const month = buildFolder({ name: "May", parent_id: year.id });
  const art = buildFolder({ name: "Art" });
  const folders = [year, art, month, plans];

  it("reads as a tree, with what is under a folder counted in it", () => {
    const tree = folderTree(folders);
    expect(foldersInOrder(tree).map(({ folder, depth }) => [folder.name, depth])).toEqual([
      ["Art", 0],
      ["Plans", 0],
      ["2026", 1],
      ["May", 2],
    ]);
    const totals = folderTotals(tree, { [plans.id]: 1, [month.id]: 3 });
    expect([plans, year, month, art].map((folder) => totals.get(folder.id))).toEqual([4, 3, 3, 0]);
  });

  it("names the way down to one, and nothing for one that is not there", () => {
    expect(folderPath(folders, month.id).map((folder) => folder.name)).toEqual([
      "Plans",
      "2026",
      "May",
    ]);
    expect(folderPath(folders, 999)).toEqual([]);
  });
});
