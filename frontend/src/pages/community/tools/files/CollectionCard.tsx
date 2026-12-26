import { Trash2 } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { type CollectionRead, ContentKind } from "@/api/generated/initiativeAPI.schemas";
import {
  CopyLinkEntry,
  HistoryEntry,
  menuGroups,
  OpenEntries,
} from "@/components/tools/ItemMenuEntries";
import { ToolCard } from "@/components/tools/ToolCard";
import { useDeleteCollection } from "@/hooks/useCollections";
import { COLLECTION_ICON } from "@/lib/collections";
import { toast } from "@/lib/mascotToast";
import { collectionRoute } from "@/lib/tools";
import { resolveUploadUrl } from "@/lib/uploadUrl";
import { Badge } from "@/ui/badge";
import { ConfirmDialog } from "@/ui/confirm-dialog";
import { ContextMenuContent } from "@/ui/context-menu";
import { DropdownMenuItem } from "@/ui/dropdown-menu";
import { LazyImage } from "@/ui/lazy-image";
import { fileIcon } from "@/ui/lib/fileIcon";
import { cn } from "@/ui/lib/utils";

/**
 * One collection in a strip of them.
 *
 * Led by its cover — the file somebody chose, or the newest one the reader can
 * open — because a list of collections should itself be visual: "Store
 * assets" and "Live screen, round 4" are told apart by what is in them long
 * before by their names. The count is of the files the reader can open.
 */
export const CollectionCard = ({ collection }: { collection: CollectionRead }) => {
  const { t } = useTranslation("files");
  const cover = collection.cover;
  // Its thumbnail, as every file's card shows; a picture itself until that
  // is drawn.
  const picture =
    cover?.thumbnail_url ??
    (cover?.file_content_type?.startsWith("image/") ? cover.file_url : null);
  const { Icon, colorClass } = cover
    ? fileIcon({ file_type: cover.file_type })
    : { Icon: COLLECTION_ICON, colorClass: "text-muted-foreground" };
  const commentCount = collection.comments_enabled ? collection.comment_count : 0;

  return (
    <ToolCard
      to={collectionRoute(collection.initiative_id, collection.id)}
      name={collection.name}
      tags={collection.tags}
      preview={
        <div className="relative aspect-4/3 overflow-hidden border-b bg-muted">
          {picture ? (
            <LazyImage
              src={resolveUploadUrl(picture)}
              alt=""
              className="h-full w-full"
              imgClassName="transition duration-300 group-hover:scale-105"
            />
          ) : (
            <div className="flex h-full items-center justify-center">
              <Icon className={cn("h-10 w-10 sm:h-16 sm:w-16", colorClass)} aria-hidden />
            </div>
          )}
          {commentCount > 0 ? (
            <Badge variant="secondary" className="absolute right-2 bottom-2">
              {t("card.comments", { count: commentCount })}
            </Badge>
          ) : null}
        </div>
      }
    >
      <p className="text-muted-foreground text-xs">
        {t("collections.fileCount", { count: collection.file_count })}
      </p>
    </ToolCard>
  );
};

/** A collection's right-click menu in the strip: what its page's ⋯ offers
 *  that needs no page under it. */
export const CollectionContextMenu = ({ collection }: { collection: CollectionRead }) => {
  const { t } = useTranslation("files");
  const [trashing, setTrashing] = useState(false);
  const trash = useDeleteCollection({
    onSuccess: () => {
      setTrashing(false);
      toast.success(t("collections.trashed"));
    },
  });
  const to = collectionRoute(collection.initiative_id, collection.id);
  const canEdit = collection.can.edit;
  return (
    <>
      <ContextMenuContent>
        {menuGroups([
          [<OpenEntries key="open" to={to} />],
          [canEdit ? <HistoryEntry key="history" to={to} /> : null],
          [<CopyLinkEntry key="link" kind={ContentKind.collection} id={collection.id} />],
          [
            canEdit ? (
              <DropdownMenuItem
                key="trash"
                className="text-destructive"
                onSelect={() => setTrashing(true)}
              >
                <Trash2 />
                {t("collections.trash")}
              </DropdownMenuItem>
            ) : null,
          ],
        ])}
      </ContextMenuContent>
      <ConfirmDialog
        open={trashing}
        onOpenChange={setTrashing}
        title={t("collections.trashTitle")}
        description={t("collections.trashDescription")}
        confirmLabel={t("collections.trash")}
        isLoading={trash.isPending}
        destructive
        onConfirm={() => trash.mutate(collection.id)}
      />
    </>
  );
};
