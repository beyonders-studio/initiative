import { createFileRoute } from "@tanstack/react-router";

import { linkSearch } from "@/lib/pluginLink";
import { ConnectLinkPage } from "@/pages/community/plugins/ConnectLinkPage";

export const Route = createFileRoute(
  "/_serverRequired/_authenticated/c/$communityId/plugins_/connect/$publicId/$connectionId"
)({
  validateSearch: linkSearch,
  component: ConnectLinkPage,
});
