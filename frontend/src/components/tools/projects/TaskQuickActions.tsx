import { UserPlus } from "lucide-react";
import { createContext } from "react";
import { useTranslation } from "react-i18next";

import type { TaskListRead, TaskStatusRead } from "@/api/generated/initiativeAPI.schemas";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { useAuth } from "@/hooks/useAuth";
import { useUpdateTaskInCommunity } from "@/hooks/useTasks";
import { toast } from "@/lib/mascotToast";
import { Button } from "@/ui/button";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/ui/tooltip";

import { TaskAssigneeStack } from "./TaskAssigneeList";

/** What a project's list offers its tasks' menus: its board's columns, and
 *  moving a task between them as dropping it in one would. */
export type BoardActions = {
  /** The reader may change the project's own tasks. */
  canEdit: boolean;
  statuses: TaskStatusRead[];
  moveTo: (taskId: number, taskStatusId: number) => void;
  /** Whether the column takes one more task. */
  isFull: (taskStatusId: number) => boolean;
};

export const BoardActionsContext = createContext<BoardActions | null>(null);

/**
 * Putting yourself on a task, or taking yourself off it, without opening it.
 * The server applies it to whoever is on the task when it lands, so someone
 * added since this view loaded stays on it.
 */
export const useAssignMe = (task: Pick<TaskListRead, "id" | "community_id" | "assignees">) => {
  const { t } = useTranslation("projects");
  const { user } = useAuth();
  const activeCommunityId = useActiveCommunityId();
  const update = useUpdateTaskInCommunity(undefined, "projects:quickActions.assignError");
  const assigned = user ? task.assignees.some((assignee) => assignee.id === user.id) : false;
  const change = (assign: boolean) => {
    if (!user) return;
    update.mutate(
      {
        communityId: task.community_id ?? activeCommunityId,
        taskId: task.id,
        data: assign ? { add_assignee_ids: [user.id] } : { remove_assignee_ids: [user.id] },
      },
      {
        onSuccess: () =>
          toast.success(t(assign ? "quickActions.assigned" : "quickActions.unassigned")),
      }
    );
  };
  return { canAssign: user !== null, assigned, change, pending: update.isPending };
};

/** A table's assignees cell: who is on the task, or, where nobody is and the
 *  reader may change it, a button to take it. */
export const TaskAssigneesCell = ({ task, canEdit }: { task: TaskListRead; canEdit: boolean }) => {
  if (task.assignees.length > 0) {
    return <TaskAssigneeStack assignees={task.assignees} />;
  }
  return canEdit ? (
    <AssignMeButton task={task} />
  ) : (
    <span className="text-muted-foreground text-sm">&mdash;</span>
  );
};

const AssignMeButton = ({ task }: { task: TaskListRead }) => {
  const { t } = useTranslation("projects");
  const { canAssign, change, pending } = useAssignMe(task);
  if (!canAssign) return null;
  // An empty avatar's place, quiet until it is pointed at.
  return (
    <TooltipProvider delayDuration={150}>
      <Tooltip>
        <TooltipTrigger asChild>
          <Button
            type="button"
            variant="ghost"
            size="icon"
            className="size-6 rounded-full border border-muted-foreground/40 border-dashed text-muted-foreground hover:border-solid hover:text-foreground"
            disabled={pending}
            onClick={() => change(true)}
            aria-label={t("quickActions.assignToMeFor", { title: task.title })}
          >
            <UserPlus className="size-3.5" />
          </Button>
        </TooltipTrigger>
        <TooltipContent>{t("quickActions.assignToMe")}</TooltipContent>
      </Tooltip>
    </TooltipProvider>
  );
};
