import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";

import { getReadActivityQueryKey, readActivity } from "@/api/generated/activity/activity";
import type { ReadActivityParams } from "@/api/generated/initiativeAPI.schemas";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";

/**
 * One page of the community's activity feed. The page before stays up while
 * the next arrives.
 *
 * It is not refreshed by the realtime bus: every change in a busy community
 * would refetch the feed of everyone looking at it. It is read when the page
 * opens, when the reader comes back to it, and after what they do on a card.
 */
export const useActivityFeed = (params: ReadActivityParams) => {
  const communityId = useActiveCommunityId();
  return useQuery({
    queryKey: getReadActivityQueryKey(communityId, params),
    queryFn: () => readActivity(communityId, params),
    placeholderData: keepPreviousData,
    staleTime: 60 * 1000,
  });
};

/** Reads the feed again after what the reader did on a card. Its community is
 *  named, since on the home page it need not be the one last visited. */
export const useRefreshActivity = () => {
  const queryClient = useQueryClient();
  const [path] = getReadActivityQueryKey(useActiveCommunityId());
  return () => void queryClient.invalidateQueries({ queryKey: [path] });
};
