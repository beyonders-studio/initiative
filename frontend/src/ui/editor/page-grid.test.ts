import { describe, expect, it } from "vitest";

import { snapToGrid } from "@/ui/editor/page-grid";

describe("a page grid", () => {
  it("has a point snap to where the nearest lines cross, counted from its own page", () => {
    const grids = [
      { left: 10, top: 100, bottom: 200, step: 20 },
      { left: 10, top: 305, bottom: 405, step: 20 },
    ];
    expect(snapToGrid(grids, 39, 131)).toEqual({ x: 30, y: 140 });
    // Between the pages, to the nearer one's.
    expect(snapToGrid(grids, 41, 298)).toEqual({ x: 50, y: 305 });
    expect(snapToGrid([], 39, 131)).toEqual({ x: 39, y: 131 });
  });
});
