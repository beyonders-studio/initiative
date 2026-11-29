import { Tool } from "@/api/generated/initiativeAPI.schemas";
import { useDashboard } from "@/hooks/useDashboards";
import { useRouteId } from "@/hooks/useRouteId";
import { DashboardViewModeField } from "@/pages/community/tools/dashboards/DashboardViewModeField";
import { SettingsLayout } from "@/pages/community/tools/settings/SettingsLayout";

/** A dashboard's settings, with whose access its widgets answer from among
 *  its details. */
export function DashboardSettings() {
  const dashboard = useDashboard(useRouteId("dashboardId")).data;
  return (
    <SettingsLayout
      tool={Tool.dashboard}
      detailsInline={dashboard && <DashboardViewModeField dashboard={dashboard} />}
    />
  );
}
