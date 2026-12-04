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

  it("is stale after a change to or in the thing a summary shows", () => {
    const summary = {
      initiative_id: 4,
      widgets: { w1: { summary: { thing: { community_id: 1, kind: "form", id: 5 }, name: "F" } } },
    } as DashboardDataResponse;
    const response = (form: number) => ({
      resource: { type: "form_responses", id: 1 },
      parents: [{ type: "forms", id: form }],
      initiative_id: 4,
    });
    expect(canvasIsStale(summary, [response(5)])).toBe(true);
    expect(canvasIsStale(summary, [response(6)])).toBe(false);
    expect(canvasIsStale(summary, [{ resource: { type: "forms", id: 5 } }])).toBe(true);
  });
});
