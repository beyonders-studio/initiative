/**
 * What can be done with a task, the same from the ⋯ on its page, the ⋯ on its
 * board card, and a right click or a long press on it in its project's lists
 * and in My Tasks. A task carries no `can` of its own: whether the reader may
 * change it is its project's (`canEdit`). Four groups: Open; the task's own
 * actions, Duplicate, Save as task type, Version history and the plug-ins'; Copy link; Archive
 * and Delete, last and in red.
 */
import { useRouter } from "@tanstack/react-router";
import {
  Archive,
  ArchiveRestore,
  ChevronLeft,
  ChevronRight,
  Columns3,
  Copy,
  FolderInput,
  MoreHorizontal,
  Shapes,
  SkipForward,
  Trash2,
  UserMinus,
  UserPlus,
} from "lucide-react";
import { type ReactNode, useContext, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import type { TaskRead } from "@/api/generated/initiativeAPI.schemas";
import { getReadTaskQueryKey, readTask } from "@/api/generated/tasks/tasks";
import { invalidate, q } from "@/api/query-keys";
import { useScopePrompt } from "@/components/recurrence/OccurrenceScopeDialog";
import { TaskStatusOption } from "@/components/tasks/TaskStatusOption";
import {
  CopyLinkEntry,
  HistoryEntry,
  menuGroups,
  OpenEntries,
} from "@/components/tools/ItemMenuEntries";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { useArchiveEntity, useUnarchiveEntity } from "@/hooks/useArchive";
import { useFillRequired } from "@/hooks/useFillRequired";
import { useInitiative } from "@/hooks/useInitiatives";
import { useWritableProjects } from "@/hooks/useProjects";
import {
  useDeleteTask,
  useDuplicateTask,
  useMoveTask,
  useReadTaskNow,
  useSkipTask,
} from "@/hooks/useTasks";
import { useCommunityPath } from "@/lib/communityUrl";
import { getErrorMessage, getHttpStatus, requiredKeysIn } from "@/lib/errorMessage";
import { usePluginMenuActions } from "@/lib/layouts/plugins";
import { TASK_DETAIL, taskChanges, taskFillContext, withoutValues } from "@/lib/layouts/taskLayout";
import { toast } from "@/lib/mascotToast";
import { mayEdit, type ProjectTask, statusFrom } from "@/lib/partOfProject";
import { queryClient } from "@/lib/queryClient";
import { taskReadToListRow } from "@/lib/taskUtils";
import { entityRefRoute, taskRoute } from "@/lib/tools";
import { Button } from "@/ui/button";
import { ConfirmDialog } from "@/ui/confirm-dialog";
import { ContextMenuContent } from "@/ui/context-menu";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuSub,
  DropdownMenuSubContent,
  DropdownMenuSubTrigger,
  DropdownMenuTrigger,
} from "@/ui/dropdown-menu";
import { atLeast, useWidthClass } from "@/ui/lib/useWidthClass";

import { MoveTaskDialog } from "./MoveTaskDialog";
import { SaveAsTaskTypeDialog } from "./SaveAsTaskTypeDialog";
import { type BoardActions, BoardActionsContext, useAssignMe } from "./TaskQuickActions";

/** A task as the menu reads it: a list's row, or its page's as one. */
type MenuTask = ProjectTask & {
  /** How many tasks its series holds, which deleting one asks about. */
  series_size?: number;
};

type TaskMenuOptions = {
  /** The reader may change the task. */
  canEdit: boolean;
  /** Its project's columns, in a list: Move to moves it between them. */
  board?: BoardActions | null;
  /** Where it opens, community-relative, for a list's menu: Open leads
   *  there, and Version history opens it with its history showing. */
  to?: string;
  /** Its page's own Version history (`useVersionHistoryMenu`'s `item`). */
  history?: ReactNode;
  /** Once deleted: its page leaves. */
  onDeleted?: () => void;
};

type MoveContext = {
  targetProjectId: number;
  targetProjectName?: string;
  previousProjectId: number;
};

/** Where a task in a list opens. One without an initiative resolves through
 *  /go. */
const taskPath = (task: ProjectTask) =>
  task.initiative_id != null
    ? taskRoute(task.initiative_id, task.project_id, task.id)
    : entityRefRoute("task", task.id);

/** The menu's entries, and the dialogs they open, drawn outside the menu so
 *  they outlive it closing. `pending` is a write the menu closed on. */
