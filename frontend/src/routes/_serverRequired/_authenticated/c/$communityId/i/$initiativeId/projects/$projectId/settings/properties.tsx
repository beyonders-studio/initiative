import { createFileRoute } from "@tanstack/react-router";

import { PropertiesPage } from "@/pages/community/tools/settings/PropertiesPage";

export const Route = createFileRoute(
  "/_serverRequired/_authenticated/c/$communityId/i/$initiativeId/projects/$projectId/settings/properties"
)({
  component: PropertiesPage,
});
