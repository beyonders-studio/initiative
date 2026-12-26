import { createFileRoute, redirect } from "@tanstack/react-router";

import { validateId } from "@/lib/routeSearch";

/** A folder's own address, which a search hit leads to: Files, open on it. */
export const Route = createFileRoute(
  "/_serverRequired/_authenticated/c/$communityId/i/$initiativeId/files/folders/$folderId"
)({
  beforeLoad: ({ params: { communityId, initiativeId, folderId } }) => {
    throw redirect({
      to: "/c/$communityId/i/$initiativeId/files",
      params: { communityId, initiativeId },
      search: { folder: validateId(folderId) },
      replace: true,
    });
  },
});