export const useTaskMenu = (
  task: MenuTask,
  { canEdit, board = null, to, history, onDeleted }: TaskMenuOptions
): { items: ReactNode; dialogs: ReactNode; pending: boolean } => {
  const { t } = useTranslation(["tasks", "projects", "common", "layouts"]);
  const router = useRouter();
  const gp = useCommunityPath();
  const communityId = useActiveCommunityId();
  // A fly-out needs room beside the menu to land in, which a phone hasn't:
  // there Move to swaps the menu for the columns, with a row back out, as
  // the account menu does.
  const isMobile = !atLeast(useWidthClass(), "md");
  const { id, initiative_id: initiativeId = null } = task;
  const repeating = Boolean(task.recurrence);
  const archived = task.archived_at !== null;
  const [moving, setMoving] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [savingAsType, setSavingAsType] = useState(false);
  const [moveContext, setMoveContext] = useState<MoveContext | null>(null);

  const assign = useAssignMe(task);
  const scopePrompt = useScopePrompt();
  // A plug-in's actions are the plug-in's to allow, so a reader who cannot
  // edit the task may still run them.
  const pluginActions = usePluginMenuActions("task", id, initiativeId);
  const readTaskNow = useReadTaskNow();
  const show = (shown: TaskRead) =>
    queryClient.setQueryData<TaskRead>(getReadTaskQueryKey(communityId, id), shown);

  const duplicate = useDuplicateTask({
    onSuccess: (copy) => {
      toast.success(t("edit.taskDuplicated"));
      // A list shows the copy where it is; a page opens it.
      if (!to) void router.navigate({ to: gp(taskRoute(initiativeId, copy.project_id, copy.id)) });
    },
  });
  const skip = useSkipTask({
    onSuccess: (skipped) => {
      show(skipped);
      toast.success(t("edit.taskSkipped"));
    },
  });
  const archive = useArchiveEntity({ onSuccess: () => toast.success(t("edit.taskArchived")) });
  const unarchive = useUnarchiveEntity({
    onSuccess: () => toast.success(t("edit.taskUnarchived")),
  });
  const toggleArchive = archived ? unarchive : archive;

  const remove = useDeleteTask({
    onSuccess: async (_data, { scope }) => {
      // Deleting just this one of a series skips it, so the task is still
      // here, unless it was the series' last and is gone.
      if (scope === "this") {
        try {
          show(await readTask(communityId, id));
          toast.success(t("edit.taskSkipped"));
          return;
        } catch (error) {
          if (getHttpStatus(error) !== 404) {
            toast.success(t("edit.taskSkipped"));
            return;
          }
        }
      }
      toast.success(t("edit.taskDeleted"));
      onDeleted?.();
    },
  });
  const handleDelete = async () => {
    if (!repeating) {
      setDeleting(true);
      return;
    }
    const scope = await scopePrompt.ask("delete", { tool: "tasks", count: task.series_size });
    if (scope !== null) remove.mutate({ taskId: id, scope });
  };

  // Asked for only while a move is chosen. An initiative that keeps its
  // content in keeps its tasks.
  const writableQuery = useWritableProjects({ enabled: moving });
  const initiativeQuery = useInitiative(initiativeId, { enabled: moving });
  const keptIn = initiativeQuery.data?.keep_content_in;
  const writable = useMemo(
    () =>
      (writableQuery.data?.items ?? []).filter(
        (candidate) => !keptIn || candidate.initiative_id === initiativeId
      ),
    [writableQuery.data, keptIn, initiativeId]
  );
  // A move its page in the destination refuses for what the task leaves
  // empty asks for that, and is sent again with it.
  const fillForMove = useFillRequired(TASK_DETAIL);
  const moveTask = useMoveTask({
    onError: async (error, { taskId, targetProjectId }) => {
      const keys = requiredKeysIn(error);
      const target = writable.find((each) => each.id === targetProjectId);
      const full = keys && target ? await readTaskNow(taskId).catch(() => null) : null;
      if (!keys || !target || !full) {
        toast.error(getErrorMessage(error, "tasks:edit.moveError"));
        return;
      }
      setMoving(false);
      fillForMove.ask({
        item: withoutValues({ ...full, project_id: target.id }, keys),
        context: taskFillContext(target.initiative_id),
        keys,
        title: t("layouts:required.moveTitle", { project: target.name }),
        send: (written) =>
          moveTask.mutateAsync({ taskId, targetProjectId, changes: taskChanges(written) }),
      });
    },
    onSuccess: (moved) => {
      show(moved);
      if (moveContext) {
        void invalidate(
          q.projectTaskStatuses(moveContext.previousProjectId),
          q.project(moveContext.previousProjectId),
          q.projectTaskStatuses(moveContext.targetProjectId),
          q.project(moveContext.targetProjectId)
        );
      }
      setMoving(false);
      const projectName = moveContext?.targetProjectName;
      toast.success(projectName ? t("edit.moveSuccess", { projectName }) : t("edit.moved"));
      setMoveContext(null);
    },
  });
  const handleMove = (targetProjectId: number) => {
    if (moveTask.isPending) return;
    setMoveContext({
      targetProjectId,
      targetProjectName: writable.find((each) => each.id === targetProjectId)?.name,
      previousProjectId: task.project_id,
    });
    moveTask.mutate({ taskId: id, targetProjectId });
  };

  const canMoveColumn = canEdit && board !== null && board.statuses.length > 1;
  const columns = board ? (
    <DropdownMenuRadioGroup
      value={String(task.task_status_id)}
      onValueChange={(value) => {
        const statusId = Number(value);
        if (statusId !== task.task_status_id) board.moveTo(id, statusId);
      }}
    >
      {board.statuses.map((status) => {
        const full =
          !task.ownProject && status.id !== task.task_status_id && board.isFull(status.id);
        return (
          <DropdownMenuRadioItem
            key={status.id}
            value={String(status.id)}
            disabled={full || !statusFrom(task, status)}
          >
            <TaskStatusOption status={status} />
            {full ? (
              <span className="ml-auto text-muted-foreground text-xs">
                {t("projects:kanban.full")}
              </span>
            ) : null}
          </DropdownMenuRadioItem>
        );
      })}
    </DropdownMenuRadioGroup>
  ) : null;

  const entries = (chooseColumn: () => void) =>
    menuGroups([
      to ? [<OpenEntries key="open" to={to} />] : [],
      [
        canEdit && assign.canAssign ? (
          <DropdownMenuItem
            key="assign"
            disabled={assign.pending}
            onSelect={() => assign.change(!assign.assigned)}
          >
            {assign.assigned ? <UserMinus /> : <UserPlus />}
            {t(
              assign.assigned
                ? "projects:quickActions.unassignMe"
                : "projects:quickActions.assignToMe"
            )}
          </DropdownMenuItem>
        ) : null,
        canMoveColumn && isMobile ? (
          <DropdownMenuItem
            key="column"
            onSelect={(event) => {
              event.preventDefault();
              chooseColumn();
            }}
          >
            <Columns3 />
            {t("projects:quickActions.moveTo")}
            <ChevronRight className="ml-auto" />
          </DropdownMenuItem>
        ) : canMoveColumn ? (
          <DropdownMenuSub key="column">
            <DropdownMenuSubTrigger>
              <Columns3 />
              {t("projects:quickActions.moveTo")}
            </DropdownMenuSubTrigger>
            <DropdownMenuSubContent>{columns}</DropdownMenuSubContent>
          </DropdownMenuSub>
        ) : null,
        canEdit ? (
          <DropdownMenuItem
            key="project"
            disabled={moveTask.isPending}
            onSelect={() => setMoving(true)}
          >
            <FolderInput />
            {t("edit.moveToProject")}
          </DropdownMenuItem>
        ) : null,
        canEdit && repeating ? (
          <DropdownMenuItem key="skip" disabled={skip.isPending} onSelect={() => skip.mutate(id)}>
            <SkipForward />
            {t("edit.skipOccurrence")}
          </DropdownMenuItem>
        ) : null,
        canEdit ? (
          <DropdownMenuItem
            key="duplicate"
            disabled={duplicate.isPending}
            onSelect={() => duplicate.mutate(id)}
          >
            <Copy />
            {duplicate.isPending ? t("edit.duplicating") : t("edit.duplicateTask")}
          </DropdownMenuItem>
        ) : null,
        canEdit ? (
          <DropdownMenuItem key="type" onSelect={() => setSavingAsType(true)}>
            <Shapes />
            {t("saveAsType.action")}
          </DropdownMenuItem>
        ) : null,
        to && canEdit ? <HistoryEntry key="history" to={to} /> : history,
        ...pluginActions.items,
      ],
      [<CopyLinkEntry key="link" kind="task" id={id} />],
      canEdit
        ? [
            <DropdownMenuItem
              key="archive"
              className={archived ? undefined : "text-destructive"}
              disabled={toggleArchive.isPending}
              onSelect={() => toggleArchive.mutate({ entityType: "task", entityId: id })}
            >
              {archived ? <ArchiveRestore /> : <Archive />}
              {toggleArchive.isPending
                ? t(archived ? "edit.unarchiving" : "edit.archiving")
                : t(archived ? "edit.unarchive" : "edit.archive")}
            </DropdownMenuItem>,
            <DropdownMenuItem
              key="delete"
              className="text-destructive"
              disabled={remove.isPending}
              onSelect={() => void handleDelete()}
            >
              <Trash2 />
              {remove.isPending ? t("edit.deleting") : t("edit.deleteTask")}
            </DropdownMenuItem>,
          ]
        : [],
    ]);

  const dialogs = (
    <>
      {pluginActions.dialog}
      {scopePrompt.dialog}
      {fillForMove.dialog}
      <MoveTaskDialog
        open={moving}
        onOpenChange={setMoving}
        projects={writable}
        currentProjectId={task.project_id}
        isLoading={writableQuery.isLoading || initiativeQuery.isLoading}
        hasError={writableQuery.isError}
        isSaving={moveTask.isPending}
        onConfirm={handleMove}
      />
      <SaveAsTaskTypeDialog open={savingAsType} onOpenChange={setSavingAsType} task={task} />
      <ConfirmDialog
        open={deleting}
        onOpenChange={setDeleting}
        title={t("edit.deleteTitle")}
        description={t("edit.deleteDescription")}
        confirmLabel={t("common:delete")}
        onConfirm={() => {
          remove.mutate({ taskId: id });
          setDeleting(false);
        }}
        isLoading={remove.isPending}
        destructive
      />
    </>
  );

  return {
    items: <Entries entries={entries} columns={columns} />,
    dialogs,
    pending: duplicate.isPending || toggleArchive.isPending || skip.isPending,
  };
};

