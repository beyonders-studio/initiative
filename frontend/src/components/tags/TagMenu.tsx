/**
 * What a tag offers, the same from a right click or a long press on it in the
 * sidebar, on its page and on its chips: Open, Copy link, then Edit and Delete.
 * Edit and Delete are for whoever may change the tag: a community admin any
 * tag, an initiative's manager the initiative's own.
 */
import { Capacitor } from "@capacitor/core";
import { Link, useRouter } from "@tanstack/react-router";
import { ArrowRight, ExternalLink, Link as LinkIcon, Pencil, Trash2 } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { SearchEntityType, type TagSummary } from "@/api/generated/initiativeAPI.schemas";
import { useSentLink } from "@/components/access/SendTo";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { useCanManageTag } from "@/hooks/useCanManageTag";
import { useCopyLink } from "@/hooks/useCopyLink";
import { useInitiatives } from "@/hooks/useInitiatives";
import { useDeleteTag, useUpdateTag } from "@/hooks/useTags";
import { communityIdFromPath } from "@/lib/communityUrl";
import { ColorPickerPopover } from "@/ui/color-picker-popover";
import { ConfirmDialog } from "@/ui/confirm-dialog";
import { ContextMenuContent } from "@/ui/context-menu";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/ui/dialog";
import { DropdownMenuItem, DropdownMenuSeparator } from "@/ui/dropdown-menu";
import { Input } from "@/ui/input";

/** A browser tab, which neither the desktop app nor a phone has. */
const opensTabs = !Capacitor.isNativePlatform();

/** A tag's entries. `to` is its page, for a menu away from it; Edit and
 *  Delete open the caller's dialogs. */
export const TagMenuItems = ({
  tag,
  to,
  onEdit,
  onDelete,
}: {
  tag: Pick<TagSummary, "id" | "initiative_id">;
  to?: string;
  onEdit: () => void;
  onDelete: () => void;
}) => {
  const { t } = useTranslation(["tags", "common", "access"]);
  const router = useRouter();
  const copyLink = useCopyLink();
  // A tag has no `/go/` address: on its page, the page is its link.
  const here = useSentLink(SearchEntityType.tag, tag.id);
  const communityId = useActiveCommunityId();
  const { data: initiatives = [] } = useInitiatives();
  const canManage = useCanManageTag(initiatives);
  // Edit and Delete act in the community the app is in, so a list spanning
  // communities offers them only on that community's tags.
  const ours = (!to || communityIdFromPath(to) === communityId) && canManage(tag);
  return (
    <>
      {to ? (
        <>
          <DropdownMenuItem asChild>
            <Link to={to}>
              <ArrowRight />
              {t("common:itemMenu.open")}
            </Link>
          </DropdownMenuItem>
          {opensTabs ? (
            <DropdownMenuItem asChild>
              <a href={router.buildLocation({ to }).href} target="_blank" rel="noopener">
                <ExternalLink />
                {t("common:itemMenu.openInNewTab")}
              </a>
            </DropdownMenuItem>
          ) : null}
          <DropdownMenuSeparator />
        </>
      ) : null}
      <DropdownMenuItem onSelect={() => void copyLink(to ?? here)}>
        <LinkIcon />
        {t("access:send.copyLink")}
      </DropdownMenuItem>
      {ours ? (
        <>
          <DropdownMenuSeparator />
          <DropdownMenuItem onSelect={onEdit}>
            <Pencil />
            {t("detail.edit")}
          </DropdownMenuItem>
          <DropdownMenuItem className="text-destructive" onSelect={onDelete}>
            <Trash2 />
            {t("detail.delete")}
          </DropdownMenuItem>
        </>
      ) : null}
    </>
  );
};

/** A chip's right-click menu, with the dialogs its Edit and Delete open, drawn
 *  outside the menu so they outlive it closing: nothing around a chip has
 *  any. */
export const TagContextMenu = ({ tag, to }: { tag: TagSummary; to: string }) => {
  const { t } = useTranslation("tags");
  const [editing, setEditing] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const deleteTag = useDeleteTag();
  return (
    <>
      <ContextMenuContent>
        <TagMenuItems
          tag={tag}
          to={to}
          onEdit={() => setEditing(true)}
          onDelete={() => setDeleting(true)}
        />
      </ContextMenuContent>
      <TagEditDialog tag={editing ? tag : null} onOpenChange={setEditing} />
      <ConfirmDialog
        open={deleting}
        onOpenChange={setDeleting}
        title={t("detail.deleteTitle")}
        description={t("detail.deleteDescription", { name: tag.name })}
        confirmLabel={t("detail.delete")}
        destructive
        isLoading={deleteTag.isPending}
        onConfirm={() => deleteTag.mutate(tag.id, { onSuccess: () => setDeleting(false) })}
      />
    </>
  );
};

/** A tag's name and color, open while `tag` is set. */
export const TagEditDialog = ({
  tag,
  onOpenChange,
}: {
  tag: TagSummary | null;
  onOpenChange: (open: boolean) => void;
}) => {
  const { t } = useTranslation("tags");
  return (
    <Dialog open={tag !== null} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-sm">
        <DialogHeader>
          <DialogTitle>{t("manage.editTagTitle")}</DialogTitle>
        </DialogHeader>
        {tag ? <TagEditFields tag={tag} onSaved={() => onOpenChange(false)} /> : null}
      </DialogContent>
    </Dialog>
  );
};

const TagEditFields = ({ tag, onSaved }: { tag: TagSummary; onSaved: () => void }) => {
  const { t } = useTranslation("tags");
  const updateTag = useUpdateTag();
  const [name, setName] = useState(tag.name);
  const [color, setColor] = useState(tag.color ?? "");

  const save = async () => {
    if (!name.trim()) return;
    try {
      await updateTag.mutateAsync({ tagId: tag.id, data: { name: name.trim(), color } });
      onSaved();
    } catch {
      // Error surfaced by the mutation.
    }
  };

  return (
    <>
      <div className="flex items-center gap-2">
        <Input
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder={t("picker.namePlaceholder")}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault();
              void save();
            }
          }}
          autoFocus
          className="min-w-0 flex-1"
        />
        <ColorPickerPopover
          required
          value={color}
          onChange={setColor}
          triggerLabel={t("manage.color")}
          className="w-auto shrink-0"
        />
      </div>
      <DialogFooter
        submitLabel={t("detail.save")}
        onSubmit={() => void save()}
        pending={updateTag.isPending}
        pendingLabel={t("detail.saving")}
        disabled={!name.trim()}
      />
    </>
  );
};
