import { useMemo } from "react";

import type { InitiativeRead } from "@/api/generated/initiativeAPI.schemas";
import { useCommunities } from "@/hooks/useCommunities";
import type { ListedTag } from "@/lib/tags";

/**
 * Whether the reader may change a tag itself (rename, recolor, options, move,
 * merge, trash), as the server decides it: a community admin any tag, an
 * initiative's manager the initiative's own. `initiatives` are the reader's,
 * whose `can.manage` says which they run.
 */
export const useCanManageTag = (initiatives: readonly InitiativeRead[]) => {
  const { activeCommunity } = useCommunities();
  const admin = Boolean(activeCommunity?.can.administer_content);
  return useMemo(() => {
    const managed = new Set(initiatives.filter((each) => each.can.manage).map((each) => each.id));
    return (tag: Pick<ListedTag, "initiative_id">) =>
      admin || (tag.initiative_id !== null && managed.has(tag.initiative_id));
  }, [admin, initiatives]);
};