/** The entries, drawn inside the menu so that it opens on them again; on a
 *  phone, Move to swaps them for the columns. */
const Entries = ({
  entries,
  columns,
}: {
  entries: (chooseColumn: () => void) => ReactNode;
  columns: ReactNode;
}) => {
  const { t } = useTranslation(["projects", "common"]);
  const [choosing, setChoosing] = useState(false);
  if (!choosing) return entries(() => setChoosing(true));
  return (
    <>
      <DropdownMenuItem
        onSelect={(event) => {
          event.preventDefault();
          setChoosing(false);
        }}
      >
        <ChevronLeft />
        {t("common:back")}
      </DropdownMenuItem>
      <DropdownMenuSeparator />
      <DropdownMenuLabel>{t("quickActions.moveTo")}</DropdownMenuLabel>
      {columns}
    </>
  );
};

/** A task's right-click menu in a list, for a {@link ContextMenuArea}. */
export const TaskContextMenu = ({
  task,
  canEdit,
  board,
}: {
  task: ProjectTask;
  canEdit: boolean;
  board?: BoardActions | null;
}) => {
  const { items, dialogs } = useTaskMenu(task, { canEdit, board, to: taskPath(task) });
  return (
    <>
      <ContextMenuContent>{items}</ContextMenuContent>
      {dialogs}
    </>
  );
};

