import { describe, expect, it } from "vitest";

import { Axis, defaultKey, followLine, type LineEntry, reorderEntries } from "./axis";

const axis = (entries: Record<string, LineEntry>) => new Axis(Object.entries(entries));
const ids = (a: Axis, count: number) => Array.from({ length: count }, (_, i) => a.idAt(i));

describe("Axis", () => {
  it("reads a sheet nobody restructured as its old positions", () => {
    const a = new Axis();
    expect(ids(a, 4)).toEqual(["0", "1", "2", "3"]);
    expect(a.positionOf("70000")).toBe(70000);
    expect(a.idAt(70000)).toBe("70000");
    expect(a.positionOf("n-not-a-line")).toBeNull();
  });

  it("puts an inserted line where its key says, and moves only the lines after it", () => {
    const [key] = new Axis().keysAt(2, 1);
    const a = axis({ nA: { key } });
    expect(ids(a, 5)).toEqual(["0", "1", "nA", "2", "3"]);
    expect(a.positionOf("2")).toBe(3);
    // Room before the first line, and between any two.
    const [first] = new Axis().keysAt(0, 1);
    expect(first < defaultKey(0)).toBe(true);
    const many = a.keysAt(3, 50);
    expect(many.every((k, i) => i === 0 || k > many[i - 1])).toBe(true);
    expect(many[0] > key && many[49] < defaultKey(2)).toBe(true);
  });

  it("drops a deleted line but remembers where it was", () => {
    const a = axis({ "1": { key: defaultKey(1), deleted: true } });
    expect(ids(a, 3)).toEqual(["0", "2", "3"]);
    expect(a.positionOf("1")).toBeNull();
    expect(a.slotOf("1")).toBe(1);
    expect(followLine(new Axis(), a, 1)).toBe(1);
    expect(followLine(new Axis(), a, 3)).toBe(2);
  });

  it("orders two lines that took the same key the same way everywhere", () => {
    const [key] = new Axis().keysAt(1, 1);
    const a = axis({ nB: { key }, nA: { key } });
    expect(ids(a, 4)).toEqual(["0", "nA", "nB", "1"]);
    // A line inserted between them still lands right after both.
    const [next] = a.keysAt(2, 1);
    const b = axis({ nB: { key }, nA: { key }, nC: { key: next } });
    expect(ids(b, 4)).toEqual(["0", "nA", "nB", "nC"]);
  });

  it("ignores an entry no client should have written", () => {
    const a = new Axis([
      ["5", { key: 42 }],
      ["6", { key: "1000" }],
    ]);
    expect(ids(a, 8)).toEqual(["0", "1", "2", "3", "4", "5", "6", "7"]);
  });
});

describe("reorderEntries", () => {
  it("hands the band's keys out again in the new order, and nothing else moves", () => {
    const a = new Axis();
    const entries = reorderEntries(a, [3, 1, 2]);
    const sorted = axis(
      Object.fromEntries(
        [...entries].filter((e): e is [string, LineEntry] => e[1] !== null)
      ) as Record<string, LineEntry>
    );
    expect(ids(sorted, 5)).toEqual(["0", "3", "1", "2", "4"]);
    // Sorting back needs no entries at all.
    const back = reorderEntries(sorted, [2, 3, 1]);
    expect([...back.values()].every((entry) => entry === null)).toBe(true);
  });
});
