import { useParams, useRouter } from "@tanstack/react-router";
import { AlertCircle } from "lucide-react";
import { useEffect, useRef } from "react";
import { useTranslation } from "react-i18next";

import { ContentKind, ItemMode, Tool } from "@/api/generated/initiativeAPI.schemas";
import { SendButton } from "@/components/access/SendTo";
import { ModerationMenu } from "@/components/moderation/ModerationMenu";
import { useScopePrompt } from "@/components/recurrence/OccurrenceScopeDialog";
import { useVersionHistoryMenu } from "@/components/tools/history/VersionHistory";
import { TaskPageMenu } from "@/components/tools/projects/TaskMenu";
import { SubscribeButton } from "@/components/tools/SubscribeButton";
import { ToolAccessStatus } from "@/components/tools/ToolAccessStatus";
import { ToolBreadcrumb } from "@/components/tools/ToolBreadcrumb";
import { useAuth } from "@/hooks/useAuth";
import { useCanonicalInitiativeId } from "@/hooks/useCanonicalInitiativeId";
import { useColumnLimits } from "@/hooks/useColumnLimits";
import { useCommunities } from "@/hooks/useCommunities";
import { useFieldRestore } from "@/hooks/useHistory";
import { useInitiative } from "@/hooks/useInitiatives";
import { useReadOnOpen } from "@/hooks/useNotifications";
import { useItemMode, useRecordOpen } from "@/hooks/usePersonalItems";
import { useProject, useProjectTaskStatuses, useProjectTaskTypes } from "@/hooks/useProjects";
import { TASK_SAVES, useTask } from "@/hooks/useTasks";
import { useInstanceLayouts } from "@/hooks/useToolLayouts";
import { useCommunityPath } from "@/lib/communityUrl";
import { TASK_DETAIL } from "@/lib/layouts/taskLayout";
import { toolDetailRoute, toolListRoute } from "@/lib/tools";
import { ModeSwitch } from "@/ui/editor/suggestions/mode-switch";
import { DetailLayoutView } from "@/ui/layouts/DetailLayoutView";
import type { StoredRegions } from "@/ui/layouts/detailLayout";
import { detailLayoutOf } from "@/ui/layouts/layoutSet";
import { TaskEditSkeleton } from "@/ui/page-skeletons";
import { StatusMessage } from "@/ui/status-message";

