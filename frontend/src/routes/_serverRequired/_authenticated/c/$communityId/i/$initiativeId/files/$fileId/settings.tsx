import { createFileRoute } from "@tanstack/react-router";

import { Tool } from "@/api/generated/initiativeAPI.schemas";
import { SettingsLayout } from "@/pages/community/tools/settings/SettingsLayout";

export const Route = createFileRoute(
  "/_serverRequired/_authenticated/c/$communityId/i/$initiativeId/files/$fileId/settings"
)({
  component: FileSettings,
});

// A file's name is edited in the editor rather than here, and it carries no
// description.
function FileSettings() {
  return <SettingsLayout tool={Tool.file} detailsForm={false} />;
}
