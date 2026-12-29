import { createFileRoute } from "@tanstack/react-router";

import { PropertiesPage } from "@/pages/community/tools/settings/PropertiesPage";

export const Route = createFileRoute(
  "/_serverRequired/_authenticated/c/$communityId/i/$initiativeId/t/$kind/$rowId/settings/properties"
)({
  component: PropertiesPage,
});