export const TaskPage = () => {
  const { taskId, projectId: projectIdParam } = useParams({ strict: false }) as {
    taskId: string;
    projectId?: string;
  };
  const parsedTaskId = Number(taskId);
  const router = useRouter();
  const { user: currentUser } = useAuth();
  useCommunities();
  const { t } = useTranslation(["tasks", "common", "layouts"]);
  const gp = useCommunityPath();

  // Set by the delete, which leaves a page a description draft would hold.
  const leavingRef = useRef(false);

  const taskQuery = useTask(parsedTaskId);
  useReadOnOpen("task", taskQuery.data?.id);
  useRecordOpen("task", taskQuery.data?.id);

  const projectId = projectIdParam ? Number(projectIdParam) : taskQuery.data?.project_id;
  const projectQuery = useProject(projectId ?? null);
  // Where a delete returns to. Held in a ref because a task opened without a
  // project in its path resolves its project through the task query, and the
  // delete clears that before the success handler navigates. The task's own
  // project wins over the one in the path: moving the task rewrites the former
  // and leaves the latter behind.
  const lastProjectIdRef = useRef<number | null>(null);
  const taskProjectId = taskQuery.data?.project_id;
  const columnLimits = useColumnLimits(taskProjectId ?? null);
  useEffect(() => {
    const owner = typeof taskProjectId === "number" ? taskProjectId : projectId;
    if (typeof owner === "number" && Number.isFinite(owner)) {
      lastProjectIdRef.current = owner;
    }
  }, [taskProjectId, projectId]);

  const taskStatusesQuery = useProjectTaskStatuses(projectId ?? null);
  const taskTypesQuery = useProjectTaskTypes(projectId ?? null);
  // The task's project's layouts say how its detail is laid out, and a move
  // takes the detail to its new project's. A set that cannot be read draws
  // the detail as shipped.
  const layoutsQuery = useInstanceLayouts(Tool.project, taskProjectId ?? null);
  const task = taskQuery.data;

  const isProjectContextLoading =
    Number.isFinite(projectId) && projectQuery.isLoading && !projectQuery.data;

  const scopePrompt = useScopePrompt();

  const project = projectQuery.data;
  // A task's initiative is its project's. The path supplies it while that
  // loads, and a URL naming a different one is corrected in place.
  const initiativeId = useCanonicalInitiativeId(project?.initiative_id);

  // Pure DAC: permissions inherited from project. Server-computed — already
  // capped at "read" when the community's content is frozen (read_only status).
  const canWriteProject = Boolean(project?.can.edit);
  const projectIsArchived = (project?.archived_at ?? null) !== null;
  const isReadOnly = !canWriteProject || projectIsArchived;
  const readOnlyMessage = !canWriteProject
    ? t("edit.readOnlyNoAccess")
    : projectIsArchived
      ? t("edit.readOnlyArchived")
      : null;
  const itemMode = useItemMode(ContentKind.task, parsedTaskId, !isReadOnly);
  const initiativeQuery = useInitiative(project?.initiative_id ?? null);
  const restore = useFieldRestore(TASK_SAVES, parsedTaskId);
  const history = useVersionHistoryMenu({
    kind: ContentKind.task,
    item: task ?? { id: parsedTaskId },
    canEdit: !isReadOnly,
    initiativeId: project?.initiative_id ?? null,
    owner: taskProjectId ? { kind: "project", id: taskProjectId } : undefined,
    save: restore,
  });

  if (
    taskQuery.isLoading ||
    isProjectContextLoading ||
    taskStatusesQuery.isLoading ||
    layoutsQuery.isLoading ||
    !itemMode.ready
  ) {
    return <TaskEditSkeleton />;
  }

  if (taskQuery.isError || taskStatusesQuery.isError || !task) {
    return (
      <ToolAccessStatus
        error={taskQuery.error ?? taskStatusesQuery.error}
        keys="tasks:edit."
        backTo={gp(toolListRoute(Tool.project, initiativeId))}
        backLabel={t("edit.backToProjects")}
        entity={{ kind: "task", id: parsedTaskId }}
      />
    );
  }

  if (Number.isFinite(projectId) && projectQuery.isError) {
    return (
      <StatusMessage
        icon={<AlertCircle />}
        title={t("edit.loadProjectError")}
        backTo={gp(toolListRoute(Tool.project, initiativeId))}
        backLabel={t("edit.backToProjects")}
      />
    );
  }

  // Back to the project the task lived in — the projects list is a step
  // further out than the user asked to go.
  const leave = () => {
    leavingRef.current = true;
    const returnProjectId = lastProjectIdRef.current;
    router.navigate({
      to: gp(
        returnProjectId === null
          ? toolListRoute(Tool.project, initiativeId)
          : toolDetailRoute(Tool.project, initiativeId, returnProjectId)
      ),
    });
  };

  // A moderator's shield sits beside the menu rather than in it: a moderator
  // who may not edit the task still moderates it.
  const canModerate = Boolean(initiativeQuery.data?.can.moderate);
  // Subscribing needs nothing but read, so the actions are always there.
  const actions = (
    <div className="flex items-center gap-1">
      {isReadOnly ? null : <ModeSwitch mode={itemMode.mode} onChange={itemMode.set} />}
      <SubscribeButton kind={ContentKind.task} entityId={parsedTaskId} />
      <SendButton kind={ContentKind.task} entityId={parsedTaskId} />
      <ModerationMenu
        targetType="task"
        targetId={parsedTaskId}
        canModerate={canModerate}
        onGone={leave}
      />
      <TaskPageMenu
        task={task}
        initiativeId={project?.initiative_id ?? null}
        canEdit={!isReadOnly}
        history={history.item}
        onDeleted={leave}
      />
    </div>
  );

  return (
    <div className="space-y-6">
      <ToolBreadcrumb
        tool={Tool.project}
        initiativeId={initiativeId}
        trail={
          project
            ? [{ label: project.name, to: toolDetailRoute(Tool.project, initiativeId, project.id) }]
            : []
        }
      />
      <DetailLayoutView
        detail={TASK_DETAIL}
        item={task}
        layout={
          detailLayoutOf(layoutsQuery.data, "task", task.task_type_id) as StoredRegions | null
        }
        context={{
          readOnly: isReadOnly || itemMode.mode === ItemMode.viewing,
          readOnlyMessage,
          statuses: taskStatusesQuery.data ?? [],
          types: taskTypesQuery.data ?? [],
          isFull: columnLimits.isFull,
          initiativeId: project?.initiative_id ?? null,
          currentUserId: currentUser?.id,
          sharesProject: Boolean(project?.can.share),
          askScope: scopePrompt.ask,
          actions,
          leaving: leavingRef,
        }}
      />

      {history.sheet}
      {scopePrompt.dialog}
    </div>
  );
};
