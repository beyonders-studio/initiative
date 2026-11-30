import { createFileRoute } from "@tanstack/react-router";

import {
  getReadFormQueryOptions,
  getReadFormResponseQueryOptions,
} from "@/api/generated/forms/forms";
import { FormResponsePage } from "@/pages/community/tools/forms/FormResponsePage";

export const Route = createFileRoute(
  "/_serverRequired/_authenticated/c/$communityId/i/$initiativeId/forms/$formId/responses/$responseId"
)({
  loader: ({ context, params }) => {
    const formId = Number(params.formId);
    const responseId = Number(params.responseId);
    const communityId = Number(params.communityId);
    const { queryClient } = context;

    // The form and the response, read together; the page fetches for itself
    // and reports a failure.
    void Promise.all([
      queryClient.ensureQueryData(getReadFormQueryOptions(communityId, formId)),
      queryClient.ensureQueryData(getReadFormResponseQueryOptions(communityId, formId, responseId)),
    ]).catch(() => {});
  },
  component: FormResponsePage,
});
