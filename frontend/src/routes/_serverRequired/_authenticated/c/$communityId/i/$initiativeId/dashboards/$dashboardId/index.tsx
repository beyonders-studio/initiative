import { createFileRoute } from "@tanstack/react-router";

import { parseControlPicks } from "@/lib/widgets/controls";
import { DashboardPage } from "@/pages/community/tools/dashboards/dashboard/DashboardPage";

export const Route = createFileRoute(
  "/_serverRequired/_authenticated/c/$communityId/i/$initiativeId/dashboards/$dashboardId/"
)({
  /** What the reader picked in its controls, which are theirs alone: held
   *  here, so a dashboard set to a quarter is a link to that quarter. */
  validateSearch: parseControlPicks,
  component: DashboardPage,
  // Each dashboard's page is its own: an edit waiting on one is saved to it,
  // not to the next one opened.
  remountDeps: ({ params }) => params.dashboardId,
});
