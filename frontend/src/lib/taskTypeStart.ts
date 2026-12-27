/**
 * What a new task takes from its type: the starting values it is drawn with
 * while it is being added, which follow the type until the person changes them.
 * And the other way: what a type made from a task starts new ones with.
 */

import type {
  TaskRead,
  TaskTypeRead,
  TaskTypeStartingValues,
} from "@/api/generated/initiativeAPI.schemas";
import { fromStored, toRRule } from "@/ui/recurrence/recurrence";

/** What a new task of `type` starts with where it is drawn: its description
 *  outline and its priority. (Its checklist lines and repeat are added by the
 *  server when it is made.) */
export const startsWith = (type: TaskTypeRead) => ({
  description: type.starting_values?.description ?? null,
  priority: type.starting_values?.priority ?? "medium",
});

/** What a task being added takes from `type` in place of what it took from
 *  `was`: each of the fields above the person has left as it started. */
export const startedFrom = (
  task: Pick<TaskRead, "description" | "priority">,
  was: TaskTypeRead,
  type: TaskTypeRead
): Partial<Pick<TaskRead, "description" | "priority">> => {
  const before = startsWith(was);
  const after = startsWith(type);
  return {
    ...((task.description ?? "") === (before.description ?? "")
      ? { description: after.description }
      : {}),
    ...(task.priority === before.priority ? { priority: after.priority } : {}),
  };
};

/** What a type made from `task` starts a new one with. A type has no dates or
 *  zone, so the repeat goes as its days were picked and without its end date,
 *  which would refuse every task made after it; one the repeat editor can't
 *  show is left out. */
export const startingValuesFrom = (task: TaskRead): TaskTypeStartingValues => {
  const strategy = task.recurrence_strategy ?? "fixed";
  const rule = fromStored(
    task.recurrence,
    task.due_date ?? task.start_date,
    task.recurrence_shift,
    false,
    strategy === "rolling"
  );
  const repeat =
    rule && rule !== "custom"
      ? toRRule(rule.ends === "on_date" ? { ...rule, ends: "never", end_date: null } : rule)
      : null;
  return {
    description: task.description,
    checklist: (task.checklist ?? []).map((item) => item.text),
    priority: task.priority,
    recurrence: repeat,
    recurrence_strategy: repeat ? strategy : null,
  };
};
