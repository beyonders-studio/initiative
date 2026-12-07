/**
 * The chart through the whole path it takes in production: sandboxed module,
 * validator, scene.
 *
 * What is worth pinning here is the arrangement — the order categories end up
 * in, and what happens to the ones past the cap. Those are decisions the widget
 * makes over its data, invisible in a rendering, and the multi-series case is
 * where getting them wrong produces a chart that is quietly wrong rather than
 * obviously broken.
 */
import { describe, expect, it } from "vitest";

import type { SeriesNode } from "@/ui/scene/sceneSpec";
import { validateScene } from "@/ui/scene/validateScene";

import type { CellValue, TabularData } from "../dataShapes";
import { builtinWidgetSource } from "../registry";
import { renderInSandbox } from "../runtime/sandbox";

const draw = async (
  data: TabularData,
  config: Record<string, string> = {},
  locale?: string,
  slots: Record<string, number[]> = { label: [0], value: [1] }
): Promise<SeriesNode> => {
  const result = await renderInSandbox({
    source: builtinWidgetSource("chart") as string,
    data,
    config,
    locale,
    slots,
  });
  expect(result.ok, JSON.stringify(result)).toBe(true);
  if (!result.ok) throw new Error("render failed");

  const validation = validateScene(result.value);
  expect(validation.ok, JSON.stringify(validation)).toBe(true);
  if (!validation.ok) throw new Error("invalid scene");
  return validation.spec.scene as SeriesNode;
};

const rows = (columns: string[], types: string[], body: CellValue[][]): TabularData => ({
  source: "rows",
  columns: columns.map((name, index) => ({ name, type: types[index] as never })),
  rows: body,
});

/** Six categories, so a limit of 5 leaves exactly one in the tail. */
const projects: TabularData = rows(
  ["project", "done", "remaining"],
  ["text", "number", "number"],
  [
    ["Apollo", 8, 2],
    ["Boreas", 6, 3],
    ["Cronos", 5, 3],
    ["Delos", 4, 3],
    ["Eos", 3, 3],
    ["Fates", 1, 4],
  ]
);

const counts = (buckets: [string, number][]): TabularData =>
  rows(
    ["stage", "tasks"],
    ["text", "number"],
    buckets.map(([bucket, count]) => [bucket, count])
  );

describe("ordering", () => {
  it("keeps the source's own order by default", async () => {
    const scene = await draw(
      counts([
        ["c", 1],
        ["a", 9],
        ["b", 5],
      ])
    );
    expect(scene.series[0].points.map((point) => point.x)).toEqual(["c", "a", "b"]);
  });

  it("sorts by value when asked", async () => {
    const scene = await draw(
      counts([
        ["c", 1],
        ["a", 9],
        ["b", 5],
      ]),
      { sort: "value_desc" }
    );
    expect(scene.series[0].points.map((point) => point.x)).toEqual(["a", "b", "c"]);
  });

  it("puts the largest slice first for a pie whatever the order says", async () => {
    const scene = await draw(
      counts([
        ["c", 1],
        ["a", 9],
      ]),
      { mark: "pie", sort: "source" }
    );
    expect(scene.series[0].points.map((point) => point.x)).toEqual(["a", "c"]);
  });
});

describe("the category cap", () => {
  it("draws every category when under the cap", async () => {
    const scene = await draw(projects, { limit: "12" }, undefined, { label: [0], value: [1, 2] });
    expect(scene.series[0].points).toHaveLength(6);
    expect(scene.series[0].points.some((point) => point.x === "Other")).toBe(false);
  });

  it("folds the tail into one category rather than drawing more colours", async () => {
    const scene = await draw(projects, { limit: "5" }, undefined, { label: [0], value: [1, 2] });
    expect(scene.series[0].points).toHaveLength(6);
    expect(scene.series[0].points.at(-1)?.x).toBe("Other");
  });

  it("gives every series its own share of the folded tail", async () => {
    // The failure this pins: folding one series and rebuilding the other from
    // raw rows leaves "Other" with a value on one side and nothing on the
    // other, so the bar under-reports and the two series stop summing to the
    // real total.
    const scene = await draw(projects, { limit: "5" }, undefined, { label: [0], value: [1, 2] });
    const [done, remaining] = scene.series;

    const other = (series: (typeof scene.series)[number]) =>
      series.points.find((point) => point.x === "Other");

    expect(other(done)?.y).toBe(1);
    expect(other(remaining)?.y).toBe(4);
  });

  it("keeps both series on one shared category order", async () => {
    const scene = await draw(projects, { limit: "5", sort: "value_asc" }, undefined, {
      label: [0],
      value: [1, 2],
    });
    const [done, remaining] = scene.series;
    expect(done.points.map((point) => point.x)).toEqual(remaining.points.map((point) => point.x));
  });

  it("totals every series when deciding which categories survive", async () => {
    // Fates is last on "Done" alone but not on the total, and the cut is made
    // on the total — otherwise the two series would disagree about who stayed.
    const scene = await draw(projects, { limit: "5" }, undefined, { label: [0], value: [1, 2] });
    const kept = scene.series[0].points.map((point) => point.x);
    expect(kept).toContain("Apollo");
    expect(kept).not.toContain("Fates");
  });
});

