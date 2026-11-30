import { createFileRoute } from "@tanstack/react-router";

import { DetailsPage } from "@/pages/community/tools/settings/DetailsPage";

// Details is what the settings open on, so it is served at `/settings` itself.
export const Route = createFileRoute(
  "/_serverRequired/_authenticated/c/$communityId/i/$initiativeId/t/$kind/$rowId/settings/"
)({
  component: DetailsPage,
});
