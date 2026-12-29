import { createFileRoute, redirect } from "@tanstack/react-router";

import { getListFoldersQueryOptions } from "@/api/generated/files/files";
import { validateId } from "@/lib/routeSearch";
import { toolRouteSegment } from "@/lib/tools";

/** A folder's own address, which a search hit leads to: its tool's list, open
 *  on it. One the reader is not shown leads to the initiative. */
export const Route = createFileRoute(
  "/_serverRequired/_authenticated/c/$communityId/i/$initiativeId/folders/$folderId"
)({
  beforeLoad: async ({ context, params: { communityId, initiativeId, folderId } }) => {
    const { items } = await context.queryClient.fetchQuery(
      getListFoldersQueryOptions(Number(communityId), { initiative_id: Number(initiativeId) })
    );
    const folder = items.find(({ id }) => id === validateId(folderId));
    const initiative = `/c/${communityId}/i/${initiativeId}`;
    throw redirect({
      to: folder ? `${initiative}/${toolRouteSegment(folder.tool)}` : initiative,
      search: (folder ? { folder: folder.id } : {}) as never,
      replace: true,
    });
  },
});
