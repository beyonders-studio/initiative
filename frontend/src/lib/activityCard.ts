/**
 * What a card of the activity feed says of itself: its colour, and the step
 * the reader most likely takes next.
 *
 * Green is done or approved, red is a problem, blue is something said, and
 * `waiting` is anything the reader has yet to do, which comes before the rest.
 */

import {
  type ActivityEntry,
  ApprovalAnswer,
  RSVPStatus,
  TaskStatusCategory,
  Verb,
} from "@/api/generated/initiativeAPI.schemas";
import type { ReportedField, ReportedState } from "@/lib/layouts/plugins";

export type CardTone = "waiting" | "done" | "said" | "problem" | "plain";
export type CardStep = "done" | "start" | "approval" | "rsvp";

export type CardState = {
  tone: CardTone;
  /** The likely next step, where there is one. */
  step: CardStep | null;
};

const statusTone = (states: ReportedState[]) =>
  states.find((state) => state.facet === "status")?.tone;

/** The step a plug-in's report asks for: what it follows is finished, so the
 *  task can be, or it has begun, so the task has too. A field's `status` is
 *  the state that says how far along it is. */
const reportedStep = (
  reports: ReportedField[],
  category: TaskStatusCategory
): "done" | "start" | null => {
  const statuses = reports.map((elements) => elements.map(statusTone));
  if (statuses.some((tones) => tones.includes("positive") && !tones.includes("accent"))) {
    return "done";
  }
  const unstarted = category === TaskStatusCategory.todo || category === TaskStatusCategory.backlog;
  return unstarted && statuses.some((tones) => tones.includes("accent")) ? "start" : null;
};

/** Whether a report has something wrong on what is still under way. */
const failing = (reports: ReportedField[]) =>
  reports.flat().some((states) => {
    const status = statusTone(states);
    return (
      status !== "positive" &&
      status !== "muted" &&
      states.some((state) => state.tone === "negative")
    );
  });

/** Whether the latest change to an entry put people on it. */
export const assigns = (entry: ActivityEntry) => entry.latest_changed.includes("assignees");

export const cardState = (
  entry: ActivityEntry,
  readerId: number | undefined,
  reports: ReportedField[]
): CardState => {
  const { task, event, latest_verb: verb } = entry;
  const plain: CardState = { tone: verb === Verb.commented ? "said" : "plain", step: null };

  if (event) {
    const answer = event.rsvp_status;
    if (answer === null) return plain;
    if (answer === RSVPStatus.pending) return { tone: "waiting", step: "rsvp" };
    if (verb === Verb.commented) return plain;
    return { tone: answer === RSVPStatus.accepted ? "done" : "plain", step: "rsvp" };
  }
  if (!task) return plain;

  const open = task.completed_at === null;
  const asked = task.approvals.find((approval) => approval.approver?.id === readerId);
  if (open && asked?.answer === null) return { tone: "waiting", step: "approval" };
  if (verb === Verb.commented) return plain;

  const reported = verb === Verb.reported;
  // Unassigned, a task is for whoever made it.
  const mine =
    readerId !== undefined &&
    (task.assignees.length > 0
      ? task.assignees.some((person) => person.id === readerId)
      : task.created_by === readerId);
  if (mine && (reported || verb === Verb.created || assigns(entry))) {
    if (!open) return { tone: "done", step: null };
    const step = reported ? reportedStep(reports, task.task_status.category) : "done";
    if (step) return { tone: "waiting", step };
  }
  if (verb === Verb.completed) return { tone: "done", step: null };
  if (reported && failing(reports)) return { tone: "problem", step: null };
  if (open && verb === Verb.edited && entry.latest_changed.includes("approvals")) {
    const answers = task.approvals.map((approval) => approval.answer);
    if (answers.includes(ApprovalAnswer.changes_requested)) return { tone: "problem", step: null };
    if (answers.length > 0 && answers.every((answer) => answer === ApprovalAnswer.approved)) {
      return { tone: "done", step: null };
    }
  }
  return plain;
};
