import {
  type CollisionDetection,
  closestCorners,
  DndContext,
  type DndContextProps,
  type DragEndEvent,
  type DragOverEvent,
  DragOverlay,
  type DragStartEvent,
  type DroppableContainer,
  pointerWithin,
  type UniqueIdentifier,
} from "@dnd-kit/core";
import type { GroupingState } from "@tanstack/react-table";
import { type ReactElement, useCallback, useEffect, useMemo, useRef } from "react";
import { useTranslation } from "react-i18next";

import type {
  CardPartInput,
  LayoutGrouping,
  ListLayoutDefinitionInputDisplays,
  ListTasksParams,
  TaskListRead,
  TaskStatusRead,
} from "@/api/generated/initiativeAPI.schemas";
import { ContentKind } from "@/api/generated/initiativeAPI.schemas";
import { TaskChecklistProgress } from "@/components/tasks/TaskChecklistProgress";
import { MentionText } from "@/components/user/MentionText";
import { type ColumnLimits, NO_COLUMN_LIMITS } from "@/hooks/useColumnLimits";
import { useCounterSteps, useProjectLayoutEnv } from "@/hooks/useLayoutEnv";
import { useProjectTaskTypes } from "@/hooks/useProjects";
import { NO_DEFINITIONS, useOwnedDefinitions } from "@/hooks/useProperties";
import { useTaskGroupings } from "@/hooks/useTaskGroupings";
import { useMoveTaskToGroup } from "@/hooks/useTasks";
import { useTaskTypeChange } from "@/hooks/useTaskTypeChange";
import { pluginFields, pluginParts, usePluginsOnItems } from "@/lib/layouts/plugins";
import { TASK_LIST_SHAPE, taskFields } from "@/lib/layouts/tasks";
import { mayEdit, type ProjectTask } from "@/lib/partOfProject";
import { Badge } from "@/ui/badge";
import { ContextMenuArea } from "@/ui/context-menu";
import { GroupBySelect } from "@/ui/data-table";
import { cardOf } from "@/ui/layouts/draft";
import { withDisplays } from "@/ui/layouts/fields";
import { boardBands } from "@/ui/layouts/grouping";
import { type LayoutContext, type LayoutNode, namesField } from "@/ui/layouts/tree";
import { formatDateTime } from "@/ui/lib/formatDate";
import { useMoveTransition } from "@/ui/lib/useMoveTransition";
import { cn } from "@/ui/lib/utils";
import type { PropertyDefinition } from "@/ui/properties/propertyHelpers";

import { KanbanBands } from "./KanbanBands";
import { type ColumnFill, KanbanColumn } from "./KanbanColumn";
import { priorityVariant } from "./projectTasksConfig";
import { TaskAssigneeList } from "./TaskAssigneeList";
import { TaskCardActions, TaskContextMenu } from "./TaskMenu";
import { type BoardActions, BoardActionsContext } from "./TaskQuickActions";
import { resolveKanbanDropTarget } from "./taskOrdering";

type ProjectTasksKanbanViewProps = {
  projectId: number;
  initiativeId: number;
  taskStatuses: TaskStatusRead[];
  groupedTasks: Record<number, ProjectTask[]>;
  /** The list the board's tasks are, which its bands are worked out for. A
   *  board drawn from no list (a listing's preview) is never grouped. */
  listParams?: ListTasksParams;
  /** The list of the ones among them from other projects. */
  partOfParams?: ListTasksParams;
  collapsedStatusIds: Set<number>;
  canReorderTasks: boolean;
  /** The reader may change the tasks: each card offers what can be done with
   *  it beside its title. */
  canEditTasks?: boolean;
  /** Moves a task to a column from its card's menu, as dropping it there would. */
  onStatusChange?: (taskId: number, taskStatusId: number) => void;
  taskHref: (task: TaskListRead) => string;
  sensors: DndContextProps["sensors"];
  activeTask: TaskListRead | null;
  onDragStart: (event: DragStartEvent) => void;
  onDragOver: (event: DragOverEvent) => void;
  onDragEnd: (event: DragEndEvent) => void;
  onDragCancel: () => void;
  onToggleCollapse: (statusId: number) => void;
  onArchiveDoneTasks?: (statusId: number) => void;
  isArchivingDoneTasks?: boolean;
  /** The properties the cards can show. When given, the board asks for none,
   *  nor for plug-ins: a listing's preview has no initiative to ask. */
  propertyDefinitions?: PropertyDefinition[];
  /** The view's card, where it has its own. */
  /** The project's own card; none draws the shipped one. */
  card?: LayoutNode | null;
  /** How the card draws each scale, as the layout says. */
  displays?: ListLayoutDefinitionInputDisplays;
  /** What the board is grouped by, as its reader's view keeps it. */
  grouping?: GroupingState;
  /** Where the reader picks what it is grouped by; left out, nowhere. */
  onGroupingChange?: (grouping: GroupingState) => void;
  /** The groupings the board offers, in order, where its layout names them. */
  viewGroupings?: LayoutGrouping[] | null;
  /** How full its limited columns are. */
  columnLimits?: ColumnLimits;
  /** While the view is edited: the path of each part of its card. */
  editing?: WeakMap<LayoutNode, string>;
};

