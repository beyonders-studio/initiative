import { createFileRoute } from "@tanstack/react-router";

import { getReadFormQueryOptions } from "@/api/generated/forms/forms";
import { commentThreadQueryOptions } from "@/hooks/useComments";
import { FormPage } from "@/pages/community/tools/forms/FormPage";

export const Route = createFileRoute(
  "/_serverRequired/_authenticated/c/$communityId/i/$initiativeId/forms/$formId/"
)({
  // Which tab is open, so a writer can be linked straight to the responses.
  validateSearch: (search: Record<string, unknown>): { tab?: string } => ({
    tab: typeof search.tab === "string" ? search.tab : undefined,
  }),
  loader: ({ context, params }) => {
    const formId = Number(params.formId);
    const communityId = Number(params.communityId);
    const { queryClient } = context;

    // Warm the cache without holding the navigation on it; the page fetches
    // for itself and reports a failure.
    void Promise.all([
      queryClient.ensureQueryData(getReadFormQueryOptions(communityId, formId)),
      queryClient.ensureInfiniteQueryData({
        ...commentThreadQueryOptions(communityId, { subject_type: "form", subject_id: formId }),
        staleTime: 30_000,
      }),
    ]).catch(() => {});
  },
  component: FormPage,
});
