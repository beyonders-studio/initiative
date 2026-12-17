import { describe, expect, it } from "vitest";

import { buildTask } from "@/__tests__/factories";
import type { RelationshipType, TaskEdgeRead } from "@/api/generated/initiativeAPI.schemas";
import {
  arrowFor,
  criticalPath,
  DAY,
  draggedDates,
  ganttWindow,
  heldDays,
  scheduledDates,
  spanOf,
  taskRows,
  waitingOn,
  wholesOf,
} from "@/lib/gantt";

const day = (iso: string) => new Date(`${iso}T00:00:00`).getTime();
const at = (iso: string) => new Date(`${iso}T09:30:00`).toISOString();
const partOf = (source_id: number, target_id: number): TaskEdgeRead => ({
  id: source_id * 1000 + target_id,
  source_id,
  target_id,
  relationship_type: "part_of",
});
const waits = (
  source_id: number,
  target_id: number,
  relationship_type: RelationshipType = "depends_on"
): TaskEdgeRead => ({
  id: source_id * 1000 + target_id,
  source_id,
  target_id,
  relationship_type,
});

describe("gantt", () => {
  it("draws a task from its first day to the end of its last, or as one day", () => {
    expect(spanOf({ start_date: at("2026-03-02"), due_date: at("2026-03-04") })).toEqual({
      start: day("2026-03-02"),
      end: day("2026-03-05"),
      kind: "bar",
    });
    expect(spanOf({ start_date: null, due_date: at("2026-03-04") })).toEqual({
      start: day("2026-03-04"),
      end: day("2026-03-05"),
      kind: "due",
    });
    expect(spanOf({ start_date: at("2026-03-02"), due_date: null })?.kind).toBe("start");
    expect(spanOf({ start_date: null, due_date: null })).toBeNull();
  });

  it("covers every task and today, and at least the scale's least", () => {
    const now = day("2026-03-10");
    const window = ganttWindow([{ start: day("2026-01-01"), end: day("2026-01-03") }], "day", now);
    expect(window.start).toBeLessThan(day("2026-01-01"));
    expect(window.end).toBeGreaterThan(now);
    const alone = ganttWindow([], "month", now);
    expect(Math.round((alone.end - alone.start) / DAY)).toBeGreaterThanOrEqual(540);
  });

  it("nests a task's parts under it, folds them, and spans what they cover", () => {
    const whole = buildTask({ start_date: null, due_date: null });
    const first = buildTask({ start_date: at("2026-03-02"), due_date: at("2026-03-03") });
    const second = buildTask({ start_date: null, due_date: at("2026-03-09") });
    const loose = buildTask();
    const tasks = [first, whole, loose, second];
    const wholes = wholesOf(tasks, [partOf(first.id, whole.id), partOf(second.id, whole.id)]);

    const rows = taskRows(tasks, wholes, new Set());
    expect(rows.map((row) => row.type === "task" && [row.task.id, row.depth])).toEqual([
      [whole.id, 0],
      [first.id, 1],
      [second.id, 1],
      [loose.id, 0],
    ]);
    expect(rows[0]).toMatchObject({
      hasParts: true,
      open: true,
      parts: { start: day("2026-03-02"), end: day("2026-03-10") },
    });

    const folded = taskRows(tasks, wholes, new Set([String(whole.id)]));
    expect(folded.map((row) => row.type === "task" && row.task.id)).toEqual([whole.id, loose.id]);
  });

  it("keeps a part under one whole, and a loop of parts at the top", () => {
    const [a, b, c] = [buildTask(), buildTask(), buildTask()];
    const wholes = wholesOf(
      [a, b, c],
      [partOf(a.id, b.id), partOf(b.id, a.id), partOf(a.id, c.id)]
    );
    expect([...wholes]).toEqual([[a.id, b.id]]);
  });

  it("moves the dates a drag holds, and an end no further than the other", () => {
    const task = { start_date: at("2026-03-02"), due_date: at("2026-03-04") };
    const moved = draggedDates(task, "move", 2);
    expect(new Date(moved.start_date as string).getDate()).toBe(4);
    expect(new Date(moved.due_date as string).getHours()).toBe(9);
    expect(Object.keys(draggedDates(task, "end", 1))).toEqual(["due_date"]);

    const span = spanOf(task);
    if (!span) throw new Error("a dated task has a span");
    expect(heldDays(span, "start", 5)).toBe(2);
    expect(heldDays(span, "end", -5)).toBe(-2);
    expect(heldDays(span, "move", -5)).toBe(-5);
  });

  it("schedules a task across the days dragged, either way, in calendar days", () => {
    expect(scheduledDates(day("2026-03-05"), -3)).toEqual({
      start_date: new Date(day("2026-03-02")).toISOString(),
      due_date: new Date(day("2026-03-05")).toISOString(),
    });
    // Across a clock change, the last day is still its own day.
    expect(scheduledDates(day("2026-10-31"), 2).due_date).toBe(
      new Date(day("2026-11-02")).toISOString()
    );
  });

  it("finds what waits on a task through the chain, once each, of the project's", () => {
    const edges = [waits(2, 1), waits(3, 2), waits(4, 2), waits(1, 3), waits(9, 1)];
    const ids = new Set([1, 2, 3, 4]);
    expect(waitingOn(1, "move", edges, ids).sort()).toEqual([2, 3, 4]);
    // Dragging one end moves only what waits on that end, then all past it.
    const ends = [waits(2, 1, "finishes_after_start"), waits(3, 1), waits(4, 2)];
    expect(waitingOn(1, "start", ends, ids).sort()).toEqual([2, 4]);
    expect(waitingOn(1, "end", ends, ids)).toEqual([3]);

    // The chain ending last: 4 ends after 3, and waits on 2, which waits on 1.
    const spans = new Map([
      [1, { start: day("2026-03-01"), end: day("2026-03-03") }],
      [2, { start: day("2026-03-04"), end: day("2026-03-06") }],
      [3, { start: day("2026-03-05"), end: day("2026-03-08") }],
      [4, { start: day("2026-03-07"), end: day("2026-03-10") }],
    ]);
    expect([...criticalPath(spans, edges.slice(0, 3))]).toEqual([4, 2, 1]);
    // It waits longer for 3 to start than for 1 to finish, though not for 2.
    const starts = [waits(4, 3, "starts_after_start"), waits(4, 1)];
    expect([...criticalPath(spans, starts)]).toEqual([4, 3]);
    expect([...criticalPath(spans, [...starts, waits(4, 2)])]).toEqual([4, 2]);
  });

  it("draws an arrow between the ends a link names, late the wrong way round", () => {
    const bar = (start: string, end: string, y: number) => ({
      span: { start: day(start), end: day(end) },
      y,
    });
    const x = (at: number) => Math.round((at - day("2026-03-01")) / DAY) * 10;
    const first = bar("2026-03-03", "2026-03-06", 16);
    const draw = (type: RelationshipType, start: string, end: string) =>
      arrowFor(type, bar(start, end, 48), first, x);

    // From its finish to a later start, with room for one turn and without.
    expect(draw("depends_on", "2026-03-09", "2026-03-11")).toEqual({
      path: "M50,16 H58 V48 H80",
      late: false,
    });
    expect(draw("starts_after_finish", "2026-03-05", "2026-03-11")).toEqual({
      path: "M50,16 H58 V32 H32 V48 H40",
      late: true,
    });
    // Two of the same end turn outside both bars.
    expect(draw("starts_after_start", "2026-03-04", "2026-03-11")).toEqual({
      path: "M20,16 H12 V48 H30",
      late: false,
    });
    expect(draw("finishes_after_finish", "2026-03-04", "2026-03-05")).toEqual({
      path: "M50,16 H58 V48 H40",
      late: true,
    });
    // Finishing the day before the other starts is too early; that day is not.
    expect(draw("finishes_after_start", "2026-03-02", "2026-03-03")?.late).toBe(true);
    expect(draw("finishes_after_start", "2026-03-02", "2026-03-04")?.late).toBe(false);
    expect(draw("part_of", "2026-03-02", "2026-03-04")).toBeNull();
  });
});