// One empty list while the definitions load, so the fields aren't rebuilt on
// every pass until they arrive.
const NOT_GROUPED: GroupingState = [];

/** A drop as it was released, kept to be placed after something is asked:
 *  where the card was let go, which the drag stops holding once it ends, and
 *  what it was last over where it ended over nothing, which the board stops
 *  holding once the drag is cancelled. */
/** Where each card is on the board: its column, and its place in it. */
const cardPlaces = (groups: Record<number, TaskListRead[]>) =>
  new Map(
    Object.entries(groups).flatMap(([status, tasks]) =>
      tasks.map((task, index): [string, string] => [String(task.id), `${status}:${index}`])
    )
  );

const heldDrop = (event: DragEndEvent, lastOver: DragOverEvent["over"] | null): DragEndEvent => ({
  ...event,
  over: event.over ?? lastOver,
  active: {
    ...event.active,
    rect: { current: { ...event.active.rect.current } },
  },
});

export const ProjectTasksKanbanView = ({
  projectId,
  initiativeId,
  taskStatuses,
  groupedTasks: givenGroups,
  listParams,
  partOfParams,
  collapsedStatusIds,
  canReorderTasks,
  canEditTasks = false,
  onStatusChange,
  taskHref,
  sensors,
  activeTask,
  onDragStart,
  onDragOver,
  onDragEnd,
  onDragCancel,
  onToggleCollapse,
  onArchiveDoneTasks,
  isArchivingDoneTasks,
  propertyDefinitions: givenDefinitions,
  card: ownCard,
  displays,
  grouping = NOT_GROUPED,
  onGroupingChange,
  viewGroupings,
  columnLimits = NO_COLUMN_LIMITS,
  editing,
}: ProjectTasksKanbanViewProps) => {
  const scrollContainerRef = useRef<HTMLDivElement | null>(null);
  useHorizontalDragScroll(scrollContainerRef);
  // A card moved from the task's panel, or by somebody else, slides to its
  // new place; one dragged is left to the drag.
  const groupedTasks = useMoveTransition(givenGroups, cardPlaces, activeTask === null);

  // The project's metadata and its initiative's properties, which the cards
  // can show. What a card shows is its view's card.
  const { data: fetchedDefinitions = NO_DEFINITIONS } = useOwnedDefinitions({
    initiativeId,
    owner: { kind: "project", id: projectId },
    enabled: !givenDefinitions,
  });
  const propertyDefinitions = givenDefinitions ?? fetchedDefinitions;
  // Built once per change rather than once per card, and stable in between so
  // the memoized cards skip re-rendering on an unrelated parent pass. What the
  // renderers share is held apart, so a change of fields redraws the cards but
  // not the values on them.
  const projectEnv = useProjectLayoutEnv(taskHref);
  const stepCounter = useCounterSteps(
    ContentKind.task,
    useCallback((task: ProjectTask) => mayEdit(task, canEditTasks), [canEditTasks])
  );
  const env = useMemo(
    () => ({ ...projectEnv, itemActions: TaskCardActions, stepCounter }),
    [projectEnv, stepCounter]
  );
  // The handler changes with every list of tasks; the cards' menus hold one
  // that doesn't, so a refetch neither redraws every card nor closes a menu.
  const moveRef = useRef(onStatusChange);
  useEffect(() => {
    moveRef.current = onStatusChange;
  });
  const canMove = onStatusChange !== undefined;
  const boardActions = useMemo<BoardActions | null>(
    () =>
      canMove
        ? {
            canEdit: canEditTasks,
            statuses: taskStatuses,
            moveTo: (taskId, statusId) => moveRef.current?.(taskId, statusId),
            isFull: columnLimits.isFull,
          }
        : null,
    [canMove, canEditTasks, taskStatuses, columnLimits]
  );
  const fillOf = (statusId: number): ColumnFill | undefined => {
    const limit = columnLimits.limitOf(statusId);
    return limit === undefined ? undefined : { count: columnLimits.countOf(statusId), limit };
  };
  const { i18n } = useTranslation();
  const plugins = usePluginsOnItems(initiativeId, !givenDefinitions);
  // A project with one type shows none: it tells no task apart. A board given
  // its definitions (a listing's preview) has no project to ask.
  const types = useProjectTaskTypes(projectId, { enabled: !givenDefinitions }).data;
  const typed = !givenDefinitions && (types?.length ?? 0) > 1;
  const fields = useMemo(
    () =>
      withDisplays(
        taskFields(propertyDefinitions, pluginFields(plugins, i18n.language), { typed }),
        displays
      ),
    [propertyDefinitions, plugins, i18n.language, typed, displays]
  );
  const card = useMemo(
    () => cardOf({ card: ownCard as CardPartInput | null | undefined }, fields, TASK_LIST_SHAPE),
    [ownCard, fields]
  );
  const view = useMemo<LayoutContext<TaskListRead>>(
    () => ({
      fields,
      parts: pluginParts(plugins),
      card,
      variant: "card",
      env,
      editing,
    }),
    [fields, plugins, card, env, editing]
  );

  // What the board offers to group by, and the bands of the one it is.
  const tasks = useMemo(
    () => taskStatuses.flatMap((status) => groupedTasks[status.id] ?? []),
    [taskStatuses, groupedTasks]
  );
  const { offered, active } = useTaskGroupings({
    fields,
    statuses: taskStatuses,
    tasks,
    groupings: viewGroupings,
    kind: "board",
    grouping,
    params: listParams,
    partOfParams,
    t: projectEnv.t,
  });
  const bands = useMemo(() => (active ? boardBands(active, tasks) : null), [active, tasks]);
  const counts = useMemo(
    () =>
      Object.fromEntries(
        taskStatuses.map((status) => [status.id, groupedTasks[status.id]?.length ?? 0])
      ),
    [taskStatuses, groupedTasks]
  );

  // A card dropped into another band changes the field the board is grouped
  // by, beside what the drop does to its column and its place in it. One
  // dropped on an empty part of a cell in its own column changes only that.
  const { mutate: moveTask, mutateAsync: moveTaskNow } = useMoveTaskToGroup();
  // A drop into another type asks first for what that type's page requires.
  const typeChange = useTaskTypeChange(projectId, initiativeId);
  const lastOver = useRef<DragOverEvent["over"] | null>(null);
  const handleDragOver = (event: DragOverEvent) => {
    if (event.over) lastOver.current = event.over;
    onDragOver(event);
  };
  const handleDragEnd = (event: DragEndEvent) => {
    const wasOver = lastOver.current;
    const target = resolveKanbanDropTarget(event, wasOver);
    lastOver.current = null;
    const dragged = event.active.data.current;
    const task = tasks.find((each) => each.id === dragged?.taskId);
    const from = dragged?.group;
    const to = target?.data?.group;
    const intoFull =
      !task?.ownProject &&
      target?.data?.statusId !== undefined &&
      target.data.statusId !== dragged?.statusId &&
      columnLimits.isFull(target.data.statusId);
    const intoBand =
      active?.grouping.move !== undefined &&
      task !== undefined &&
      mayEdit(task, canEditTasks) &&
      !intoFull &&
      typeof from === "string" &&
      typeof to === "string" &&
      from !== to;
    const move =
      intoBand && typeof from === "string" && typeof to === "string"
        ? typeChange.moveOf(task, active?.grouping.move?.(from, to), tasks)
        : undefined;
    // Into its own column's empty cell, only the band changes.
    const inPlace = target?.data?.type === "column" && target.data.statusId === dragged?.statusId;
    const typeId = move && "patch" in move ? move.patch.task_type_id : undefined;
    if (
      move &&
      "patch" in move &&
      typeof typeId === "number" &&
      typeof dragged?.taskId === "number" &&
      // What another project's page requires, that project holds it to.
      !task?.ownProject &&
      typeChange.requires(typeId)
    ) {
      // A type whose page requires something is checked first, and asked for
      // when the task lacks it: until the drop is saved, whole, the card stays
      // where it was, and leaving the question leaves the task as it was.
      onDragCancel();
      const taskId = dragged.taskId;
      const statusId = target?.data?.statusId;
      const later = heldDrop(event, wasOver);
      void typeChange.change(taskId, typeId, async (changes) => {
        await moveTaskNow({
          taskId,
          move: {
            patch: {
              ...move.patch,
              ...changes,
              ...(statusId !== undefined && statusId !== dragged.statusId
                ? { task_status_id: statusId }
                : {}),
            },
          },
        });
        // Its place in the column, once it is of the type.
        if (!inPlace) onDragEnd(later);
      });
      return;
    }
    if (intoBand && inPlace) {
      onDragCancel();
    } else {
      onDragEnd(event);
    }
    if (move && !("status" in move) && typeof dragged?.taskId === "number") {
      moveTask({ taskId: dragged.taskId, move });
    }
  };

  // A right click or a long press on a card opens what its ⋯ does, on a
  // board that offers one.
  const withMenu = (board: ReactElement) =>
    boardActions ? (
      <ContextMenuArea
        menu={(key) => {
          const task = tasks.find((each) => String(each.id) === key);
          return task ? (
            <TaskContextMenu
              task={task}
              canEdit={mayEdit(task, canEditTasks)}
              board={boardActions}
            />
          ) : null;
        }}
      >
        {board}
      </ContextMenuArea>
    ) : (
      board
    );

  const taskStatusesLength = taskStatuses.length;
  // Basis rather than min-width: it is what the collapse animates.
  const columnBasis = cn(
    "grow-0 basis-70 sm:grow",
    taskStatusesLength > 4 ? "sm:basis-80" : "sm:basis-89"
  );

  return (
    <BoardActionsContext.Provider value={boardActions}>
      {typeChange.dialog}
      {onGroupingChange && offered.length > 0 && !editing ? (
        <div className="mb-3 flex justify-end">
          <GroupBySelect
            options={offered.map(({ grouping: each }) => ({ id: each.column, label: each.label }))}
            value={active?.grouping.column ?? null}
            onChange={(id) => onGroupingChange(id === null ? [] : [id])}
          />
        </div>
      ) : null}
      <DndContext
        sensors={sensors}
        collisionDetection={kanbanCollisionDetection}
        onDragStart={onDragStart}
        onDragOver={handleDragOver}
        onDragEnd={handleDragEnd}
        onDragCancel={onDragCancel}
      >
        {withMenu(
          <div
            ref={scrollContainerRef}
            className={cn(
              "scrollbar-thin cursor-grab overflow-x-auto pb-4",
              bands && "max-h-[75vh] overflow-y-auto"
            )}
            data-kanban-scroll-container
          >
            {active && bands ? (
              <KanbanBands
                bands={bands}
                grouping={active.grouping}
                statuses={taskStatuses}
                counts={counts}
                fillOf={fillOf}
                collapsedStatusIds={collapsedStatusIds}
                onToggleCollapse={onToggleCollapse}
                canWrite={canReorderTasks}
                view={view}
                columnBasis={columnBasis}
                onArchiveDoneTasks={onArchiveDoneTasks}
                isArchiving={isArchivingDoneTasks}
              />
            ) : (
              <div className="flex gap-4">
                {taskStatuses.map((status) => {
                  const isCollapsed = collapsedStatusIds.has(status.id);
                  return (
                    <KanbanColumn
                      key={status.id}
                      status={status}
                      tasks={groupedTasks[status.id] ?? []}
                      canWrite={canReorderTasks}
                      view={view}
                      collapsed={isCollapsed}
                      onToggleCollapse={onToggleCollapse}
                      taskCount={groupedTasks[status.id]?.length ?? 0}
                      fill={fillOf(status.id)}
                      className={cn(
                        "max-h-[70vh] min-h-[70vh] shrink-0 transition-[flex-basis,flex-grow] duration-200",
                        isCollapsed ? "grow-0 basis-12" : columnBasis
                      )}
                      onArchiveDoneTasks={onArchiveDoneTasks}
                      isArchiving={isArchivingDoneTasks}
                    />
                  );
                })}
              </div>
            )}
          </div>
        )}
        <DragOverlay>
          {activeTask ? <TaskDragOverlay task={activeTask} card={card} /> : null}
        </DragOverlay>
      </DndContext>
    </BoardActionsContext.Provider>
  );
};

