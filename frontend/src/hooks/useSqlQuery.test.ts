import { describe, expect, it } from "vitest";

import type { DashboardDataResponse } from "@/api/generated/initiativeAPI.schemas";
import { canvasIsStale } from "@/hooks/useSqlQuery";

const canvas = (initiativeId: number | null): DashboardDataResponse => ({
  initiative_id: initiativeId,
  widgets: { w1: { result: { columns: [], rows: [], truncated: false, relations: ["tasks"] } } },
});

const taskChange = (initiativeId: number) => ({
  resource: { type: "tasks", id: 1 },
  initiative_id: initiativeId,
});

describe("canvasIsStale", () => {
  it("is stale after a change to what it read, in its own initiative only", () => {
    expect(canvasIsStale(canvas(4), [taskChange(4)])).toBe(true);
    expect(canvasIsStale(canvas(4), [taskChange(9)])).toBe(false);
  });

  it("counts every initiative's change for a community dashboard", () => {
    // It reads every initiative its viewer reaches.
    expect(canvasIsStale(canvas(null), [taskChange(9)])).toBe(true);
  });
});
