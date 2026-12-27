import { renderHook } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { buildTagSummary, buildTask } from "@/__tests__/factories";
import { PropertyType, type TaskRead } from "@/api/generated/initiativeAPI.schemas";

vi.mock("@/hooks/useAuth", () => ({ useAuth: () => ({ user: null }) }));

import { useTaskSaveOptions } from "./useTasks";

describe("useTaskSaveOptions", () => {
  it("asks which tasks of a series a tag's value is for, and sends them the task's tags", async () => {
    const plain = buildTagSummary();
    const points = buildTagSummary({ type: PropertyType.number, value: 2 });
    const task: TaskRead = {
      ...buildTask({ recurrence: "RRULE:FREQ=DAILY", tags: [plain, points] }),
      description: null,
      creator: null,
      series_id: 1,
      series_size: 3,
      project: null,
      checklist: [],
    };
    const askScope = vi.fn().mockResolvedValue("all");
    const { result } = renderHook(() => useTaskSaveOptions(task, askScope));
    const shows = { tags: [plain, { ...points, value: 3 }] };

    const prepared = await result.current.prepare?.({
      tags: { add_tags: [{ tag_id: points.id, value: 3 }] },
      shows,
    });

    expect(askScope).toHaveBeenCalledWith("edit", { tool: "tasks", count: 3 });
    expect(prepared).toEqual({
      patch: { tags: [{ tag_id: plain.id }, { tag_id: points.id, value: 3 }], scope: "all" },
      shows,
    });
  });
});
