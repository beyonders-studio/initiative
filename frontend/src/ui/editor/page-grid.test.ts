import { describe, expect, it } from "vitest";

import { type Snaps, showMarks, snapBox, snapCorner, snapToGrid } from "@/ui/editor/page-grid";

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

describe("what a dragged box snaps to", () => {
  const box = (left: number, top: number, width = 40, height = 20) => ({
    left,
    top,
    width,
    height,
    right: left + width,
    bottom: top + height,
  });
  const snaps = ({
    grids = [],
    column = { left: -1000, right: 1000 },
    ...page
  }: Partial<Snaps & Snaps["pages"][number]>): Snaps => ({
    grids,
    column,
    pages: [{ top: 0, bottom: 1000, x: [], y: [], others: [], ...page }],
  });

  it("puts its nearest edge or middle on a line within reach, over the grid", () => {
    const lines = snaps({
      grids: [{ left: 0, top: 0, bottom: 1000, step: 50 }],
      x: [{ at: 100, from: 0, to: 500 }],
    });
    // Its right edge meets the line; down, there is only the grid.
    expect(snapBox(lines, box(57, 60))).toEqual({
      left: 60,
      top: 50,
      marks: [{ left: 100, top: 0, width: 0, height: 500 }],
    });
    // Its middle.
    expect(snapBox(lines, box(83, 60)).left).toBe(80);
    // Out of reach, the grid; with Alt, neither.
    expect(snapBox(lines, box(30, 60)).left).toBe(50);
    expect(snapBox(null, box(57, 60))).toEqual({ left: 57, top: 60, marks: [] });
  });

  it("spaces it evenly with the two beside it", () => {
    const row = snaps({ others: [box(200, 0), box(100, 0)] });
    // They are 60 apart: after them, before them and between them.
    expect(snapBox(row, box(303, 5))).toMatchObject({
      left: 300,
      marks: [
        { left: 140, width: 60 },
        { left: 240, width: 60 },
      ],
    });
    expect(snapBox(row, box(-2, 5)).left).toBe(0);
    expect(snapBox(row, box(147, 5)).left).toBe(150);
    // One on another row is not beside them.
    expect(snapBox(row, box(303, 500)).left).toBe(303);
  });

  it("snaps to the page it is over, and never past the text's sides", () => {
    const [first] = snaps({ x: [{ at: 100, from: 0, to: 1000 }] }).pages;
    const two: Snaps = {
      grids: [],
      column: { left: 100, right: 700 },
      pages: [first, { ...first, top: 1020, bottom: 2020, x: [{ at: 300, from: 1020, to: 2020 }] }],
    };
    expect(snapBox(two, box(97, 500)).left).toBe(100);
    expect(snapBox(two, box(97, 1500)).left).toBe(97);
    expect(snapBox(two, box(303, 1500)).left).toBe(300);
    // Its right edge on the line would put the rest of it in the margin.
    expect(snapBox(two, box(63, 500)).left).toBe(63);
  });

  it("resizes a corner to a line only its other side meets", () => {
    const line = snaps({ y: [{ at: 200, from: 0, to: 500 }] });
    expect(snapCorner(line, { left: 150, top: 197 }, true)).toMatchObject({
      top: 200,
      wide: false,
    });
    expect(snapCorner(line, { left: 150, top: 150 }, true)).toMatchObject({
      left: 150,
      wide: true,
    });
    showMarks([]);
  });
});
