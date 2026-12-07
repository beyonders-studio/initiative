import { describe, expect, it } from "vitest";

import { toRows } from "./SeriesNode";

describe("toRows", () => {
  it("sets a moment only the comparison has where it falls, and leaves the gap", () => {
    const rows = toRows({
      kind: "series",
      mark: "line",
      xTime: "day",
      series: [
        {
          name: "Done",
          points: [
            { x: 1, y: 5 },
            { x: 3, y: 7 },
          ],
        },
        {
          name: "Done · Nov",
          comparisonOf: 0,
          points: [
            { x: 1, y: 4 },
            { x: 2, y: 6 },
            { x: 3, y: 9 },
          ],
        },
      ],
    });
    expect(rows).toEqual([
      { x: 1, s0: 5, s1: 4 },
      { x: 2, s1: 6 },
      { x: 3, s0: 7, s1: 9 },
    ]);
  });
});
