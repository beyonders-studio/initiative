import { useTranslation } from "react-i18next";

import { FormAnswers } from "@/components/tools/forms/FormAnswers";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { useFormResponse, useFormVersion } from "@/hooks/useForms";
import { Skeleton } from "@/ui/skeleton";

/** What somebody asking to join answered on the join form they asked with
 *  (`formId`, which the request names), under the wording of the version
 *  they answered. */
export const JoinRequestAnswers = ({
  formId,
  responseId,
}: {
  formId: number;
  responseId: number;
}) => {
  const { t } = useTranslation("initiatives");
  const communityId = useActiveCommunityId();
  const responseQuery = useFormResponse(communityId, formId, responseId);
  const response = responseQuery.data;
  const versionQuery = useFormVersion(communityId, formId, response?.form_version_id);
  const version = versionQuery.data;
  if (responseQuery.isError || versionQuery.isError) return null;
  return (
    <section
      aria-label={t("joinRequests.answers")}
      className="mt-2 rounded-md border bg-muted/30 p-3"
    >
      {response && version ? (
        <FormAnswers
          sections={version.sections}
          answers={response.answers}
          updatedAt={response.updated_at}
        />
      ) : (
        <Skeleton className="h-16 w-full" />
      )}
    </section>
  );
};