// Prefer pointer-over targets to avoid snapping tasks into neighboring columns.
const kanbanCollisionDetection: CollisionDetection = (args) => {
  const pointerIntersections = pointerWithin(args);
  if (pointerIntersections.length > 0) {
    const prioritized = [...pointerIntersections].sort((a, b) => {
      const aType = getDroppableType(args.droppableContainers, a.id);
      const bType = getDroppableType(args.droppableContainers, b.id);

      if (aType === bType) {
        return 0;
      }
      if (aType === "task") {
        return -1;
      }
      if (bType === "task") {
        return 1;
      }
      return 0;
    });
    return prioritized;
  }
  return closestCorners(args);
};

const getDroppableType = (
  containers: DroppableContainer[],
  id: UniqueIdentifier
): string | undefined => containers.find((container) => container.id === id)?.data.current?.type;

const TaskDragOverlay = ({ task, card }: { task: TaskListRead; card: LayoutNode }) => {
  const { t } = useTranslation("projects");
  // The thing being dragged is the card, so it shows what the card names.
  const shows = (fieldId: string) => namesField(card, fieldId);
  return (
    <div className="w-64 space-y-3 rounded-lg border bg-card p-3 shadow-lg">
      <div className="space-y-1">
        <p className="font-medium">{task.title}</p>
        {shows("description") && task.description_excerpt ? (
          <p className="line-clamp-2 text-muted-foreground text-xs">
            <MentionText text={task.description_excerpt} disableLink />
          </p>
        ) : null}
      </div>
      <div className="space-y-1 text-muted-foreground text-xs">
        {shows("assignees") && task.assignees.length > 0 ? (
          <TaskAssigneeList assignees={task.assignees} className="text-xs" />
        ) : null}
        {shows("dueDate") && task.due_date ? (
          <p>{t("kanban.due", { date: formatDateTime(task.due_date) })}</p>
        ) : null}
      </div>
      {shows("checklist") ? <TaskChecklistProgress progress={task.checklist_progress} /> : null}
      {shows("subtasks") ? (
        <TaskChecklistProgress of="subtasks" progress={task.subtask_progress} />
      ) : null}
      {shows("priority") ? (
        <Badge variant={priorityVariant[task.priority]}>
          {t("kanban.priority", { priority: task.priority.replace("_", " ") })}
        </Badge>
      ) : null}
    </div>
  );
};

