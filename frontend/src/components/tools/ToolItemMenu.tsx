/**
 * What any tool's item offers, the same from its ⋯ on its own page and from a
 * right click or a long press on it in a list. Four groups, each entry shown
 * only where the item's `can` allows it: Open; the kind's own actions,
 * Settings, Duplicate and Version history; Pin, Bookmark, Subscribe, Send,
 * Copy link and Export as; Archive and Delete, last and in red. A kind adds
 * only its own actions (`own`).
 */
import { Link, useRouter } from "@tanstack/react-router";
import {
  Archive,
  ArchiveRestore,
  Bookmark,
  BookmarkMinus,
  Copy,
  Pin,
  PinOff,
  Settings,
  Trash2,
} from "lucide-react";
import { type ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";

import { type ContentKind, Tool } from "@/api/generated/initiativeAPI.schemas";
import { type ExportableItem, useExportAsMenu } from "@/components/exports/ItemExportButton";
import { useDuplicateTools } from "@/hooks/toolHooks";
import { useArchiveEntity, useUnarchiveEntity } from "@/hooks/useArchive";
import { useDeleteMany } from "@/hooks/useBulk";
import { useIsBookmarked, useToggleBookmark } from "@/hooks/usePersonalItems";
import { useCommunityPath } from "@/lib/communityUrl";
import { toast } from "@/lib/mascotToast";
import { toolPluginListRoute, toolPluginSettingsRoute } from "@/lib/toolPlugins";
import { isBuiltInTool, toolListRoute, toolSettingsRoute } from "@/lib/tools";
import { ConfirmDialog } from "@/ui/confirm-dialog";
import { ContextMenuContent } from "@/ui/context-menu";
import { DropdownMenuItem } from "@/ui/dropdown-menu";

import { ItemMenu } from "./ItemMenu";
import {
  CopyLinkEntry,
  HistoryEntry,
  menuGroups,
  OpenEntries,
  SubscribeEntry,
  useSendEntry,
} from "./ItemMenuEntries";
import { usePin } from "./PinButton";

/** What the menu reads of an item: a list's row or its page's. */
export type ToolMenuItem = ExportableItem & {
  initiative_id: number | null;
  archived_at?: string | null;
  /** A template, which anyone who reads it may copy. */
  is_template?: boolean;
};

export interface ToolItemMenuOptions {
  /** Where the item opens, community-relative, for a list's menu: Open leads
   *  there, and Version history opens the page with it showing. */
  to?: string;
  /** The kind's own actions, first in their group. */
  own?: ReactNode;
  /** The item's Version history: the page's own (`useVersionHistoryMenu`'s
   *  `item`), or null where no page shows it. Left out, a list's opens the
   *  page at `to` with it showing. */
  history?: ReactNode;
  /** Stores what the page holds, before Export as takes the server's copy. */
  save?: () => Promise<void>;
  /** Once deleted: a page leaves for its list. */
  onDeleted?: () => void;
}

/** The menu's entries, and the dialogs they open, drawn outside the menu so
 *  they outlive it closing. */
export const useToolItemMenu = (
  tool: string,
  item: ToolMenuItem,
  { to, own, history, save, onDeleted }: ToolItemMenuOptions = {}
): { items: ReactNode; dialogs: ReactNode } => {
  const { t } = useTranslation("common");
  const gp = useCommunityPath();
  const { id, name, can, initiative_id: initiativeId } = item;
  const builtIn = isBuiltInTool(tool) ? tool : null;
  const [deleting, setDeleting] = useState(false);

  const pin = usePin(tool, id, initiativeId);
  const bookmarked = useIsBookmarked(tool, id);
  const bookmark = useToggleBookmark();
  const send = useSendEntry(tool as ContentKind, id);
  const exportAs = useExportAsMenu(tool, builtIn ? item : undefined, { save });
  const duplicate = useDuplicateTools(tool, {
    onSuccess: (copies) => toast.success(t("bulkActions.duplicated", { count: copies.length })),
  });
  const archive = useArchiveEntity({
    onSuccess: () => toast.success(t("toolSettings.archive.archived", { name })),
  });
  const unarchive = useUnarchiveEntity({
    onSuccess: () => toast.success(t("toolSettings.archive.unarchived", { name })),
  });
  const remove = useDeleteMany(tool, {
    onSuccess: () => {
      toast.success(t("toolSettings.deleted", { name }));
      setDeleting(false);
      onDeleted?.();
    },
  });

  const archived = Boolean(item.archived_at);
  const settings = builtIn
    ? toolSettingsRoute(builtIn, initiativeId, id)
    : initiativeId !== null && toolPluginSettingsRoute(initiativeId, tool, id);
  const items = menuGroups([
    [to ? <OpenEntries key="open" to={to} /> : null],
    [
      own,
      can.edit && settings ? (
        <DropdownMenuItem key="settings" asChild>
          <Link to={gp(settings)}>
            <Settings />
            {t("toolSettings.title")}
          </Link>
        </DropdownMenuItem>
      ) : null,
      // A post is written again rather than copied (the settings' rule).
      tool !== Tool.post && (can.edit || item.is_template) ? (
        <DropdownMenuItem
          key="duplicate"
          disabled={duplicate.isPending}
          onSelect={() => duplicate.mutate([id])}
        >
          <Copy />
          {t("bulkActions.duplicate")}
        </DropdownMenuItem>
      ) : null,
      history === undefined && to && can.edit ? <HistoryEntry key="history" to={to} /> : history,
    ],
    [
      // A template is never pinned (the lists offer no pin on one).
      pin.canPin && !item.is_template ? (
        <DropdownMenuItem key="pin" disabled={pin.busy} onSelect={pin.toggle}>
          {pin.pinned ? <PinOff /> : <Pin />}
          {t(pin.pinned ? "pin.remove" : "pin.add")}
        </DropdownMenuItem>
      ) : null,
      <DropdownMenuItem
        key="bookmark"
        disabled={bookmark.isPending}
        onSelect={() =>
          bookmark.mutate({ tool, entityId: id, next: !bookmarked, name, initiativeId })
        }
      >
        {bookmarked ? <BookmarkMinus /> : <Bookmark />}
        {t(bookmarked ? "bookmark.remove" : "bookmark.add")}
      </DropdownMenuItem>,
      <SubscribeEntry key="subscribe" kind={tool} id={id} />,
      builtIn ? send.item : null,
      <CopyLinkEntry key="link" kind={tool} id={id} />,
      exportAs,
    ],
    [
      archived && can.unarchive ? (
        <DropdownMenuItem
          key="unarchive"
          disabled={unarchive.isPending}
          onSelect={() => unarchive.mutate({ entityType: tool, entityId: id })}
        >
          <ArchiveRestore />
          {t("toolSettings.archive.unarchive")}
        </DropdownMenuItem>
      ) : !archived && can.edit ? (
        <DropdownMenuItem
          key="archive"
          className="text-destructive"
          disabled={archive.isPending}
          onSelect={() => archive.mutate({ entityType: tool, entityId: id })}
        >
          <Archive />
          {t("toolSettings.archive.archive")}
        </DropdownMenuItem>
      ) : null,
      can.delete ? (
        <DropdownMenuItem
          key="delete"
          className="text-destructive"
          onSelect={() => setDeleting(true)}
        >
          <Trash2 />
          {t("delete")}
        </DropdownMenuItem>
      ) : null,
    ],
  ]);

  const dialogs = (
    <>
      {builtIn ? send.dialog : null}
      <ConfirmDialog
        open={deleting}
        onOpenChange={setDeleting}
        title={t("toolSettings.deleteConfirmTitle", { name })}
        description={t("toolSettings.deleteConfirmDescription")}
        confirmLabel={t("delete")}
        onConfirm={() => remove.mutate([id])}
        isLoading={remove.isPending}
        destructive
      />
    </>
  );

  return { items, dialogs };
};

/** An item's right-click menu in a list, for a {@link ContextMenuArea}. */
export const ToolItemContextMenu = ({
  tool,
  item,
  to,
  history,
}: {
  tool: string;
  item: ToolMenuItem;
  to: string;
  history?: null;
}) => {
  const { items, dialogs } = useToolItemMenu(tool, item, { to, history });
  return (
    <>
      <ContextMenuContent>{items}</ContextMenuContent>
      {dialogs}
    </>
  );
};

/** The ⋯ beside an item's name on its own page: its list menu without Open,
 *  with the page's own Version history. Deleted, it leaves for its list. */
export const ToolItemPageMenu = ({
  tool,
  item,
  own,
  history,
  save,
}: {
  tool: string;
  item: ToolMenuItem;
  own?: ReactNode;
  history: ReactNode;
  save?: () => Promise<void>;
}) => {
  const router = useRouter();
  const gp = useCommunityPath();
  const { items, dialogs } = useToolItemMenu(tool, item, {
    own,
    history,
    save,
    onDeleted: () =>
      void router.navigate({
        to: gp(
          isBuiltInTool(tool)
            ? toolListRoute(tool, item.initiative_id)
            : toolPluginListRoute(item.initiative_id ?? 0, tool)
        ),
      }),
  });
  return (
    <>
      <ItemMenu>{items}</ItemMenu>
      {dialogs}
    </>
  );
};
