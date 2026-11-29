import { createFileRoute } from "@tanstack/react-router";

import { DashboardSettings } from "@/pages/community/tools/dashboards/DashboardSettings";

export const Route = createFileRoute(
  "/_serverRequired/_authenticated/c/$communityId/i/$initiativeId/dashboards/$dashboardId/settings"
)({
  component: DashboardSettings,
});
