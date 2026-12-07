import { describe, expect, it } from "vitest";

import { parseControlPicks, pickedFor, previewPicks, spellDay, spellFilter } from "./controls";

describe("parseControlPicks", () => {
  it("keeps the picks the server reads and drops anything else a link carries", () => {
    expect(
      parseControlPicks({
        range: "quarter-to-date",
        compare: "x".repeat(41),
        grain: "fortnight",
        filter: ["project:12,14", "nonsense", 7],
        page: 2,
      })
    ).toEqual({ range: "quarter-to-date", filter: ["project:12,14"] });
    expect(parseControlPicks({ grain: "month", filter: "member:3" })).toEqual({
      grain: "month",
      filter: ["member:3"],
    });
  });
});

describe("a Filter's pick", () => {
  it("is spelled and read back by its key", () => {
    const picks = { filter: [spellFilter("project", [12, 14]), spellFilter("priority", ["high"])] };
    expect(pickedFor(picks, "project")).toEqual(["12", "14"]);
    expect(pickedFor(picks, "priority")).toEqual(["high"]);
    expect(pickedFor(picks, "member")).toEqual([]);
  });

  it("spells a day in the reader's calendar", () => {
    expect(spellDay(new Date(2026, 0, 5))).toBe("2026-01-05");
  });
});

describe("previewPicks", () => {
  it("starts each control on its saved value, under the reader's picks", () => {
    const controls = [
      {
        id: "c1",
        type: "date_range",
        options: { range: "last-90-days", compare: "previous-year" },
      },
      { id: "c2", type: "date_grouping", options: { grain: "month" } },
    ] as const;
    const none = new Set<string>();
    expect(previewPicks(controls, {}, none)).toEqual({ range: "last-90-days", grain: "month" });
    // A pick for a Filter the dashboard no longer has stays out.
    expect(
      previewPicks(
        controls,
        { range: "today", compare: "none", filter: ["member:3", "project:4"] },
        new Set(["member"])
      )
    ).toEqual({ range: "today", grain: "month", filter: ["member:3"] });
    expect(previewPicks([], { range: "today", filter: ["project:4"] }, none)).toEqual({});
  });
});
