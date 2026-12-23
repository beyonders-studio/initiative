import { useQueries } from "@tanstack/react-query";
import { useMemo } from "react";

import type { ProjectRead, TaskStatusRead } from "@/api/generated/initiativeAPI.schemas";
import { getReadProjectQueryOptions } from "@/api/generated/projects/projects";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { useTasks } from "@/hooks/useTasks";
import { buildTaskListParams, type TaskFilterSpec } from "@/lib/filters/taskFilters";
import { atStatus, type ProjectTask } from "@/lib/partOfProject";

const dataOf = (results: { data: ProjectRead | undefined }[]) => results.map(({ data }) => data);

/**
 * Other projects' tasks that are part of this one, each in the column of
 * `columns` its status matches, and the request that lists them. Until its
 * own project is read, a task is shown but not changed.
 */
export const useTasksPartOfProject = (
  projectId: number,
  spec: TaskFilterSpec,
  columns: readonly TaskStatusRead[],
  { enabled }: { enabled: boolean }
) => {
  const communityId = useActiveCommunityId();
  const params = useMemo(
    () => buildTaskListParams(spec, { partOfProjectId: projectId }),
    [spec, projectId]
  );
  const items = useTasks(params, { enabled }).data?.items;
  const found = useMemo(
    () => (items ?? []).filter((task) => task.project_id !== projectId),
    [items, projectId]
  );
  const ids = useMemo(() => [...new Set(found.map((task) => task.project_id))], [found]);
  const projects = useQueries({
    queries: ids.map((id) => getReadProjectQueryOptions(communityId, id)),
    combine: dataOf,
  });
  const tasks = useMemo(
    () =>
      found.map((task): ProjectTask => {
        const project = projects[ids.indexOf(task.project_id)];
        const ownProject = {
          canEdit: project?.can.edit ?? false,
          statuses: project?.task_statuses ?? [],
          status: task.task_status,
          types: project?.task_types ?? [],
        };
        return atStatus({ ...task, ownProject }, task.task_status, columns);
      }),
    [found, ids, projects, columns]
  );
  return { params, tasks };
};
