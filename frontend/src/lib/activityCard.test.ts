import { describe, expect, it } from "vitest";

import { buildActivityEntry, buildTask, buildTaskAssignee } from "@/__tests__/factories";
import type { ActivityEntry, TaskListRead } from "@/api/generated/initiativeAPI.schemas";

import { cardState } from "./activityCard";
import type { ReportedField, ReportedState } from "./layouts/plugins";

const ME = 7;
const status = (category: TaskListRead["task_status"]["category"]) => ({
  ...buildTask().task_status,
  category,
});
const entry = (task: Partial<TaskListRead>, change: Partial<ActivityEntry> = {}) =>
  buildActivityEntry({
    verbs: ["reported"],
    task: buildTask({
      completed_at: null,
      created_by: ME,
      assignees: [],
      approvals: [],
      task_status: status("todo"),
      ...task,
    }),
    ...change,
  });
const theirs = { assignees: [buildTaskAssignee({ id: 8 })] };

const state = (facet: string, tone: ReportedState["tone"]): ReportedState => ({
  facet,
  key: tone,
  label: { en: tone },
  tone,
});
const open: ReportedField[] = [[[state("status", "accent")]]];
const merged: ReportedField[] = [[[state("status", "positive")]]];
const failed: ReportedField[] = [[[state("status", "accent"), state("checks", "negative")]]];
const approval = (approver: number, answer: "approved" | "changes_requested" | null) => ({
  id: approver,
  approver: buildTaskAssignee({ id: approver }),
  answer,
  answered_at: null,
  created_by: 8,
  created_by_kind: "member" as const,
  created_by_install: null,
});

describe("cardState", () => {
  it.each<[string, ActivityEntry, ReportedField[], ReturnType<typeof cardState>]>([
    ["work begun on my task", entry({}), open, { tone: "waiting", step: "start" }],
    [
      "work begun on a task under way",
      entry({ task_status: status("in_progress") }),
      open,
      { tone: "plain", step: null },
    ],
    ["work finished on my task", entry({}), merged, { tone: "waiting", step: "done" }],
    [
      "one piece finished and one still open",
      entry({ task_status: status("in_progress") }),
      [[...merged[0], ...open[0]]],
      { tone: "plain", step: null },
    ],
    ["work finished on somebody else's", entry(theirs), merged, { tone: "plain", step: null }],
    ["failed checks", entry(theirs), failed, { tone: "problem", step: null }],
    [
      "failed checks on what is merged",
      entry(theirs),
      [[[state("status", "positive"), state("checks", "negative")]]],
      { tone: "plain", step: null },
    ],
    [
      "my task, done since",
      entry({ completed_at: "2026-01-15T00:00:00.000Z" }),
      merged,
      { tone: "done", step: null },
    ],
    ["a comment on my task", entry({}, { verbs: ["commented"] }), [], { tone: "said", step: null }],
    [
      "my approval, whatever came after it",
      entry({ approvals: [approval(ME, null)] }, { verbs: ["commented"] }),
      [],
      { tone: "waiting", step: "approval" },
    ],
    [
      "changes requested",
      entry(
        { ...theirs, approvals: [approval(8, "approved"), approval(9, "changes_requested")] },
        { verbs: ["edited"], latest_changed: ["approvals"] }
      ),
      [],
      { tone: "problem", step: null },
    ],
  ])("%s", (_name, given, reports, expected) => {
    expect(cardState(given, ME, reports)).toEqual(expected);
  });
});
