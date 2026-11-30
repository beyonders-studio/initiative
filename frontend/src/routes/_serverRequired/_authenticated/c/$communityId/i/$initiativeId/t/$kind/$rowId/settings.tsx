import { createFileRoute } from "@tanstack/react-router";

import { ToolPluginSettings } from "@/pages/community/tools/settings/ToolPluginSettings";

/** A tool plug-in's own row's settings, as every tool's are. */
export const Route = createFileRoute(
  "/_serverRequired/_authenticated/c/$communityId/i/$initiativeId/t/$kind/$rowId/settings"
)({
  component: ToolPluginSettings,
});