describe("a category that shares the fold's name", () => {
  /** The biggest project by far, and called exactly what the fold is called. */
  const withOther: TabularData = {
    source: "rows",
    columns: [
      { name: "project", type: "text" },
      { name: "done", type: "number" },
      { name: "remaining", type: "number" },
    ],
    rows: [
      ["Other", 90, 10],
      ["Boreas", 6, 3],
      ["Cronos", 5, 3],
      ["Delos", 4, 3],
      ["Eos", 3, 3],
      ["Fates", 1, 4],
    ],
  };

  it("draws one bar for it, not two", async () => {
    // Two points sharing an x do not draw as two bars: the renderer merges on
    // x, so one silently replaces the other and its value leaves the chart.
    const scene = await draw(withOther, { limit: "5" }, undefined, { label: [0], value: [1, 2] });
    const others = scene.series[0].points.filter((point) => point.x === "Other");
    expect(others).toHaveLength(1);
  });

  it("still counts everything it folded", async () => {
    const scene = await draw(withOther, { limit: "5" }, undefined, { label: [0], value: [1, 2] });
    const [done, remaining] = scene.series;
    const other = (series: (typeof scene.series)[number]) =>
      series.points.find((point) => point.x === "Other");

    // The real "Other" project (90 done, 10 outstanding) plus Fates (1, 4).
    expect(other(done)?.y).toBe(91);
    expect(other(remaining)?.y).toBe(14);
  });

  it("keeps the chart's totals equal to the source's", async () => {
    const scene = await draw(withOther, { limit: "5" }, undefined, { label: [0], value: [1, 2] });
    const sum = (index: number) =>
      scene.series[index].points.reduce((total, point) => total + point.y, 0);
    expect(sum(0)).toBe(90 + 6 + 5 + 4 + 3 + 1);
    expect(sum(1)).toBe(10 + 3 + 3 + 3 + 3 + 4);
  });

  it("leaves it alone when nothing is being folded", async () => {
    const scene = await draw(withOther, { limit: "all" }, undefined, { label: [0], value: [1, 2] });
    expect(scene.series[0].points.map((point) => point.x)).toContain("Other");
    expect(scene.series[0].points.filter((point) => point.x === "Other")).toHaveLength(1);
    expect(scene.series[0].points.find((point) => point.x === "Other")?.y).toBe(90);
  });
});

describe("emphasis", () => {
  it("names no series when the scene asks for none", async () => {
    const scene = await draw(projects, { emphasis: "none" }, undefined, {
      label: [0],
      value: [1, 2],
    });
    expect(scene.emphasis).toBeUndefined();
  });

  it("names the largest series so the renderer can gray the rest", async () => {
    const scene = await draw(projects, { emphasis: "largest" }, undefined, {
      label: [0],
      value: [1, 2],
    });
    expect(scene.emphasis).toBe(0);
  });
});

describe("the widget's own words", () => {
  it("names a series after the column that holds it", async () => {
    // A statement names its own columns, so the series legend is the author's
    // words rather than this module's.
    const scene = await draw(projects, {}, undefined, { label: [0], value: [1, 2] });
    expect(scene.series.map((series) => series.name)).toEqual(["done", "remaining"]);
  });

  it("speaks the language the host hands it where the words are its own", async () => {
    const scene = await draw(projects, { limit: "5" }, "de", { label: [0], value: [1] });
    const folded = scene.series[0].points.at(-1);
    expect(folded?.x).toBe("Sonstige");
  });

  it("falls back to the base language for a regional tag", async () => {
    const scene = await draw(projects, { limit: "5" }, "fr-CA", { label: [0], value: [1] });
    expect(scene.series[0].points.at(-1)?.x).toBe("Autres");
  });

  it("falls back to English for a language it does not speak", async () => {
    const scene = await draw(projects, { limit: "5" }, "ja", { label: [0], value: [1] });
    expect(scene.series[0].points.at(-1)?.x).toBe("Other");
  });
});

