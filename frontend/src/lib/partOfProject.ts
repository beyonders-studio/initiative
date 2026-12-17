/**
 * Tasks of other projects that are part of this one, as its lists show them
 * beside its own.
 *
 * Each is shown in the column its status matches: the one of the same name,
 * else the first of the same category. Put in a column, it takes the matching
 * status of its own project, which also decides who may change it.
 */

import type {
  GroupRead,
  GroupsResponse,
  TaskListRead,
  TaskStatusRead,
  TaskTypeRead,
} from "@/api/generated/initiativeAPI.schemas";
import { landingStatus } from "@/hooks/useColumnLimits";
import { NO_GROUP } from "@/ui/layouts/grouping";

/** A task in a project's lists. One from another project holds what that
 *  project says of it; its `task_status` is the column it is shown in here. */
export type ProjectTask = TaskListRead & { ownProject?: OwnProject };

type OwnProject = {
  /** The reader may change its tasks. */
  canEdit: boolean;
  statuses: readonly TaskStatusRead[];
  /** The status the task has there. */
  status: TaskStatusRead;
  types: readonly TaskTypeRead[];
};

const sameName = (a: string, b: string) => a.trim().toLowerCase() === b.trim().toLowerCase();

const named = (status: TaskStatusRead, statuses: readonly TaskStatusRead[]) =>
  statuses.find((each) => sameName(each.name, status.name));

/** The task with `status`, one of its own project's, in the column of
 *  `columns` that shows it. */
export const atStatus = (
  task: ProjectTask,
  status: TaskStatusRead,
  columns: readonly TaskStatusRead[]
): ProjectTask => {
  if (!task.ownProject) return { ...task, task_status_id: status.id, task_status: status };
  // Every task is shown somewhere, so one whose category has no column goes
  // in the next category's back, or the first column.
  const column =
    named(status, columns) ?? landingStatus(columns, status.category) ?? columns[0] ?? status;
  return {
    ...task,
    task_status_id: column.id,
    task_status: column,
    ownProject: { ...task.ownProject, status },
  };
};

/** The status putting the task in `column` gives it, none where its own
 *  project has no status that matches or it has that one already. */
export const statusFrom = (
  task: ProjectTask,
  column: TaskStatusRead
): TaskStatusRead | undefined => {
  if (!task.ownProject) return column;
  const { statuses, status } = task.ownProject;
  const landing = landingStatus(statuses, column.category);
  const found =
    named(column, statuses) ?? (landing?.category === column.category ? landing : undefined);
  return found?.id === status.id ? undefined : found;
};

/** The type putting the task among the tasks of type `typeId` gives it: its
 *  own project's of that name, none where it has none. `types` are this
 *  project's. */
export const typeFrom = (
  task: ProjectTask,
  typeId: number,
  tasks: readonly ProjectTask[],
  types: readonly TaskTypeRead[]
): number | undefined => {
  const held = tasks.find((each) => each.task_type_id === typeId);
  if (!held || held.project_id === task.project_id) return typeId;
  return (task.ownProject?.types ?? types).find((each) => sameName(each.name, held.task_type.name))
    ?.id;
};

/** Whether the reader may change the task, where `here` says whether they may
 *  change this project's own. */
export const mayEdit = (task: ProjectTask, here: boolean) => task.ownProject?.canEdit ?? here;

/** A grouped list's groups (`own`, of this project's tasks) with those of its
 *  tasks from other projects (`others`). Those are under the status they are
 *  shown in, and this project's type of the same name where it has one. */
export const groupsWithOthers = (
  field: string,
  own: GroupsResponse,
  others: GroupsResponse,
  tasks: readonly ProjectTask[],
  columns: readonly TaskStatusRead[]
): GroupsResponse => {
  const byStatus = field === "task_status_id";
  const byType = field === "task_type_id";
  const groups = new Map(own.groups.map((group) => [group.key, group]));
  const theirs = new Map(others.groups.map((group) => [group.key, group]));
  const rows = { ...own.rows };
  for (const task of tasks) {
    if (!task.ownProject) continue;
    const held: GroupRead[] = byStatus
      ? [{ key: String(task.task_status_id), label: task.task_status.name }]
      : (others.rows[task.id] ?? []).flatMap((key) => theirs.get(key) ?? []);
    rows[task.id] = held.map((group) => {
      const same = byType
        ? [...groups.values()].find((each) => sameName(each.label ?? "", group.label ?? ""))
        : groups.get(group.key);
      if (!same) groups.set(group.key, group);
      return (same ?? group).key;
    });
  }
  const listed = [...groups.values()];
  // Where they bring groups of their own, every list but a type's goes by the
  // order the server gives it: a status by its column, anything else by name
  // or day, and the empty group last.
  if (byStatus) {
    const place = new Map(columns.map((column, index) => [String(column.id), index]));
    listed.sort((a, b) => (place.get(a.key) ?? 0) - (place.get(b.key) ?? 0));
  } else if (!byType && listed.length > own.groups.length) {
    listed.sort(
      (a, b) =>
        Number(a.key === NO_GROUP) - Number(b.key === NO_GROUP) ||
        (a.label ?? a.key).localeCompare(b.label ?? b.key)
    );
  }
  return { groups: listed, rows };
};
