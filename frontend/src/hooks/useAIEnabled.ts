import { useGetResolvedAiSettings } from "@/api/generated/ai-settings/ai-settings";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { useInitiative } from "@/hooks/useInitiatives";

/**
 * Whether AI features are available to the current member in the active community.
 *
 * AI resolution is community-scoped: the backend collapses the platform's
 * switch, the community's rules and the connection it resolves to into a
 * single `enabled` flag on `GET /c/{communityId}/settings/ai/resolved`, and
 * names whose connection serves as `source`.
 * The member is AI enabled exactly when that endpoint returns `enabled: true`,
 * so we trust it directly rather than re-deriving credential state on the
 * client.
 *
 * Given the initiative an item is in, it also asks whether AI may reach that
 * initiative (`InitiativeRead.allow_ai`).
 */
export const useAIEnabled = (initiativeId: number | null = null) => {
  const communityId = useActiveCommunityId();
  const query = useGetResolvedAiSettings(communityId, {
    query: { enabled: communityId > 0, staleTime: 5 * 60 * 1000 },
  });
  const initiative = useInitiative(initiativeId);

  return {
    isEnabled: Boolean(query.data?.enabled) && initiative.data?.allow_ai !== false,
    isLoading: query.isLoading,
    isError: query.isError,
    data: query.data,
  };
};
