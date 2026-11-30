import { createFileRoute } from "@tanstack/react-router";

import { Tool } from "@/api/generated/initiativeAPI.schemas";
import { CommunityToolPage } from "@/pages/community/tools/CommunityToolPage";

// The community forms plug-in's own page.
export const Route = createFileRoute("/_serverRequired/_authenticated/c/$communityId/forms/")({
  component: () => <CommunityToolPage tool={Tool.form} />,
});
