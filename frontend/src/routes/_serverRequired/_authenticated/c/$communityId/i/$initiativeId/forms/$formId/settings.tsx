import { createFileRoute } from "@tanstack/react-router";

import { Tool } from "@/api/generated/initiativeAPI.schemas";
import { FormAnswersCard } from "@/pages/community/tools/forms/FormAnswersCard";
import { SettingsLayout } from "@/pages/community/tools/settings/SettingsLayout";

export const Route = createFileRoute(
  "/_serverRequired/_authenticated/c/$communityId/i/$initiativeId/forms/$formId/settings"
)({
  component: () => <SettingsLayout tool={Tool.form} detailsExtra={<FormAnswersCard />} />,
});
