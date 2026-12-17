import { useTranslation } from "react-i18next";

import { type TaskUpdate, Tool } from "@/api/generated/initiativeAPI.schemas";
import { useFillRequired } from "@/hooks/useFillRequired";
import { useProjectTaskTypes } from "@/hooks/useProjects";
import { useReadTaskNow } from "@/hooks/useTasks";
import { instanceTarget, useToolLayouts } from "@/hooks/useToolLayouts";
import type { GroupMove } from "@/lib/layouts/taskGroupings";
import {
  TASK_DETAIL,
  taskChanges,
  taskFillContext,
  useMissingAsType,
} from "@/lib/layouts/taskLayout";
import { toast } from "@/lib/mascotToast";
import { type ProjectTask, typeFrom } from "@/lib/partOfProject";
import { requiredKeys, type StoredRegions } from "@/ui/layouts/detailLayout";
import { detailLayoutOf } from "@/ui/layouts/layoutSet";

/**
 * A task of `projectId` given another type from a list, as a drop into
 * another type's group does: `change` sends it at once where the type's page
 * requires nothing the task leaves empty, and otherwise asks for that first
 * (`dialog`) and sends it with the change.
 */
export const useTaskTypeChange = (projectId: number, initiativeId: number | null) => {
  const { t } = useTranslation(["layouts", "projects"]);
  const missingAs = useMissingAsType(projectId, initiativeId);
  const fill = useFillRequired(TASK_DETAIL);
  const readTask = useReadTaskNow();
  const types = useProjectTaskTypes(projectId).data;
  const layouts = useToolLayouts(instanceTarget(Tool.project, projectId)).data;
  /** A drop among `tasks` as `task` takes it: a type is its own project's of
   *  that name. Where that project has none, says so, and there is no move. */
  const moveOf = (
    task: ProjectTask,
    move: GroupMove | undefined,
    tasks: readonly ProjectTask[]
  ): GroupMove | undefined => {
    if (!move || !("patch" in move) || typeof move.patch.task_type_id !== "number") return move;
    const typeId = move.patch.task_type_id;
    const own = typeFrom(task, typeId, tasks, types ?? []);
    if (own !== undefined) return { patch: { ...move.patch, task_type_id: own } };
    const name = tasks.find((each) => each.task_type_id === typeId)?.task_type.name;
    toast.info(t("projects:tasks.noMatchingType", { project: task.project_name, name }));
    return undefined;
  };
  /** Whether the type's page requires anything at all: a change to one that
   *  does waits for the task to be read. */
  const requires = (typeId: number) =>
    requiredKeys(detailLayoutOf(layouts, "task", typeId) as StoredRegions | null).length > 0;
  const change = async (
    taskId: number,
    typeId: number,
    send: (changes: TaskUpdate) => Promise<unknown>
  ) => {
    // Unread, the server is what holds it to the page.
    const task = await readTask(taskId).catch(() => null);
    const keys = task ? missingAs(task, typeId) : [];
    if (!task || keys.length === 0) {
      await send({});
      return;
    }
    const type = types?.find((each) => each.id === typeId);
    fill.ask({
      item: { ...task, task_type_id: typeId, ...(type ? { task_type: type } : {}) },
      context: taskFillContext(initiativeId),
      keys,
      title: t("required.retypeTitle", { type: type?.name ?? "" }),
      send: (written) => send(taskChanges(written)),
    });
  };
  return { moveOf, requires, change, dialog: fill.dialog };
};