/** The ⋯ beside a card's title on a board: the menu its right click opens.
 *  Mounted at its first opening, so a board runs no card's menu until then,
 *  and kept, so a dialog one of its entries opens outlives the menu. */
export const TaskCardActions = ({ item }: { item: ProjectTask }) => {
  const { t } = useTranslation("ui");
  const board = useContext(BoardActionsContext);
  const [opened, setOpened] = useState(false);
  if (!board) return null;
  return (
    <div className="-mt-1.5 -mr-1.5 flex shrink-0 justify-end">
      <DropdownMenu
        onOpenChange={(open) => {
          if (open) setOpened(true);
        }}
      >
        <DropdownMenuTrigger asChild>
          <Button
            type="button"
            variant="ghost"
            size="icon"
            aria-label={t("rowActions.labelFor", { subject: item.title })}
          >
            <MoreHorizontal className="size-4" />
          </Button>
        </DropdownMenuTrigger>
        {opened ? <CardMenu task={item} board={board} /> : null}
      </DropdownMenu>
    </div>
  );
};

const CardMenu = ({ task, board }: { task: ProjectTask; board: BoardActions }) => {
  const { items, dialogs } = useTaskMenu(task, {
    canEdit: mayEdit(task, board.canEdit),
    board,
    to: taskPath(task),
  });
  return (
    <>
      <DropdownMenuContent align="end" className="w-56">
        {items}
      </DropdownMenuContent>
      {dialogs}
    </>
  );
};

/** The ⋯ beside a task's title on its own page: its list menu without Open,
 *  with the page's own Version history. Duplicate, archive and skip close the
 *  menu on their way, so its button shows them going. */
export const TaskPageMenu = ({
  task,
  initiativeId,
  canEdit,
  history,
  onDeleted,
}: {
  task: TaskRead;
  /** Its project's, as the page read it: a task's own read may carry no
   *  project. */
  initiativeId: number | null;
  canEdit: boolean;
  history: ReactNode;
  onDeleted: () => void;
}) => {
  const { t } = useTranslation("common");
  const communityId = useActiveCommunityId();
  const { items, dialogs, pending } = useTaskMenu(
    {
      ...taskReadToListRow(task, communityId),
      initiative_id: initiativeId,
      series_size: task.series_size,
    },
    { canEdit, history, onDeleted }
  );
  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button
            type="button"
            variant="outline"
            size="icon"
            aria-label={t("toolbar.moreActions")}
            pending={pending}
          >
            <MoreHorizontal />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end">{items}</DropdownMenuContent>
      </DropdownMenu>
      {dialogs}
    </>
  );
};