// Module-level so its identity is stable; the hook re-seeds defaults whenever
// this array's contents change.

const useHorizontalDragScroll = (ref: React.RefObject<HTMLDivElement | null>) => {
  useEffect(() => {
    const container = ref.current;
    if (!container) {
      return;
    }
    let isDragging = false;
    let startX = 0;
    let scrollStart = 0;
    let pointerId: number | null = null;

    // An icon inside a control is an SVG element, not an HTML one.
    const shouldIgnoreEvent = (target: EventTarget | null) => {
      if (!(target instanceof Element)) {
        return false;
      }
      return Boolean(target.closest('[data-kanban-scroll-lock="true"]'));
    };

    const handlePointerDown = (event: PointerEvent) => {
      if (event.button !== 0) {
        return;
      }
      if (shouldIgnoreEvent(event.target)) {
        return;
      }
      isDragging = true;
      pointerId = event.pointerId;
      startX = event.clientX;
      scrollStart = container.scrollLeft;
      container.setPointerCapture(event.pointerId);
      container.style.cursor = "grabbing";
      // Suppress the browser's native text-selection drag while we're
      // pan-scrolling, otherwise the user smears a selection across every
      // card their pointer moves over.
      container.style.userSelect = "none";
    };

    const handlePointerMove = (event: PointerEvent) => {
      if (!isDragging || pointerId !== event.pointerId) {
        return;
      }
      const delta = event.clientX - startX;
      container.scrollLeft = scrollStart - delta;
    };

    const stopDragging = () => {
      if (!isDragging) {
        return;
      }
      isDragging = false;
      if (pointerId !== null) {
        try {
          container.releasePointerCapture(pointerId);
        } catch {
          // ignore
        }
      }
      pointerId = null;
      container.style.cursor = "";
      container.style.userSelect = "";
    };

    container.addEventListener("pointerdown", handlePointerDown);
    container.addEventListener("pointermove", handlePointerMove);
    container.addEventListener("pointerup", stopDragging);
    container.addEventListener("pointerleave", stopDragging);
    container.addEventListener("pointercancel", stopDragging);

    return () => {
      container.removeEventListener("pointerdown", handlePointerDown);
      container.removeEventListener("pointermove", handlePointerMove);
      container.removeEventListener("pointerup", stopDragging);
      container.removeEventListener("pointerleave", stopDragging);
      container.removeEventListener("pointercancel", stopDragging);
    };
  }, [ref]);
};
