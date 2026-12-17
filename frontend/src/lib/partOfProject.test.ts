import { describe, expect, it } from "vitest";

import { buildProjectTaskStatus, buildTask } from "@/__tests__/factories";
import type { TaskStatusCategory } from "@/api/generated/initiativeAPI.schemas";

import { atStatus, groupsWithOthers, statusFrom } from "./partOfProject";

const status = (id: number, name: string, category: TaskStatusCategory) =>
  buildProjectTaskStatus({ id, name, category, position: id });

const TODO = status(1, "To do", "todo");
const DOING = status(2, "Doing", "in_progress");
const REVIEW = status(3, "Review", "in_progress");
const DONE = status(4, "Done", "done");
const COLUMNS = [TODO, DOING, REVIEW, DONE];

const IDEAS = status(11, "Ideas", "backlog");
const ACTIVE = status(12, "Active", "in_progress");
const THEIR_REVIEW = status(13, "review ", "in_progress");

const theirs = (statuses = [IDEAS, ACTIVE, THEIR_REVIEW]) =>
  buildTask({
    id: 50,
    task_status: statuses[0],
    ...{ ownProject: { canEdit: true, statuses, status: statuses[0] } },
  });

describe("a task from another project", () => {
  it("is in the column its status matches by name, then by category", () => {
    const column = (from: typeof TODO) => atStatus(theirs(), from, COLUMNS).task_status.name;
    expect(column(THEIR_REVIEW)).toBe("Review");
    expect(column(ACTIVE)).toBe("Doing");
    // Nothing here is for ideas, and it is still shown.
    expect(column(IDEAS)).toBe("To do");
  });

  it("takes the matching status of its own project, and none where there is none", () => {
    expect(statusFrom(theirs(), REVIEW)).toBe(THEIR_REVIEW);
    expect(statusFrom(theirs(), DOING)).toBe(ACTIVE);
    expect(statusFrom(theirs(), DONE)).toBeUndefined();
    // It has that one already.
    expect(statusFrom(theirs([ACTIVE]), DOING)).toBeUndefined();
  });

  it("is grouped with this project's tasks, in the order the groups go in", () => {
    const tasks = [atStatus(theirs(), ACTIVE, COLUMNS)];
    const groups = (field: string, own: [string, string | null][], other: [string, string]) =>
      groupsWithOthers(
        field,
        { groups: own.map(([key, label]) => ({ key, label })), rows: { 1: [own[0][0]] } },
        { groups: [{ key: other[0], label: other[1] }], rows: { 50: [other[0]] } },
        tasks,
        COLUMNS
      );

    expect(
      groups(
        "task_status_id",
        [
          ["1", "To do"],
          ["4", "Done"],
        ],
        ["12", "Active"]
      )
    ).toEqual({
      groups: [
        { key: "1", label: "To do" },
        { key: "2", label: "Doing" },
        { key: "4", label: "Done" },
      ],
      rows: { 1: ["1"], 50: ["2"] },
    });
    // A type of the same name is the same group.
    expect(groups("task_type_id", [["7", "Bug"]], ["99", "bug"])).toEqual({
      groups: [{ key: "7", label: "Bug" }],
      rows: { 1: ["7"], 50: ["7"] },
    });
    expect(
      groups(
        "tag_ids",
        [
          ["5", "Alpha"],
          ["6", "Gamma"],
          ["", null],
        ],
        ["9", "Beta"]
      ).groups.map((group) => group.key)
    ).toEqual(["5", "9", "6", ""]);
  });
});
