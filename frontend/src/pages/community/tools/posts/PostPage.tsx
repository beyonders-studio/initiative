import { useNavigate } from "@tanstack/react-router";
import { MoreHorizontal } from "lucide-react";
import { useTranslation } from "react-i18next";

import { ContentKind, ItemMode, Tool } from "@/api/generated/initiativeAPI.schemas";
import { ModerationMenu } from "@/components/moderation/ModerationMenu";
import { ReportButton } from "@/components/moderation/ReportButton";
import { useVersionHistoryMenu } from "@/components/tools/history/VersionHistory";
import { ToolAccessStatus } from "@/components/tools/ToolAccessStatus";
import { ToolChest, ToolChestSegment } from "@/components/tools/ToolChest";
import { ToolPageHeader } from "@/components/tools/ToolPageHeader";
import { useCanonicalInitiativeId } from "@/hooks/useCanonicalInitiativeId";
import { useFieldRestore } from "@/hooks/useHistory";
import { useInitiative } from "@/hooks/useInitiatives";
import { useReadOnOpen } from "@/hooks/useNotifications";
import { useItemMode, useRecordOpen } from "@/hooks/usePersonalItems";
import { POST_SAVES, usePost, useUpdatePost } from "@/hooks/usePosts";
import { useRouteId } from "@/hooks/useRouteId";
import { sharedTarget, useToolLayouts } from "@/hooks/useToolLayouts";
import { useCommunityPath } from "@/lib/communityUrl";
import { usePluginMenuActions } from "@/lib/layouts/plugins";
import { POST_DETAIL } from "@/lib/layouts/postLayout";
import { toast } from "@/lib/mascotToast";
import { toolListRoute, toolSettingsRoute } from "@/lib/tools";
import { Button } from "@/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/ui/dropdown-menu";
import { ModeSwitch } from "@/ui/editor/suggestions/mode-switch";
import { DetailLayoutView } from "@/ui/layouts/DetailLayoutView";
import type { StoredRegions } from "@/ui/layouts/detailLayout";
import { detailLayoutOf } from "@/ui/layouts/layoutSet";
import { DetailHeaderSkeleton } from "@/ui/page-skeletons";
import { Skeleton } from "@/ui/skeleton";

import { PostPinButton } from "./PostPinButton";

/**
 * One notice, on its own page — where its comments and reactions live, laid
 * out as its initiative lays out every notice.
 *
 * Its title, tags and properties are its tool's, in the header. Pinning sits
 * beside them but answers to a different rule: initiative management, not
 * write access, so an author can edit their own notice without being able to
 * lift it above everyone else's.
 */
export function PostPage() {
  const { t } = useTranslation(["posts", "common"]);
  const postId = useRouteId("postId");
  const gp = useCommunityPath();
  const postQuery = usePost(postId);
  const post = postQuery.data;
  const initiativeId = useCanonicalInitiativeId(post?.initiative_id);
  useReadOnOpen(Tool.post, post?.id);
  useRecordOpen(Tool.post, post?.id);
  const canEdit = Boolean(post?.can.edit);
  const itemMode = useItemMode(ContentKind.post, postId ?? 0, canEdit);
  const editing = canEdit && itemMode.ready && itemMode.mode !== ItemMode.viewing;
  const initiativeQuery = useInitiative(post?.initiative_id ?? null);
  const canPin = Boolean(initiativeQuery.data?.can.manage);
  const canModerate = Boolean(initiativeQuery.data?.can.moderate);
  const navigate = useNavigate();
  const rename = useUpdatePost(postId ?? 0, {
    onSuccess: () => toast.success(t("detailsUpdated")),
  });
  // Every notice in the initiative shares one layout.
  const layouts = useToolLayouts(post ? sharedTarget(Tool.post, post.initiative_id) : null);
  const pluginActions = usePluginMenuActions("post", postId ?? 0, post?.initiative_id);
  const restore = useFieldRestore(POST_SAVES, postId ?? 0);
  const history = useVersionHistoryMenu({
    kind: ContentKind.post,
    item: post ?? { id: postId ?? 0 },
    canEdit,
    initiativeId: post?.initiative_id ?? null,
    save: restore,
  });

  if (postId === null || postQuery.isError) {
    return (
      <ToolAccessStatus
        error={postQuery.error}
        keys="posts:"
        backTo={gp(toolListRoute(Tool.post, initiativeId))}
        backLabel={t("backToPosts")}
        entity={postId === null ? undefined : { kind: "post", id: postId }}
      />
    );
  }

  return (
    <div className="mx-auto w-full max-w-6xl space-y-6">
      {post && itemMode.ready ? (
        <ToolPageHeader
          tool={Tool.post}
          initiativeId={post.initiative_id}
          starId={post.id}
          settingsTo={canEdit ? toolSettingsRoute(Tool.post, initiativeId, post.id) : undefined}
          chest={
            <ToolChest tool={Tool.post} entity={post} readOnly={!editing}>
              {canPin ? (
                <ToolChestSegment>
                  <PostPinButton post={post} labelled />
                </ToolChestSegment>
              ) : null}
            </ToolChest>
          }
          title={post.name}
          onRename={editing ? (name) => rename.mutateAsync({ name }) : undefined}
          modeSwitch={
            canEdit ? <ModeSwitch mode={itemMode.mode} onChange={itemMode.set} /> : undefined
          }
          titleExtras={
            <div className="flex items-center gap-1">
              <ReportButton targetType="post" targetId={post.id} authorId={post.created_by} />
              {/* Taken down or held, the notice is gone, so the reader goes
                  back to the board. */}
              <ModerationMenu
                targetType="post"
                targetId={post.id}
                canModerate={canModerate}
                reactable
                communityId={post.community_id}
                onGone={() => void navigate({ to: gp(toolListRoute(Tool.post, initiativeId)) })}
              />
              {history.item || pluginActions.items.length > 0 ? (
                <DropdownMenu>
                  <DropdownMenuTrigger asChild>
                    <Button
                      type="button"
                      variant="outline"
                      size="icon"
                      aria-label={t("common:toolbar.moreActions")}
                    >
                      <MoreHorizontal className="h-4 w-4" />
                    </Button>
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="end">
                    {history.item}
                    {history.item && pluginActions.items.length > 0 ? (
                      <DropdownMenuSeparator />
                    ) : null}
                    {pluginActions.items}
                  </DropdownMenuContent>
                </DropdownMenu>
              ) : null}
            </div>
          }
        />
      ) : (
        <DetailHeaderSkeleton actions={0} description={false} />
      )}
      {post && itemMode.ready ? (
        <DetailLayoutView
          detail={POST_DETAIL}
          item={post}
          layout={detailLayoutOf(layouts.data, "post") as StoredRegions | null}
          context={{ canEdit: editing, canPin }}
        />
      ) : (
        <Skeleton className="h-40 w-full" />
      )}
      {pluginActions.dialog}
      {history.sheet}
    </div>
  );
}
