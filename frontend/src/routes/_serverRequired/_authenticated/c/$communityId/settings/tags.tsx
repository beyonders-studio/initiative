import { createFileRoute } from "@tanstack/react-router";

import { TagsPage } from "@/pages/community/settings/TagsPage";

export const Route = createFileRoute(
  "/_serverRequired/_authenticated/c/$communityId/settings/tags"
)({
  component: TagsPage,
});
