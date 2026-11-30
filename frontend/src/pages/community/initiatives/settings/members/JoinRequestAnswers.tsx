import { useTranslation } from "react-i18next";

import type { FormResponseRead } from "@/api/generated/initiativeAPI.schemas";
import { FormAnswers } from "@/components/tools/forms/FormAnswers";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { useFormVersion } from "@/hooks/useForms";
import { Skeleton } from "@/ui/skeleton";

/** What somebody asking to join answered on the join form they asked with,
 *  which the request carries, under the wording of the version they
 *  answered. */
export const JoinRequestAnswers = ({ response }: { response: FormResponseRead }) => {
  const { t } = useTranslation("initiatives");
  const communityId = useActiveCommunityId();
  const versionQuery = useFormVersion(communityId, response.form_id, response.form_version_id);
  const version = versionQuery.data;
  if (versionQuery.isError) return null;
  return (
    <section
      aria-label={t("joinRequests.answers")}
      className="mt-2 rounded-md border bg-muted/30 p-3"
    >
      {version ? (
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
