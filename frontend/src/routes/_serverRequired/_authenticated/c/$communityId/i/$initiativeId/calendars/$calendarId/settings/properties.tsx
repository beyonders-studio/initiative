import { createFileRoute } from "@tanstack/react-router";

import { PropertiesPage } from "@/pages/community/tools/settings/PropertiesPage";

export const Route = createFileRoute(
  "/_serverRequired/_authenticated/c/$communityId/i/$initiativeId/calendars/$calendarId/settings/properties"
)({
  component: PropertiesPage,
});
