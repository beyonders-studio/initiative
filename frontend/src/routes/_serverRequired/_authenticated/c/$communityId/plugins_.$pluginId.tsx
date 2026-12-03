import { createFileRoute } from "@tanstack/react-router";

import { PluginRoute } from "@/pages/community/plugins/PluginRoute";

export const Route = createFileRoute(
  "/_serverRequired/_authenticated/c/$communityId/plugins_/$pluginId"
)({
  // A plug-in's page is a surface: it lays itself out against the window.
  staticData: { fullBleed: true },
  component: PluginRoute,
});
