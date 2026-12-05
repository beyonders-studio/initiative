import { createFileRoute } from "@tanstack/react-router";
import { useTranslation } from "react-i18next";

import { Tool } from "@/api/generated/initiativeAPI.schemas";
import { useProject } from "@/hooks/useProjects";
import { useRouteId } from "@/hooks/useRouteId";
import { ProjectDetailsFields } from "@/pages/community/tools/projects/settings/ProjectDetailsFields";
import { SettingsLayout } from "@/pages/community/tools/settings/SettingsLayout";

/**
 * Layout for one project's settings: the header, the tab bar, and whichever
 * section the address names. Each section is a route of its own beneath this
 * one, so `/settings/task-statuses` can be linked to and bookmarked.
 */
export const Route = createFileRoute(
  "/_serverRequired/_authenticated/c/$communityId/i/$initiativeId/projects/$projectId/settings"
)({
  component: ProjectSettings,
});

function ProjectSettings() {
  const { t } = useTranslation("projects");
  const projectId = useRouteId("projectId");
  const project = useProject(projectId).data;

  return (
    <SettingsLayout
      tool={Tool.project}
      detailsInline={project && <ProjectDetailsFields project={project} />}
      // Settings too large for a card. Each is served by its own route beside
      // the shared sections, so the value doubles as the URL segment.
      extraTabs={[
        { value: "task-statuses", label: t("settings.tabTaskStatuses") },
        { value: "task-types", label: t("settings.tabTaskTypes") },
        { value: "properties", label: t("settings.tabProperties") },
      ]}
    />
  );
}
