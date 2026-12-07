import { createFileRoute } from "@tanstack/react-router";

import { linkSearch } from "@/lib/pluginLink";
import { PluginLinkPage } from "@/pages/PluginLinkPage";

// A vendor's link, outside any community: the person chooses where it connects.
export const Route = createFileRoute(
  "/_serverRequired/_authenticated/plugins/connect/$publicId/$connectionId"
)({
  validateSearch: linkSearch,
  component: PluginLinkPage,
});
