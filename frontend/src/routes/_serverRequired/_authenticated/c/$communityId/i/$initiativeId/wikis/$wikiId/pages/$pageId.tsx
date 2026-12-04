import { createFileRoute } from "@tanstack/react-router";

import { PageView } from "@/pages/community/tools/wikis/PageView";

/**
 * One page of a wiki. A sibling route of the wiki's own index rather than a
 * search param, because a page is the thing people link to — a URL that names
 * it is the whole point of writing one.
 */
export const Route = createFileRoute(
  "/_serverRequired/_authenticated/c/$communityId/i/$initiativeId/wikis/$wikiId/pages/$pageId"
)({
  // A wiki is a surface, not a page in the reading column: it puts its
  // own header against the top and scrolls its own middle.
  staticData: { fullBleed: true },
  component: PageView,
});