describe("a chart over dates", () => {
  const at = (iso: string) => Date.parse(`${iso}T00:00:00Z`);
  const byDate = (dates: string[], grain?: string) => ({
    source: "rows" as const,
    columns: [
      { name: "due_date", type: "date" as const, ...(grain ? { grain } : {}) },
      { name: "count", type: "number" as const },
    ],
    rows: dates.map((date, index) => [at(date), index + 1]),
  });

  it.each([
    ["day", ["2026-09-01", "2026-09-02", "2026-09-04"]],
    ["week", ["2026-09-07", "2026-09-14", "2026-09-28"]],
    ["month", ["2026-01-01", "2026-02-01", "2026-05-01"]],
    ["quarter", ["2026-01-01", "2026-04-01", "2026-10-01"]],
    ["year", ["2024-01-01", "2025-01-01", "2026-01-01"]],
  ])("keeps the moments and labels them by the %s the query rounded to", async (grain, dates) => {
    const scene = await draw(byDate(dates, grain) as TabularData);
    expect(scene.xTime).toBe(grain);
    expect(scene.series[0].points.map((point) => point.x)).toEqual(dates.map(at));
  });

  it("does not guess the grain from sparse dates", async () => {
    // Monthly data that happens to land only on quarter starts is still monthly.
    const scene = await draw(byDate(["2026-01-01", "2026-04-01"], "month") as TabularData);
    expect(scene.xTime).toBe("month");
  });

  it("draws a plain date by day", async () => {
    const scene = await draw(byDate(["2026-01-01", "2027-01-01"]) as TabularData);
    expect(scene.xTime).toBe("day");
  });

  it("leaves a text label alone", async () => {
    const scene = await draw(rows(["priority", "count"], ["text", "number"], [["high", 2]]));
    expect(scene.xTime).toBeUndefined();
  });
});

describe("a split", () => {
  const split = { label: [0], value: [2], series: [1] };

  it("draws one series per value of the third column, in the rows' order", async () => {
    const scene = await draw(
      rows(
        ["sprint", "status", "points"],
        ["text", "text", "number"],
        [
          ["S1", "Doing", 2],
          ["S2", "Done", 5],
          ["S3", "Doing", 3],
          ["S3", null, 1],
        ]
      ),
      {},
      undefined,
      split
    );
    expect(scene.series.map((series) => series.name)).toEqual(["Doing", "Done", "None"]);
    // S2 is only Done's, and still sits between S1 and S3; a series with no
    // rows for a sprint counts zero there.
    expect(scene.series[0].points).toEqual([
      { x: "S1", y: 2 },
      { x: "S2", y: 0 },
      { x: "S3", y: 3 },
    ]);
    expect(scene.series[1].points.map((point) => point.y)).toEqual([0, 5, 0]);
    expect(scene.showLegend).toBe(true);
  });

  it("keeps the largest series and folds the rest into Other", async () => {
    const statuses = Array.from({ length: 14 }, (_, index) => [`s${index}`, index + 1]);
    const scene = await draw(
      rows(
        ["sprint", "status", "points"],
        ["text", "text", "number"],
        statuses.map(([status, points]) => ["S1", status, points])
      ),
      {},
      undefined,
      split
    );
    expect(scene.series).toHaveLength(12);
    expect(scene.series.some((series) => series.name === "s0")).toBe(false);
    expect(scene.series.at(-1)).toEqual({ name: "Other", points: [{ x: "S1", y: 1 + 2 + 3 }] });
  });
});

