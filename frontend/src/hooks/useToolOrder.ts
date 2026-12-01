import type { Tool } from "@/api/generated/initiativeAPI.schemas";
import { reorderTool } from "@/api/generated/tools/tools";
import { invalidate, q } from "@/api/query-keys";
import { useCommunityMutation } from "@/hooks/useApiMutation";
import type { MutationOpts } from "@/types/mutation";

/**
 * Put the reader's own list of a tool in the order they dragged its cards into:
 * the rows given first, the rest after them where they stood. The list follows
 * it, and so do the tool's pins in their sidebar — the order is theirs alone,
 * as a project's always was.
 */
export const useReorderTool = (tool: Tool, options?: MutationOpts<void, number[]>) =>
  useCommunityMutation<void, number[]>(
    {
      mutationFn: async (communityId, orderedIds) => {
        await reorderTool(communityId, tool, { ids: orderedIds });
      },
      errorKey: "common:reorder.error",
    },
    {
      ...options,
      onSettled: (...args) => {
        void invalidate(q.toolLists(tool), q.initiativePins());
        return options?.onSettled?.(...args);
      },
    }
  );
