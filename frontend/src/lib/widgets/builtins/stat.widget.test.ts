/**
 * The stat against a dashboard's Date range comparison, through the path it
 * takes in production: sandboxed module, validator, scene.
 */
import { describe, expect, it } from "vitest";

import type { MetricNode } from "@/ui/scene/sceneSpec";
import { validateScene } from "@/ui/scene/validateScene";

import type { CellValue, TabularData } from "../dataShapes";
import { builtinWidgetSource } from "../registry";
import { renderInSandbox } from "../runtime/sandbox";

const draw = async (
  data: TabularData,
  config: Record<string, string> = {},
  locale?: string
): Promise<MetricNode> => {
  const result = await renderInSandbox({
    source: builtinWidgetSource("stat") as string,
    data,
    config,
    locale,
    slots: { label: [0], value: [1] },
  });
  expect(result.ok, JSON.stringify(result)).toBe(true);
  if (!result.ok) throw new Error("render failed");
  const validation = validateScene(result.value);
  expect(validation.ok, JSON.stringify(validation)).toBe(true);
  if (!validation.ok) throw new Error("invalid scene");
  return validation.spec.scene as MetricNode;
};

const at = (day: string) => Date.parse(`${day}T00:00:00Z`);

const compared = (
  type: "date" | "text",
  body: CellValue[][],
  before: CellValue[][]
): TabularData => {
  const columns = [
    { name: "label", type },
    { name: "done", type: "number" as const },
  ];
  return {
    source: "rows",
    columns,
    rows: body,
    compare: {
      columns,
      rows: before,
      caption: "Nov 1 – Nov 4, 2026",
      first: Date.UTC(2026, 11, 1),
      compareFirst: Date.UTC(2026, 10, 1),
    },
  };
};

describe("the stat with a comparison", () => {
  it("reports a time series' total against the comparison's, not its own halves", async () => {
    const days = ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"].map(at);
    const scene = await draw(
      compared(
        "date",
        days.map((day, index) => [day, index + 1]),
        [[at("2026-11-01"), 8]]
      ),
      { direction: "down_good" }
    );
    expect(scene).toMatchObject({
      value: 10,
      delta: 0.25,
      deltaGood: "down",
      caption: "vs Nov 1 – Nov 4, 2026",
    });
  });

  it("picks the comparison's number as it picks its own, in the viewer's words", async () => {
    const scene = await draw(
      compared(
        "text",
        [
          ["Ada", 8],
          ["Bo", 4],
        ],
        [
          ["Cy", 10],
          ["Ada", 2],
        ]
      ),
      { pick: "largest" },
      "de"
    );
    expect(scene).toMatchObject({ value: 8, delta: -0.2, caption: "ggü. Nov 1 – Nov 4, 2026" });
  });

  it("claims no change against a comparison at nothing", async () => {
    const scene = await draw(compared("text", [["Ada", 3]], []));
    expect(scene.delta).toBeUndefined();
    expect(scene.caption).toBe("vs Nov 1 – Nov 4, 2026");
  });
});
