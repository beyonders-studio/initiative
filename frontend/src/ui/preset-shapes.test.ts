import { describe, expect, it } from "vitest";

import { drawPreset } from "@/ui/preset-shapes";

describe("drawPreset", () => {
  it("draws a shape at its size, its text where the standard puts it", () => {
    expect(drawPreset("rect", 100, 50).paths).toEqual([
      { d: "M0 0L100 0L100 50L0 50Z", fill: "norm", stroke: true },
    ]);
    expect(drawPreset("upArrow", 100, 100).text).toEqual({
      left: 25,
      top: 25,
      right: 75,
      bottom: 100,
    });
  });

  it("scales a path written in its own units to the size", () => {
    expect(drawPreset("flowChartCollate", 100, 50).paths[0].d).toBe(
      "M0 0L100 0L50 25L100 50L0 50L50 25Z"
    );
  });

  it("puts a pie's text inside it, not across it", () => {
    const { left, top, right, bottom } = drawPreset("pie", 200, 100).text;
    expect([left, top, right, bottom].map(Math.round)).toEqual([29, 15, 171, 85]);
  });
});
