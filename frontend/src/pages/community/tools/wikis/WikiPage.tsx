import { Navigate } from "@tanstack/react-router";
import { BookText, Plus } from "lucide-react";
import { useTranslation } from "react-i18next";

import { Tool } from "@/api/generated/initiativeAPI.schemas";
import { useRegisterPrimaryCreateAction } from "@/components/navigation/CreateActionContext";
import { ToolAccessStatus } from "@/components/tools/ToolAccessStatus";
import { WikiPageTree } from "@/components/tools/wikis/WikiPageTree";
import { useReadOnOpen } from "@/hooks/useNotifications";
import { useRouteId } from "@/hooks/useRouteId";
import { useAddWikiPage, useWiki, useWikiPages } from "@/hooks/useWikis";
import { useCommunityPath } from "@/lib/communityUrl";
import { toolListRoute, wikiPageRoute } from "@/lib/tools";
import { Button } from "@/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/ui/card";
import { EditorSkeleton, SkeletonRegion } from "@/ui/page-skeletons";

/**
 * A wiki, opened.
 *
 * There is deliberately no landing screen of its own when the wiki has pages:
 * a wiki IS its pages, so this sends the reader to the home page — the one
 * somebody nominated, or failing that the first — and the page view takes it
 * from there. What is left here is the case that screen could not serve: a
 * wiki with nothing written in it yet.
 */
export const WikiPage = () => {
  const { t } = useTranslation(["wikis", "common"]);
  const gp = useCommunityPath();
  const initiativeId = useRouteId("initiativeId");
  // Without its initiative the address names no wiki to read or write in.
  const routeWikiId = useRouteId("wikiId");
  const wikiId = initiativeId === null ? null : routeWikiId;

  const wikiQuery = useWiki(wikiId);
  const pagesQuery = useWikiPages(wikiId);
  useReadOnOpen(Tool.wiki, wikiQuery.data?.id);
  const createPage = useAddWikiPage(wikiId ?? 0, initiativeId ?? 0);

  const pages = pagesQuery.data?.items ?? [];
  const addPage = () => createPage.mutate({});

  const canWrite = Boolean(wikiQuery.data?.can.edit);

  // Inside a wiki, the thing to create is a page. Without this the button in
  // the corner keeps whatever the list before it registered — a second wiki.
  useRegisterPrimaryCreateAction(canWrite ? { run: addPage, label: t("pages.newPage") } : null);

  if (wikiId === null || initiativeId === null || wikiQuery.isError) {
    return (
      <ToolAccessStatus
        error={wikiQuery.error}
        keys="wikis:"
        backTo={gp(toolListRoute(Tool.wiki, initiativeId))}
        backLabel={t("backToWikis")}
        entity={wikiId === null ? undefined : { kind: "wiki", id: wikiId }}
      />
    );
  }

  if (wikiQuery.isLoading || pagesQuery.isLoading) {
    return (
      <SkeletonRegion className="p-6">
        <EditorSkeleton />
      </SkeletonRegion>
    );
  }

  // The home page if one was nominated, else the first page in reading order.
  // Never a page of another wiki that is part of this one: that opens the
  // other wiki, and this one could not be seen.
  const landing =
    pages.find((page) => page.id === wikiQuery.data?.home_page_id) ??
    pages.find((page) => page.wiki_id === wikiId);

  if (landing) {
    return <Navigate to={gp(wikiPageRoute(initiativeId, wikiId, landing.id))} replace />;
  }

  return (
    <div className="mx-auto max-w-2xl space-y-6 p-6">
      <Card>
        <CardHeader>
          <div className="flex items-center gap-3">
            <span className="flex size-10 items-center justify-center rounded-lg border bg-muted text-muted-foreground">
              <BookText className="size-5" aria-hidden />
            </span>
            <div>
              <CardTitle>{t("pages.empty")}</CardTitle>
              <CardDescription>{t("pages.emptyDescription")}</CardDescription>
            </div>
          </div>
        </CardHeader>
        {canWrite ? (
          <CardContent>
            <Button onClick={addPage} disabled={createPage.isPending}>
              <Plus className="size-4" aria-hidden />
              {t("pages.createFirst")}
            </Button>
          </CardContent>
        ) : null}
      </Card>

      {/* Nothing of its own to draw yet, but the tree is what this screen
          becomes — it is rendered so the empty state and the filled one are
          the same layout, and other wikis' pages that are part of it show. */}
      <WikiPageTree
        pages={pages}
        homePageId={wikiQuery.data?.home_page_id}
        hrefOf={(page) => gp(wikiPageRoute(initiativeId, page.wiki_id, page.id))}
      />
    </div>
  );
};