describe("a split past the ceiling, and what it never merges", () => {
  it("folds each measure into its own Other", async () => {
    // Seven statuses and two measures is fourteen series: six a measure fit,
    // so five statuses stay and the last two fold, counts with counts and
    // hours with hours.
    const body = Array.from({ length: 7 }, (_, index) => ["S1", `s${index}`, index + 1, 100]);
    const scene = await draw(
      rows(
        ["sprint", "status", "tasks", "hours"],
        ["text", "text", "number", "number"],
        body as CellValue[][]
      ),
      {},
      undefined,
      { label: [0], value: [2, 3], series: [1] }
    );
    expect(scene.series).toHaveLength(12);
    expect(scene.series.slice(-2)).toEqual([
      { name: "Other · tasks", points: [{ x: "S1", y: 1 + 2 }] },
      { name: "Other · hours", points: [{ x: "S1", y: 200 }] },
    ]);
  });

  it("keeps a blank apart from a value that reads like its label", async () => {
    const scene = await draw(
      rows(
        ["sprint", "status", "points"],
        ["text", "text", "number"],
        [
          ["S1", null, 1],
          ["S1", "None", 2],
        ]
      ),
      {},
      undefined,
      { label: [0], value: [2], series: [1] }
    );
    expect(scene.series.map((series) => series.points[0].y)).toEqual([1, 2]);
  });

  it("adds a split up into one pie rather than drawing one group as the whole", async () => {
    const scene = await draw(
      rows(
        ["sprint", "status", "points"],
        ["text", "text", "number"],
        [
          ["S1", "Doing", 2],
          ["S1", "Done", 5],
          ["S2", "Doing", 3],
        ]
      ),
      { mark: "pie" },
      undefined,
      { label: [0], value: [2], series: [1] }
    );
    expect(scene.series).toEqual([
      {
        name: "points",
        points: [
          { x: "S1", y: 7 },
          { x: "S2", y: 3 },
        ],
      },
    ]);
  });
});

describe("a comparison", () => {
  const at = (iso: string) => Date.parse(`${iso}T00:00:00Z`);
  const columns = [
    { name: "day", type: "date" as const },
    { name: "done", type: "number" as const },
  ];
  const days = (body: [string, number][]) => body.map(([day, done]) => [at(day), done]);

  it("draws each measure again, each moment where it falls in the current period", async () => {
    const scene = await draw({
      source: "rows",
      columns,
      // Nothing was done on December 2, so the statement has no row for it.
      rows: days([
        ["2026-12-01", 5],
        ["2026-12-03", 7],
      ]),
      compare: {
        columns,
        rows: days([
          ["2026-11-01", 4],
          ["2026-11-02", 6],
          ["2026-11-03", 9],
        ]),
        caption: "Nov 1 – Nov 3, 2026",
        first: at("2026-12-01"),
        compareFirst: at("2026-11-01"),
      },
    });
    expect(scene.showLegend).toBe(true);
    expect(scene.series[0].points.map((point) => point.x)).toEqual([
      at("2026-12-01"),
      at("2026-12-03"),
    ]);
    expect(scene.series[1]).toEqual({
      name: "done · Nov 1 – Nov 3, 2026",
      comparisonOf: 0,
      points: [
        { x: at("2026-12-01"), y: 4, label: at("2026-11-01") },
        { x: at("2026-12-02"), y: 6, label: at("2026-11-02") },
        { x: at("2026-12-03"), y: 9, label: at("2026-11-03") },
      ],
    });
  });

  it("counts a month as a calendar does", async () => {
    const months = [{ name: "month", type: "date" as const, grain: "month" as const }, columns[1]];
    const scene = await draw({
      source: "rows",
      columns: months,
      rows: days([
        ["2026-11-01", 5],
        ["2026-12-01", 7],
      ]),
      compare: {
        columns: months,
        rows: days([
          ["2026-10-01", 4],
          ["2026-11-01", 6],
        ]),
        caption: "Oct 8 – Nov 6, 2026",
        first: at("2026-11-07"),
        compareFirst: at("2026-10-08"),
      },
    });
    expect(scene.series[1].points.map((point) => point.x)).toEqual([
      at("2026-11-01"),
      at("2026-12-01"),
    ]);
  });

  it("matches a category by its name, and draws none on a pie", async () => {
    const data = counts([
      ["a", 1],
      ["b", 2],
    ]);
    data.compare = {
      columns: data.columns,
      rows: [
        ["b", 5],
        ["a", 3],
      ],
      caption: "Nov",
      first: 0,
      compareFirst: 0,
    };
    expect((await draw(data)).series[1].points).toEqual([
      { x: "a", y: 3 },
      { x: "b", y: 5 },
    ]);
    expect((await draw(data, { mark: "pie" })).series).toHaveLength(1);
  });
});
